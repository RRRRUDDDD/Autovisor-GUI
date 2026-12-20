# -*- coding: utf-8 -*-
"""智慧树作业 / 考试页面自动作答（图片题）。

作业卷的题干与选项常被渲染成图片, DOM 文本为空, 文本大模型无法解析.
这里改为逐题截取题目区域 -> 交给配置的视觉模型 -> 按 DOM 顺序点选 -> 点【下一题】保存.

页面: onlineexamh5new.zhihuishu.com/stuExamWeb.html#/webExamList/dohomework/...
提交策略跟随 data/llm.json 的 auto_submit: 默认只作答并暂存, 不提交.
"""
import asyncio
import hashlib
import time

from modules import llm
from modules.answer_parser import parse_vision_answer
from modules.homework_dom import (
    CONFIRM_TEXTS as _CONFIRM_TEXTS,
    JS_IMAGES_READY as JS_IMAGES_READY,
    NEXT_TEXTS as _NEXT_TEXTS,
    SUBMIT_TEXTS as _SUBMIT_TEXTS,
    VISION_PROMPT as VISION_PROMPT,
    apply_choice as _apply_choice,
    click_option as _click_option,
    confirm_dialog_loop,
    find_visible_options,
    find_visible_question,
    goto_next_by_clicks,
    save_or_submit_page,
    wait_question_images,
    wait_visible_question,
)
from modules.logger import Logger
from modules.quiz_dom import (
    JS_CLICK_OPTION as JS_CLICK_OPTION,
    JS_FILL_CONTAINER as JS_FILL,
    JS_OPTION_CHECKED as JS_OPTION_CHECKED,
    click_button_by_text,
)

__all__ = [
    "JS_CLICK_OPTION",
    "JS_FILL",
    "JS_HAS_ANSWER",
    "JS_HAS_IMAGE",
    "JS_IMAGES_READY",
    "JS_OPTION_CHECKED",
    "JS_QUESTION_TYPE",
    "JS_SIGNATURE",
    "VISION_PROMPT",
    "_click_option",
    "auto_answer_hike_homework",
    "auto_answer_homework",
    "is_hike_homework_url",
    "is_homework_url",
    "is_non_quiz_exam_page",
    "parse_vision_answer",
]

logger = Logger()

_QUESTION_SELECTOR = ".examPaper_subject"
_OPTION_SELECTOR = ".nodeLab"
_OPTION_SELECTORS = (_OPTION_SELECTOR, "label", "input[type=radio]", "input[type=checkbox]")
_SAVE_TEXTS = ("暂存作业", "暂存试卷", "保存作业", "保存")

JS_SIGNATURE = r"""
el => {
  const anchor = el.querySelector("[id^='anchor_']");
  if (anchor && anchor.id) return anchor.id;
  const mark = el.getAttribute("data-id") || el.getAttribute("data-questionid")
    || el.getAttribute("data-question-id") || "";
  if (mark) return mark;
  const ids = [...el.querySelectorAll("input,textarea")]
    .filter(i => (i.type || "").toLowerCase() !== "hidden")
    .map(i => (i.name || "") + ":" + (i.value || ""))
    .filter(s => s && s !== ":")
    .join("|");
  if (ids) return ids;
  const text = (el.innerText || "").trim();
  if (text) return text.slice(0, 160);
  const imgs = [...el.querySelectorAll("img")].map(i => i.getAttribute("src") || "").join("|");
  return imgs.slice(0, 240);
}
"""

JS_QUESTION_TYPE = r"""
el => {
  const types = [...el.querySelectorAll("input")].map(i => (i.type || "").toLowerCase());
  if (types.includes("checkbox")) return "multiple";
  if (types.includes("radio")) return "single";
  if (el.querySelector("textarea, input[type=text], [contenteditable=true]")) return "fill";
  const text = el.innerText || "";
  if (/多选/.test(text)) return "multiple";
  if (/判断/.test(text)) return "judge";
  if (/填空|简答|问答/.test(text)) return "fill";
  if (/单选/.test(text)) return "single";
  return "choice";
}
"""

JS_HAS_ANSWER = r"""
el => {
  const inputs = [...el.querySelectorAll("input")];
  if (inputs.some(i => i.checked)) return true;
  const textTypes = new Set(["", "text", "search", "number", "tel", "url", "email"]);
  if (inputs.some(i => {
    const t = (i.type || "text").toLowerCase();
    return textTypes.has(t) && !i.hidden && (i.value || "").trim();
  })) return true;
  const boxes = [...el.querySelectorAll("textarea, [contenteditable=true]")];
  if (boxes.some(box => (box.value || "").trim() || (box.innerText || "").trim())) return true;
  return [...el.querySelectorAll(".nodeLab")].some(node => {
    const cls = (node.className || "") + " " + ((node.parentElement && node.parentElement.className) || "");
    return /(^|\s)(active|checked|selected|is-active|is-checked|is-selected)(\s|$)/.test(cls);
  });
}
"""

JS_HAS_IMAGE = r"""
el => {
  return [...el.querySelectorAll("img")].some(i => {
    const src = (i.getAttribute("src") || i.getAttribute("data-src") || "").trim();
    if (!src) return false;
    const r = i.getBoundingClientRect();
    const w = r.width || i.naturalWidth || 0;
    const h = r.height || i.naturalHeight || 0;
    return w >= 24 || h >= 24;
  });
}
"""

def is_homework_url(url: str) -> bool:
    """是否为智慧树作业/考试的答题页（列表页、学习报告不算）。"""
    low = (url or "").lower()
    if "zhihuishu.com" not in low or "onlineexamh5" not in low:
        return False
    from modules.url_router import parse_exam_url

    return parse_exam_url(url).get("kind") in ("dohomework", "doexam")


def is_hike_homework_url(url: str) -> bool:
    """是否为智慧树校内课/翻转课作业或考试答题页 (hiexam.zhihuishu.com/atHomeworkExam)."""
    from modules.url_router import parse_hike_homework

    return bool(parse_hike_homework(url))


async def auto_answer_hike_homework(page, config=None, *, parsed: dict | None = None) -> dict:
    """对智慧树校内课/翻转课作业或考试页 (atHomeworkExam) 逐题作答。"""
    from modules.hike_homework import auto_answer_hike_homework as _run_hike_hw

    return await _run_hike_hw(page, config=config, parsed=parsed)


def is_non_quiz_exam_page(url: str) -> bool:
    """在线考试域名下的非答题页（作业列表、考试列表、学习报告、查看页），无需文本解析。"""
    low = (url or "").lower()
    if "athomeworkexam" in low and not is_hike_homework_url(url):
        if any(tok in low for tok in ("checkhomework", "viewhomework", "homeworklist", "examlist")):
            return True
    if "onlineexamh5" not in low and "stulearnreportnew" not in low:
        return False
    if is_homework_url(low):
        return False
    return "stulearnreportnew" in low or "webexamlist" in low


async def _visible_question(page):
    return await find_visible_question(page, _QUESTION_SELECTOR)


async def _wait_question(page, timeout: float = 30.0):
    return await wait_visible_question(page, _visible_question, timeout=timeout)


async def _signature(handle) -> str:
    try:
        return str(await handle.evaluate(JS_SIGNATURE) or "")
    except Exception:
        return ""


async def _question_type(handle) -> str:
    try:
        return str(await handle.evaluate(JS_QUESTION_TYPE) or "choice")
    except Exception:
        return "choice"


async def _has_answer(handle) -> bool:
    try:
        return bool(await handle.evaluate(JS_HAS_ANSWER))
    except Exception:
        return False


async def _has_dom_image(handle) -> bool:
    try:
        return bool(await handle.evaluate(JS_HAS_IMAGE))
    except Exception:
        return False


async def _wait_question_images(handle, timeout: float = 5.0) -> None:
    """等待题干/选项中的懒加载图片渲染完成, 避免视觉模型截到空白占位图."""
    await wait_question_images(handle, timeout=timeout, js_images_ready=JS_IMAGES_READY)


async def _visible_options(handle) -> list:
    return await find_visible_options(handle, _OPTION_SELECTORS)


async def _fill_question(handle, value: str) -> bool:
    try:
        return bool(await handle.evaluate(JS_FILL, value))
    except Exception:
        return False


async def _click_text(page, texts, max_len: int = 12) -> bool:
    return await click_button_by_text(page, texts, max_len=max_len, allow_substring=False)


async def _question_total(page) -> int:
    try:
        return int(
            await page.evaluate(
                """() => {
                  const m = (document.body.innerText || "").match(/总题数[:：]\\s*(\\d+)/);
                  if (m) return parseInt(m[1], 10);
                  const items = document.querySelectorAll(".answerCard_list li").length;
                  if (items) return items;
                  return document.querySelectorAll(".answerCard_list > *").length || 0;
                }"""
            )
        )
    except Exception:
        return 0


async def _confirm(page) -> bool:
    return await confirm_dialog_loop(page, _CONFIRM_TEXTS, click_fn=_click_text)


async def _goto_next(page, current_sig: str | None = None) -> tuple[bool, bool]:
    """点【下一题】并等待题目切换。

    返回 (是否已切换, 是否存在下一题按钮)。按钮不存在表示已到最后一题;
    按钮存在但题目不变通常是有题未作答, 调用方应停止且避免自动提交。
    """
    return await goto_next_by_clicks(
        page,
        click_next_fn=lambda: _click_text(page, _NEXT_TEXTS),
        visible_fn=_visible_question,
        sig_fn=_signature,
        current_sig=current_sig,
        attempts=3,
    )


async def _save_or_submit(page, auto_submit: bool) -> bool:
    return await save_or_submit_page(
        page,
        auto_submit,
        click_fn=_click_text,
        confirm_fn=_confirm,
        save_texts=_SAVE_TEXTS,
        submit_texts=_SUBMIT_TEXTS,
        log=logger,
        label="作业/考试",
        event_name="作业提交",
    )


_API_KIND_FLAGS = {
    "dohomework": "enableHomeworkApi",
    "doexam": "enableFormalExamApi",
}


def _api_enabled(config, kind: str) -> bool:
    attr = _API_KIND_FLAGS.get(kind)
    if not attr:
        return False
    if config is None:
        return True
    return bool(getattr(config, attr, True))


def _captcha_modules():
    try:
        import numpy as np
        import cv2
    except ImportError as exc:
        logger.debug(f"自动滑块可选依赖不可用: {exc}")
        return None
    return [np, cv2]


_CAPTCHA_APPEAR_TIMEOUT = 25.0
_CAPTCHA_MANUAL_TIMEOUT = 120.0


async def _reload_for_captcha(page) -> bool:
    reload = getattr(page, "reload", None)
    if not callable(reload):
        return False
    try:
        await reload(wait_until="domcontentloaded", timeout=15000)
        return True
    except Exception as exc:
        logger.debug(f"人机验证前刷新页面失败: {exc}")
        return False


async def _settle_captcha(page, config) -> bool:
    """作业接口触发人机验证: 显示窗口, 自动/手动处理后再决定是否重试."""
    from modules.slider import captcha_visible, slider_verify
    from modules.window_control import display_window, hide_window, should_hide_window

    hidden = should_hide_window(config)
    if hidden:
        await display_window(page)
    logger.warn("接口作答触发人机验证, 请在浏览器中完成滑块/验证码 ...", shift=True)
    logger.event("作业接口作答", 结果="需要人机验证")
    logger.event("人工介入", 状态="需要", 原因="作业接口触发人机验证")
    solved = False
    auto_captcha = bool(getattr(config, "enableAutoCaptcha", True))
    modules = _captcha_modules() if auto_captcha else None
    try:
        reloaded = False
        if not await captcha_visible(page):
            reloaded = await _reload_for_captcha(page)
        if auto_captcha:
            solved = bool(
                await slider_verify(
                    page, modules or [None, None], appear_timeout_ms=6000, max_attempts=3
                )
            )
        if not solved:
            if not reloaded and not await captcha_visible(page):
                await _reload_for_captcha(page)
            start = time.monotonic()
            appear_deadline = start + _CAPTCHA_APPEAR_TIMEOUT
            deadline = start + _CAPTCHA_MANUAL_TIMEOUT
            seen = False
            while time.monotonic() < deadline:
                visible = await captcha_visible(page)
                if visible and not seen:
                    seen = True
                    deadline = time.monotonic() + _CAPTCHA_MANUAL_TIMEOUT
                if seen and not visible:
                    solved = True
                    break
                if not seen and time.monotonic() >= appear_deadline:
                    logger.warn(
                        "等待页面出现验证码超时, 结束人工等待并回退后续流程.",
                        shift=True,
                    )
                    break
                await page.wait_for_timeout(1000)
    finally:
        if hidden:
            await hide_window(page)
    logger.event("人工介入", 状态="已解除" if solved else "超时", 原因="作业接口人机验证")
    return solved


async def _try_api_with_captcha(page, config, params: dict) -> dict:
    from modules.zhs_api import CaptchaRequiredError

    last_error = None
    for attempt in range(2):
        try:
            return await _try_zhidao_api(page, config, params)
        except CaptchaRequiredError as exc:
            last_error = exc
            if not getattr(exc, "retryable", True):
                logger.warn(
                    f"交卷阶段触发人机验证, 已中止重试以防重复交卷, 请手动核对交卷状态: {exc}"
                )
                logger.event(
                    "作业接口作答",
                    结果="交卷人机验证中止",
                    错误=logger.summarize_exception(exc),
                )
                break
            logger.warn(f"接口作答触发人机验证: {exc}")
            logger.event(
                "作业接口作答",
                结果="人机验证",
                错误=logger.summarize_exception(exc),
            )
            if attempt == 0 and await _settle_captcha(page, config):
                logger.info("人机验证已处理, 重试接口作答 ...")
                continue
            break
    raise last_error


async def _try_zhidao_api(page, config, params: dict) -> dict:
    """用浏览器 Cookie 构造加密 API 客户端并同步作答, 不修改页面."""
    from modules.ai_analysis_api import AiAnalysisApi
    from modules.answer_store import AiQuestionStore
    from modules.yidun_fp import get_session_fp, probe_fp_from_page
    from modules.zhidao_exam_api import ZhidaoExamApi
    from modules.zhidao_exam_worker import ZhidaoExamWorker
    from modules.zhidao_homework_api import ZhidaoHomeworkApi
    from modules.zhidao_homework_worker import ZhidaoHomeworkWorker
    from modules.zhs_api import ZhsApiClient

    cookies = await page.context.cookies()
    try:
        user_agent = await page.evaluate("navigator.userAgent")
    except Exception as exc:
        logger.debug(f"读取页面 User-Agent 失败: {exc}")
        user_agent = ""
    proxy = str(getattr(config, "proxy", "") or "").strip()
    client = ZhsApiClient(cookies, proxy=proxy, user_agent=user_agent)
    auto_submit = bool(llm.conf().get("auto_submit", False))
    enable_http_captcha = bool(getattr(config, "enableAutoCaptcha", True))
    page_context = getattr(page, "context", None)
    if enable_http_captcha and not get_session_fp(page_context):
        await probe_fp_from_page(page, context=page_context)
    def fp_provider(ctx=page_context):
        return get_session_fp(ctx)
    store = AiQuestionStore()
    course_id = params.get("courseId", "")

    import threading

    cancel_event = getattr(config, "_cancel_event", None) if config is not None else None
    if cancel_event is None:
        cancel_event = threading.Event()

    with client:
        if params["kind"] == "dohomework":
            threshold = getattr(config, "homeworkThreshold", 100)
            max_redo = getattr(config, "homeworkMaxRedo", 3)
            analysis_api = AiAnalysisApi(
                session=client.clone_session(), proxy=proxy, owns_session=True
            )
            worker = ZhidaoHomeworkWorker(
                ZhidaoHomeworkApi(client),
                course_id=course_id,
                store=store,
                analysis_api=analysis_api,
                auto_submit=auto_submit,
                target_score=float(threshold or 0),
                max_rounds=int(max_redo or 0),
                cancel_event=cancel_event,
                fp_provider=fp_provider,
                enable_http_captcha=enable_http_captcha,
            )
            try:
                return await asyncio.to_thread(
                    worker.run,
                    recruit_id=params.get("recruitId", ""),
                    course_id=course_id,
                    homework_id=params.get("examId", ""),
                    stu_exam_id=params.get("stuExamId", ""),
                    exam_id=params.get("examId", ""),
                    school_id=params.get("schoolId", ""),
                )
            except asyncio.CancelledError:
                cancel_event.set()
                raise
            finally:
                worker.close()
                analysis_api.close()

        worker = ZhidaoExamWorker(
            ZhidaoExamApi(client),
            course_id=course_id,
            store=store,
            auto_submit=auto_submit,
            cancel_event=cancel_event,
            fp_provider=fp_provider,
            enable_http_captcha=enable_http_captcha,
        )
        try:
            return await asyncio.to_thread(
                worker.run,
                recruit_id=params.get("recruitId", ""),
                course_id=course_id,
                exam_id=params.get("examId", ""),
                student_exam_id=params.get("stuExamId", ""),
                school_id=params.get("schoolId", ""),
            )
        except asyncio.CancelledError:
            cancel_event.set()
            raise
        finally:
            worker.close()


async def auto_answer_homework(
    page, config=None, *, skip_api: bool = False, api_answered_text: bool = False
) -> dict:
    """对当前智慧树作业/考试页作答; 校内课走 DOM+统一答题引擎, 知到走接口优先/视觉兜底。"""
    if is_hike_homework_url(getattr(page, "url", "")):
        return await auto_answer_hike_homework(page, config=config)
    stats = {"ok": 0, "fill": 0, "fail": 0, "submitted": False}
    force_redo = bool(getattr(config, "forceRedoAnswered", False))
    just_answered_text_via_api = bool(api_answered_text)

    params = {}
    if not skip_api:
        try:
            from modules.zhidao_homework_api import parse_exam_page_url

            params = parse_exam_page_url(getattr(page, "url", ""))
        except Exception as exc:
            logger.debug(f"解析作业/考试页 URL 参数失败: {exc}")
            params = {}
    if not skip_api and params and _api_enabled(config, params["kind"]):
        logger.info("检测到知到作业/考试页, 优先使用加密 API 明文作答 ...")
        logger.event("作业接口作答", 地址=getattr(page, "url", ""), 类型=params["kind"])
        try:
            api_stats = await _try_api_with_captcha(page, config, params)
        except Exception as exc:
            logger.warn(f"接口作答不可用, 回退视觉模型: {exc}")
            logger.event(
                "作业接口作答",
                结果="回退视觉",
                错误=logger.summarize_exception(exc),
            )
        else:
            if not api_stats.get("needs_vision"):
                logger.info(
                    "接口作答完成: 作答 {answered} 题, 已交卷={submitted}, 得分={score}".format(
                        answered=api_stats.get("answered", 0),
                        submitted=api_stats.get("submitted", False),
                        score=api_stats.get("score"),
                    )
                )
                logger.event("作业接口作答汇总", **api_stats)
                return api_stats
            logger.info("接口检测到图片题, 回退视觉模型逐题作答.")
            answered = int(api_stats.get("answered", 0) or 0)
            if answered:
                just_answered_text_via_api = True
                try:
                    await page.reload(wait_until="domcontentloaded", timeout=30000)
                except Exception as exc:
                    logger.debug(f"回退视觉前刷新页面失败: {exc}")

    if not llm.vision_enabled():
        logger.warn(
            "检测到作业/考试页, 但未配置视觉模型, 无法识别图片题干. "
            "请在设置的大模型卡片填写「视觉模型」（如 gpt-4o / Qwen2.5-VL / glm-4v）, 已跳过."
        )
        logger.event("作业答题", 结果="未配置视觉模型")
        return stats

    try:
        await page.wait_for_load_state("domcontentloaded", timeout=20000)
    except Exception as exc:
        logger.debug(f"等待作业页面加载完成超时或异常: {exc}")

    question = await _wait_question(page, timeout=30)
    if question is None:
        logger.warn("作业/考试页面未找到题目区域, 已跳过自动作答.")
        logger.event("作业答题", 结果="未找到题目")
        return stats

    auto_submit = bool(llm.conf().get("auto_submit", False))
    proxy = str(getattr(config, "proxy", "") or "").strip() or None
    logger.info(f"检测到作业/考试页面, 使用视觉模型逐题作答 ({llm.vision_label()}) ...")
    logger.event("作业答题", 视觉模型=llm.vision_label(), 自动提交=auto_submit)
    total = await _question_total(page)

    seen = set()
    stuck = False
    for index in range(1, 201):
        question = await _visible_question(page)
        if question is None:
            break
        dom_sig = await _signature(question)
        if dom_sig:
            if dom_sig in seen:
                logger.info("题目未切换（可能已到最后一题）, 停止作答.")
                break
            seen.add(dom_sig)
        if await _has_answer(question):
            should_skip_saved = (not force_redo) or (
                just_answered_text_via_api and not await _has_dom_image(question)
            )
            if should_skip_saved:
                if not dom_sig:
                    seen.add(f"answered:{index}")
                logger.info(f"第{index}题 已有答案（接口已保存）, 跳过视觉识别.")
                logger.event("作业答题", 题号=index, 结果="已作答跳过")
                advanced, had_next = await _goto_next(page, dom_sig or None)
                if advanced:
                    continue
                if had_next and not (total and len(seen) >= total):
                    stuck = True
                    logger.warn("点击下一题后题目未切换, 停止作答.")
                break
            logger.info(f"第{index}题 已有保存答案，已开启「重新作答」，继续重新作答.")
        qtype = await _question_type(question)
        options = await _visible_options(question)
        await _wait_question_images(question)
        try:
            shot = await question.screenshot(type="png", timeout=8000)
        except Exception as exc:
            stats["fail"] += 1
            logger.warn(f"第{index}题截图失败: {exc}")
            logger.event("作业答题", 题号=index, 结果="截图失败", 错误=logger.summarize_exception(exc))
            advanced, had_next = await _goto_next(page, dom_sig or None)
            if advanced:
                continue
            if had_next and not (total and len(seen) >= total):
                stuck = True
                logger.warn("点击下一题后题目未切换, 停止作答.")
            break
        if not dom_sig:
            sig = "img:" + hashlib.sha1(shot).hexdigest()[:16]
            if sig in seen:
                logger.info("题目未切换（可能已到最后一题）, 停止作答.")
                break
            seen.add(sig)

        try:
            reply = await asyncio.to_thread(
                llm.chat_vision_sync, shot, VISION_PROMPT, "image/png", None, proxy
            )
        except Exception as exc:
            stats["fail"] += 1
            logger.warn(f"第{index}题视觉模型请求失败: {exc}")
            logger.event("作业答题", 题号=index, 结果="请求失败", 错误=logger.summarize_exception(exc))
            advanced, had_next = await _goto_next(page, dom_sig or None)
            if advanced:
                continue
            if had_next and not (total and len(seen) >= total):
                stuck = True
                logger.warn("点击下一题后题目未切换, 停止作答.")
            break

        idxs, fill_text = parse_vision_answer(reply, len(options))
        if fill_text or (qtype == "fill" and not options):
            if fill_text and await _fill_question(question, fill_text):
                stats["fill"] += 1
                logger.info(f"第{index}题 已填空 -> 「{_brief(fill_text)}」")
                logger.event("作业答题", 题号=index, 题型="fill", 答案=_brief(fill_text), 结果="已填空")
            else:
                stats["fail"] += 1
                logger.warn(f"第{index}题 填空失败（视觉模型回复: {_brief(reply)}）")
                logger.event("作业答题", 题号=index, 题型="fill", 结果="填空失败", 回答=_brief(reply))
        elif idxs:
            matched = await _apply_choice(options, idxs, allow_uncheck=(qtype == "multiple"))
            answer = ",".join(chr(65 + i) for i in idxs)
            if matched == len(idxs):
                stats["ok"] += 1
                logger.info(f"第{index}题 已作答 -> {answer}")
                logger.event("作业答题", 题号=index, 题型=qtype, 答案=answer, 结果="已作答")
            else:
                stats["fail"] += 1
                logger.warn(f"第{index}题 选项点击失败（期望 {answer}, 成功 {matched}/{len(idxs)}）")
                logger.event("作业答题", 题号=index, 题型=qtype, 答案=answer, 结果="点击失败")
        else:
            stats["fail"] += 1
            logger.warn(f"第{index}题 视觉模型未给出可解析答案: {_brief(reply, 60)}")
            logger.event("作业答题", 题号=index, 题型=qtype, 结果="无法解析", 回答=_brief(reply))

        advanced, had_next = await _goto_next(page, dom_sig or None)
        if advanced:
            continue
        if had_next and not (total and len(seen) >= total):
            stuck = True
            logger.warn("点击下一题后题目未切换(可能有题未完成), 停止作答.")
        else:
            logger.info("已到最后一题, 结束逐题作答." if not total else f"已完成全部 {total} 题, 结束作答.")
        break

    logger.info(
        f"作业/考试作答完成: 选择 {stats['ok']} 题, 填空 {stats['fill']} 题, 失败 {stats['fail']} 题"
    )
    if stats["fail"]:
        logger.warn(f"有 {stats['fail']} 题未能作答, 提交前请人工核对.")
    if stuck and auto_submit:
        logger.warn("检测到翻页停滞, 为避免误提交, 本次只暂存答案, 请人工检查后手动提交.")
        await _save_or_submit(page, False)
        stats["submitted"] = False
    else:
        submitted = await _save_or_submit(page, auto_submit)
        stats["submitted"] = bool(submitted)
    logger.event("作业答题汇总", **stats, 自动提交=auto_submit, 已提交=stats["submitted"])
    return stats


def _brief(text: str, limit: int = 60) -> str:
    cleaned = " ".join(str(text or "").split())
    return cleaned if len(cleaned) <= limit else f"{cleaned[:limit]}..."