# encoding=utf-8
"""智慧树校内课 / 翻转课作业与考试（hiexam.zhihuishu.com/atHomeworkExam）自动作答引擎。

支持页面:
- 作业: hiexam.zhihuishu.com/atHomeworkExam/stu/homeworkQ/exerciseList/...
- 考试: hiexam.zhihuishu.com/atHomeworkExam/stu/examQ/examexercise/...

答题策略:
1. 文本题接入统一智能答题引擎: 外部题库（支持直出/辅助） -> 智慧树官方 AI -> 自定义大模型；
2. 纯图片题或含关键图片题干/选项时，自动切换配置的视觉模型截图识别；
3. 逐题点选/填空并经由「下一题」或答题卡切换保存；
4. 提交策略严格遵循 data/llm.json 的 auto_submit（默认仅作答暂存，不自动交卷）。
"""
from __future__ import annotations

import asyncio
import hashlib
import re

from modules import llm
from modules.answer_parser import (
    QuestionType,
    extract_answer_block,
    parse_homework_answer,
    parse_judge_answer,
    parse_vision_answer,
)
from modules.answer_service import LlmCircuitBreaker, QuestionBankHelper
from modules.homework import _settle_captcha
from modules.homework_dom import (
    CONFIRM_TEXTS as _CONFIRM_TEXTS,
    NEXT_TEXTS as _NEXT_TEXTS,
    SUBMIT_TEXTS as _SUBMIT_TEXTS,
    VISION_PROMPT,
    apply_choice as _apply_choice,
    confirm_dialog_loop,
    find_visible_options,
    find_visible_question,
    goto_next_by_clicks,
    save_or_submit_page,
    wait_for_question_change,
    wait_question_images as _wait_question_images,
    wait_visible_question,
)
from modules.logger import Logger
from modules.quiz_dom import TargetClosedError, click_button_by_text
from modules.runtime_bootstrap import resolve_cancel_event
from modules.text_utils import brief as _brief, compact_text, strip_think_tags
from modules.url_router import KIND_HIKE_EXAM, parse_hike_homework
from modules.zhidao_homework_worker import build_homework_prompt

logger = Logger()

_QUESTION_SELECTORS = (
    "div:has(> .questionContent)",
    ".questionBox",
    ".examPaper_subject",
)
_OPTION_SELECTORS = (
    ".optionUl label",
    "label",
    ".nodeLab",
    "input[type=radio]",
    "input[type=checkbox]",
)
_SAVE_TEXTS = ("暂存作业", "暂存试卷", "暂存", "保存作业", "保存")

_TYPE_TO_INT = {
    "single": int(QuestionType.SINGLE),
    "multiple": int(QuestionType.MULTIPLE),
    "fill": int(QuestionType.FILL),
    "judge": int(QuestionType.JUDGE),
}

JS_EXTRACT_HIKE_QUESTION = r"""
el => {
  const isVisible = (node) => {
    if (!node) return false;
    const r = node.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    const style = getComputedStyle(node);
    return style.display !== "none" && style.visibility !== "hidden";
  };
  const clean = (s) => String(s || "").replace(/\s+/g, " ").trim();
  const checkedRe = /(^|\s)(active|checked|selected|is-active|is-checked|is-selected|on)(\s|$)/i;

  // 1) Active answer-card item id (e.g. .jobclassallnumber-div li[questionid])
  let activeCardId = "";
  const cards = [...document.querySelectorAll(".jobclassallnumber-div li[questionid]")];
  for (const li of cards) {
    const cls = String(li.className || "");
    if (/(^|\s)(active|current|on|doing|selected|is-active|cur|now)(\s|$)/i.test(cls)) {
      activeCardId = String(li.getAttribute("questionid") || "").trim();
      if (activeCardId) break;
    }
  }

  // 2) Question id & type header
  const box = el.closest(".questionBox") || el;
  const readQid = (node) =>
    String(
      node.getAttribute("questionid")
      || node.getAttribute("data-questionid")
      || node.getAttribute("data-id")
      || ""
    ).trim();
  const questionId = activeCardId || readQid(el) || readQid(box);

  const titEl = el.querySelector(".questionTit")
    || box.querySelector(".questionTit")
    || document.querySelector(".questionTit");
  const typeText = clean(titEl ? titEl.innerText : "");

  // 3) Stem text
  const contentEl = el.querySelector(".questionContent") || el;
  const title = clean(contentEl.innerText || "");

  // 4) Visible options
  let optEls = [...el.querySelectorAll(".optionUl label")].filter(isVisible);
  if (!optEls.length) {
    optEls = [...el.querySelectorAll("label, .nodeLab")].filter(isVisible);
  }
  const options = optEls.map((node, idx) => {
    const inp = node.querySelector("input");
    const cls = String(node.className || "") + " " + String((node.parentElement && node.parentElement.className) || "");
    const checked = Boolean((inp && inp.checked) || checkedRe.test(cls));
    const inputType = inp ? String(inp.type || "").toLowerCase() : "";
    const imgs = [...node.querySelectorAll("img")].filter(img => {
      const src = String(img.getAttribute("src") || img.getAttribute("data-src") || "").trim();
      if (!src) return false;
      const r = img.getBoundingClientRect();
      return (r.width || img.naturalWidth || 0) >= 24 || (r.height || img.naturalHeight || 0) >= 24;
    });
    return {
      idx,
      text: clean(node.innerText || ""),
      checked,
      inputType,
      hasImage: imgs.length > 0,
    };
  });

  // 5) Visible text inputs / textareas
  const fillSelector = ".questiontextarea, .ShortAnswer-textarea, textarea, input[type=text], [contenteditable=true]";
  const fillEls = [...el.querySelectorAll(fillSelector)].filter((node) => {
    if (!isVisible(node)) return false;
    if (node.disabled || node.readOnly) return false;
    return true;
  });
  const fillValues = fillEls.map((node) => {
    const val = node.isContentEditable ? (node.innerText || "") : (node.value || "");
    return String(val).trim();
  });

  // 6) Images inside stem / options
  const stemImgs = [...contentEl.querySelectorAll("img")].filter(img => {
    const src = String(img.getAttribute("src") || img.getAttribute("data-src") || "").trim();
    if (!src) return false;
    const r = img.getBoundingClientRect();
    return (r.width || img.naturalWidth || 0) >= 24 || (r.height || img.naturalHeight || 0) >= 24;
  });
  const optionHasImage = options.some(o => o.hasImage);
  const imgSrcs = [...el.querySelectorAll("img")]
    .map(i => String(i.getAttribute("src") || i.getAttribute("data-src") || "").trim())
    .filter(Boolean);

  return {
    questionId,
    typeText,
    title,
    options,
    fillCount: fillEls.length,
    fillHasValue: fillValues.some(Boolean),
    hasAnswer: options.some(o => o.checked) || fillValues.some(Boolean),
    hasImage: stemImgs.length > 0 || optionHasImage,
    stemHasImage: stemImgs.length > 0,
    optionEmptyWithImage: options.some(o => o.hasImage && !o.text.replace(/^[A-Ha-h][\.、．:：]?\s*/, "")),
    imgSrcs: imgSrcs.slice(0, 8),
  };
}
"""

JS_FILL_HIKE_INPUTS = r"""
(el, values) => {
  const isVisible = (node) => {
    if (!node) return false;
    const r = node.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    const style = getComputedStyle(node);
    return style.display !== "none" && style.visibility !== "hidden";
  };
  const selector = ".questiontextarea, .ShortAnswer-textarea, textarea, input[type=text], [contenteditable=true]";
  const boxes = [...el.querySelectorAll(selector)].filter(node => isVisible(node) && !node.disabled && !node.readOnly);
  if (!boxes.length || !Array.isArray(values) || !values.length) return 0;

  const setNativeValue = (node, val) => {
    const proto = node.tagName === "TEXTAREA"
      ? window.HTMLTextAreaElement && window.HTMLTextAreaElement.prototype
      : window.HTMLInputElement && window.HTMLInputElement.prototype;
    const desc = proto ? Object.getOwnPropertyDescriptor(proto, "value") : null;
    if (desc && typeof desc.set === "function") {
      desc.set.call(node, val);
    } else {
      node.value = val;
    }
  };

  let filled = 0;
  if (boxes.length === 1) {
    const val = values.length === 1 ? String(values[0]) : values.map(String).join("\n");
    const box = boxes[0];
    box.focus();
    if (box.isContentEditable) box.innerText = val;
    else setNativeValue(box, val);
    box.dispatchEvent(new Event("input", { bubbles: true }));
    box.dispatchEvent(new Event("change", { bubbles: true }));
    box.blur();
    return 1;
  }

  const count = Math.min(boxes.length, values.length);
  for (let i = 0; i < count; i++) {
    const val = String(values[i] || "").trim();
    if (!val) continue;
    const box = boxes[i];
    box.focus();
    if (box.isContentEditable) box.innerText = val;
    else setNativeValue(box, val);
    box.dispatchEvent(new Event("input", { bubbles: true }));
    box.dispatchEvent(new Event("change", { bubbles: true }));
    box.blur();
    filled += 1;
  }
  return filled;
}
"""

JS_CLICK_HIKE_NEXT = r"""
() => {
  const isVisible = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    const style = getComputedStyle(el);
    return style.display !== "none" && style.visibility !== "hidden";
  };
  const isDisabled = (el) =>
    Boolean(el.disabled)
    || el.getAttribute("aria-disabled") === "true"
    || /(^|\s)(disabled|is-disabled|no-click)(\s|$)/i.test(String(el.className || ""));
  const norm = (s) => String(s || "").replace(/[\s\u3000]+/g, "");
  const nextWords = ["下一题", "下一页", "下一个", "下一步"];
  const prevWords = ["上一题", "上一页", "上一个", "上一步"];

  const switchBtns = [...document.querySelectorAll("span.Topicswitchingbtn, .Topicswitchingbtn")]
    .filter(el => isVisible(el) && !isDisabled(el));

  for (const btn of switchBtns) {
    const txt = norm(btn.innerText || btn.getAttribute("title") || "");
    if (nextWords.some(w => txt === w || txt.includes(w))) {
      btn.click();
      return true;
    }
  }

  const second = document.querySelector("span.Topicswitchingbtn:nth-child(2)");
  if (second && isVisible(second) && !isDisabled(second)) {
    const txt = norm(second.innerText || second.getAttribute("title") || "");
    if (!prevWords.some(w => txt.includes(w))) {
      second.click();
      return true;
    }
  }
  return false;
}
"""

JS_ANSWER_CARD_INFO = r"""
() => {
  const isVisible = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const selectors = [
    ".jobclassallnumber-div li[questionid]",
    ".answerCard_list li",
    ".answerCard li",
  ];
  for (const sel of selectors) {
    const items = [...document.querySelectorAll(sel)].filter(isVisible);
    if (!items.length) continue;
    return items.map((el, idx) => {
      const cls = String(el.className || "");
      return {
        idx,
        qid: String(el.getAttribute("questionid") || el.getAttribute("data-id") || idx),
        active: /(^|\s)(active|current|on|doing|selected|is-active|cur|now)(\s|$)/i.test(cls),
      };
    });
  }
  return [];
}
"""

JS_CLICK_CARD_INDEX = r"""
(targetIdx) => {
  const isVisible = (el) => {
    if (!el) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const selectors = [
    ".jobclassallnumber-div li[questionid]",
    ".answerCard_list li",
    ".answerCard li",
  ];
  for (const sel of selectors) {
    const items = [...document.querySelectorAll(sel)].filter(isVisible);
    if (items.length && items[targetIdx]) {
      items[targetIdx].click();
      return true;
    }
  }
  return false;
}
"""


def is_hike_homework_url(url: str | None) -> bool:
    """是否为智慧树校内课/翻转课作业或考试答题页 (hiexam.zhihuishu.com/atHomeworkExam)."""
    return bool(parse_hike_homework(url))


def resolve_question_type(info: dict) -> str:
    """结合题目标题 (.questionTit) 与表单控件推断题型: single / multiple / judge / fill."""
    type_text = str(info.get("typeText") or "")
    options = info.get("options") or []
    fill_count = int(info.get("fillCount") or 0)
    input_types = {str(o.get("inputType") or "").lower() for o in options}

    if "多选" in type_text or "checkbox" in input_types:
        return "multiple"
    if "判断" in type_text:
        return "judge"
    if any(
        kw in type_text
        for kw in ("填空", "问答", "简答", "名词解释", "论述", "计算", "主观")
    ):
        return "fill"
    if "单选" in type_text or "radio" in input_types:
        return "single"
    if fill_count > 0 and not options:
        return "fill"
    return "single" if options else "fill"


def build_question_signature(info: dict) -> str:
    qid = str(info.get("questionId") or "").strip()
    if qid:
        return f"qid:{qid}"
    title = str(info.get("title") or "").strip()
    opt_texts = [str(o.get("text") or "").strip() for o in (info.get("options") or [])]
    if title or any(opt_texts):
        payload = f"{title}||{'|'.join(opt_texts)}"
        return "txt:" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]
    srcs = info.get("imgSrcs") or []
    if srcs:
        return "img:" + hashlib.sha1("|".join(srcs).encode("utf-8")).hexdigest()[:16]
    return ""


def question_needs_vision(info: dict) -> bool:
    if not info.get("hasImage"):
        return False
    title_compact = compact_text(str(info.get("title") or ""))
    if info.get("stemHasImage") and len(title_compact) < 4:
        return True
    if info.get("optionEmptyWithImage"):
        return True
    return False


def _synthetic_question_dict(info: dict, qtype: str) -> dict:
    qtype_int = _TYPE_TO_INT.get(qtype, int(QuestionType.SINGLE))
    options = [
        {"id": str(idx), "content": str(opt.get("text") or "")}
        for idx, opt in enumerate(info.get("options") or [])
    ]
    return {
        "type": qtype_int,
        "content": str(info.get("title") or ""),
        "options": options,
    }


def parse_hike_ai_reply(
    reply: str,
    qtype: str,
    option_texts: list[str],
    fill_count: int = 1,
) -> tuple[list[int], list[str]]:
    """解析大模型对校内课单题的回复，返回 (选项下标列表, 填空文本列表)。"""
    text = str(reply or "").strip()
    if not text:
        return [], []

    qtype_int = _TYPE_TO_INT.get(qtype, int(QuestionType.SINGLE))
    synthetic = {
        "type": qtype_int,
        "options": [
            {"id": str(idx), "content": opt} for idx, opt in enumerate(option_texts)
        ],
    }

    ids, fills = parse_homework_answer(text, synthetic)
    if qtype == "fill":
        if fills:
            return [], fills
        _, vision_fill = parse_vision_answer(text, 0)
        if vision_fill:
            return [], [vision_fill]
        cleaned = extract_answer_block(text)
        cleaned = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", cleaned).strip()
        cleaned = strip_think_tags(cleaned).strip().strip("\"'")
        if cleaned:
            if fill_count > 1:
                parts = [p.strip() for p in re.split(r"[\r\n]+|###|#@#", cleaned) if p.strip()]
                if len(parts) >= 2:
                    return [], parts[:fill_count]
            return [], [cleaned]
        return [], []

    idxs: list[int] = []
    for item in ids:
        try:
            idx = int(item)
        except (TypeError, ValueError):
            continue
        if 0 <= idx < len(option_texts) and idx not in idxs:
            idxs.append(idx)
    if idxs:
        return (idxs[:1] if qtype in ("single", "judge") else idxs), []

    vision_idxs, _ = parse_vision_answer(text, len(option_texts))
    if vision_idxs:
        return (vision_idxs[:1] if qtype in ("single", "judge") else vision_idxs), []

    if qtype == "judge" or len(option_texts) == 2:
        judge_idxs = parse_judge_answer(text, option_texts)
        if judge_idxs:
            return judge_idxs[:1], []

    fallback_idxs = llm.to_indexes(strip_think_tags(text), option_texts)
    if fallback_idxs:
        return (fallback_idxs[:1] if qtype in ("single", "judge") else fallback_idxs), []
    return [], []


async def _visible_question(page):
    return await find_visible_question(page, _QUESTION_SELECTORS)


async def _wait_question(page, timeout: float = 30.0):
    return await wait_visible_question(
        page,
        _visible_question,
        timeout=timeout,
        reraise_target_closed=True,
    )


async def _visible_options(handle) -> list:
    return await find_visible_options(handle, _OPTION_SELECTORS)


async def _extract_question_info(handle) -> dict:
    try:
        info = await handle.evaluate(JS_EXTRACT_HIKE_QUESTION)
        return info if isinstance(info, dict) else {}
    except Exception:
        return {}


async def _question_signature(handle) -> str:
    return build_question_signature(await _extract_question_info(handle))


async def _answer_card_info(page) -> list[dict]:
    try:
        items = await page.evaluate(JS_ANSWER_CARD_INFO)
        return items if isinstance(items, list) else []
    except Exception:
        return []


async def _fill_inputs(handle, values: list[str]) -> int:
    try:
        return int(await handle.evaluate(JS_FILL_HIKE_INPUTS, list(values)) or 0)
    except Exception:
        return 0


async def _click_hike_next(page) -> bool:
    try:
        if bool(await page.evaluate(JS_CLICK_HIKE_NEXT)):
            return True
    except Exception as exc:
        logger.debug(f"点击校内课下一题按钮异常, 尝试文本匹配回退: {exc}")
    return await click_button_by_text(
        page, _NEXT_TEXTS, max_len=12, allow_substring=False
    )


async def _goto_next(
    page,
    current_sig: str | None,
    seen_qids: set[str],
    visited_card_idxs: set[int] | None = None,
) -> tuple[bool, bool]:
    """切换到下一题。优先点击「下一题」(Topicswitchingbtn)，兜底点击答题卡下一未访项。

    返回 (是否已切换, 是否存在可点翻页入口)。
    """
    visited_idxs = visited_card_idxs if visited_card_idxs is not None else set()
    advanced, had_button = await goto_next_by_clicks(
        page,
        click_next_fn=lambda: _click_hike_next(page),
        visible_fn=_visible_question,
        sig_fn=_question_signature,
        current_sig=current_sig,
        attempts=2,
    )
    if advanced:
        return True, True

    # 兜底：通过答题卡跳转到下一道未访题（支持单页无下一题按钮或从中间题续答场景）
    cards = await _answer_card_info(page)
    if cards:
        active_idx = next((i for i, c in enumerate(cards) if c.get("active")), -1)
        if active_idx >= 0:
            visited_idxs.add(active_idx)
        ordered = (
            cards[active_idx + 1 :] + cards[: max(active_idx, 0)]
            if active_idx >= 0
            else cards
        )
        for card in ordered:
            card_idx = int(card.get("idx", -1))
            if card_idx in visited_idxs:
                continue
            qid = str(card.get("qid") or "")
            if qid and f"qid:{qid}" in seen_qids:
                visited_idxs.add(card_idx)
                continue
            try:
                if await page.evaluate(JS_CLICK_CARD_INDEX, card_idx):
                    had_button = True
                    if await wait_for_question_change(
                        page,
                        _visible_question,
                        _question_signature,
                        current_sig,
                    ):
                        return True, True
            except Exception as exc:
                logger.debug(f"点击答题卡第 {card_idx} 项切换失败: {exc}")
                continue
    return False, had_button


async def _confirm_dialog(page) -> bool:
    return await confirm_dialog_loop(page, _CONFIRM_TEXTS)


async def _save_or_submit(page, auto_submit: bool, label: str = "校内课作业") -> bool:
    return await save_or_submit_page(
        page,
        auto_submit,
        click_fn=lambda p, texts: click_button_by_text(p, texts, max_len=12),
        confirm_fn=_confirm_dialog,
        save_texts=_SAVE_TEXTS,
        submit_texts=_SUBMIT_TEXTS,
        log=logger,
        label=label,
        event_name="校内课作业提交",
    )


async def _solve_with_vision(
    question_handle,
    option_count: int,
    proxy: str | None,
) -> tuple[list[int], list[str], str]:
    await _wait_question_images(question_handle)
    shot = await question_handle.screenshot(type="png", timeout=8000)
    reply = await asyncio.to_thread(
        llm.chat_vision_sync, shot, VISION_PROMPT, "image/png", None, proxy
    )
    idxs, fill_text = parse_vision_answer(reply, option_count)
    return idxs, ([fill_text] if fill_text else []), f"视觉:{llm.vision_label()}"


async def _solve_question(
    question_handle,
    info: dict,
    qtype: str,
    *,
    bank_helper: QuestionBankHelper,
    llm_breaker: LlmCircuitBreaker,
    zhidao_answerer=None,
    proxy: str | None = None,
) -> tuple[list[int], list[str], str]:
    option_texts = [str(o.get("text") or "") for o in (info.get("options") or [])]
    fill_count = max(1, int(info.get("fillCount") or 0))
    qtype_int = _TYPE_TO_INT.get(qtype, int(QuestionType.SINGLE))

    # 1) 纯图片题或图片选项无文本 -> 优先视觉模型
    if question_needs_vision(info):
        if llm.vision_enabled():
            return await _solve_with_vision(question_handle, len(option_texts), proxy)
        if not compact_text(str(info.get("title") or "")):
            raise ValueError("图片题干无文本且未配置视觉模型")

    # 2) 外部题库查询（支持直出或注入参考）
    bank_res = None
    bank_reference = ""
    bank_is_ai = None
    title_text = str(info.get("title") or "").strip()
    if title_text:
        try:
            bank_res = await asyncio.to_thread(
                bank_helper.query_result, title_text, option_texts, qtype_int
            )
        except Exception as exc:
            logger.debug(f"校内课外部题库查询降级: {exc}")
            bank_res = None

    if bank_res is not None:
        if qtype == "fill":
            direct_fills = bank_helper.resolve_direct_fill(bank_res)
            if direct_fills:
                return [], direct_fills, "外部题库"
        else:
            direct_idxs = bank_helper.resolve_direct_options(
                bank_res, option_texts, qtype_int
            )
            if direct_idxs:
                resolved = [
                    int(i)
                    for i in direct_idxs
                    if isinstance(i, int) and 0 <= i < len(option_texts)
                ]
                if resolved:
                    return (
                        resolved[:1] if qtype in ("single", "judge") else resolved
                    ), [], "外部题库"
        bank_reference = str(bank_res.answer or "").strip()
        bank_is_ai = bank_res.ai

    # 3) 文本大模型链：智慧树 AI -> 自定义大模型
    synthetic = _synthetic_question_dict(info, qtype)
    prompt = build_homework_prompt(
        synthetic,
        bank_reference=bank_reference,
        bank_is_ai=bank_is_ai,
    )
    if qtype == "fill" and fill_count > 1:
        prompt += f"\n本题共有 {fill_count} 个空，请按顺序输出包含 {fill_count} 个字符串的 JSON 数组。"

    providers = []
    if zhidao_answerer is not None:
        providers.append(("智慧树AI", lambda: zhidao_answerer(prompt), False))
    if llm.enabled():
        providers.append(
            (
                llm.provider_label(),
                lambda: llm.chat_sync(prompt, json_mode=False, proxy=proxy, stream=True),
                True,
            )
        )

    def _validate(raw):
        idxs, fills = parse_hike_ai_reply(
            str(raw or ""), qtype, option_texts, fill_count=fill_count
        )
        if qtype == "fill":
            return ([], fills) if fills else None
        return (idxs, []) if idxs else None

    if providers:
        try:
            provider_name, parsed_ans = await asyncio.to_thread(
                llm_breaker.run_fallback_chain,
                providers,
                validate=_validate,
                fail_log_prefix="校内课答题",
            )
            idxs, fills = parsed_ans
            return idxs, fills, provider_name
        except Exception as exc:
            if info.get("hasImage") and llm.vision_enabled():
                logger.debug(f"文本模型未解出含图题目, 尝试视觉模型兜底: {exc}")
                return await _solve_with_vision(
                    question_handle, len(option_texts), proxy
                )
            raise

    # 4) 无文本模型时，如配置了视觉模型仍可截图作答
    if llm.vision_enabled():
        return await _solve_with_vision(question_handle, len(option_texts), proxy)

    raise ValueError("未配置可用的答题源（智慧树 AI / 自定义大模型 / 视觉模型 / 外部题库）")


async def auto_answer_hike_homework(
    page, config=None, *, parsed: dict | None = None
) -> dict:
    """对当前智慧树校内课/翻转课作业或考试页 (atHomeworkExam) 逐题自动作答。"""
    stats = {
        "ok": 0,
        "fill": 0,
        "fail": 0,
        "skipped": 0,
        "answered": 0,
        "submitted": False,
    }
    url = str(getattr(page, "url", "") or "")
    route_info = parsed or parse_hike_homework(url)
    is_exam = route_info.get("kind") == KIND_HIKE_EXAM
    label = "校内课考试" if is_exam else "校内课作业"
    bank_scope = "zhidao_exam" if is_exam else "zhidao_homework"

    force_redo = bool(getattr(config, "forceRedoAnswered", False))
    auto_submit = bool(llm.conf().get("auto_submit", False))
    proxy = str(getattr(config, "proxy", "") or "").strip() or None
    cancel_event = resolve_cancel_event(config)

    try:
        await page.wait_for_load_state("domcontentloaded", timeout=20000)
    except Exception as exc:
        logger.debug(f"等待{label}页面加载完成超时或异常: {exc}")

    # 若触发人机验证先处理
    try:
        from modules.captcha.slider import captcha_visible

        if await captcha_visible(page):
            await _settle_captcha(page, config)
    except Exception as exc:
        logger.debug(f"检测或处理{label}页人机验证异常: {exc}")

    question = await _wait_question(page, timeout=30.0)
    if question is None:
        logger.warn(f"{label}页面未找到题目区域, 已跳过自动作答.")
        logger.event("校内课作业答题", 类型=label, 结果="未找到题目")
        return stats

    from modules.quiz_page import make_zhidao_answerer

    zhidao_answerer = None
    try:
        zhidao_answerer = await make_zhidao_answerer(page, config)
    except Exception as exc:
        logger.debug(f"初始化智慧树 AI 答题源失败: {exc}")

    bank_helper = QuestionBankHelper(proxy=proxy or "", scope=bank_scope)
    llm_breaker = LlmCircuitBreaker()

    try:
        if (
            zhidao_answerer is None
            and not llm.enabled()
            and not llm.vision_enabled()
            and not (bank_helper.is_direct_first() and bank_helper.can_query())
        ):
            logger.warn(
                f"检测到{label}页, 但未配置可用答题源（大模型 / 视觉模型 / 外部题库）, 已跳过."
            )
            logger.event("校内课作业答题", 类型=label, 结果="未配置答题源")
            return stats

        cards = await _answer_card_info(page)
        total = len(cards)
        logger.info(
            f"检测到{label}页面, 开始逐题自动作答"
            + (f"（共 {total} 题）" if total else "")
            + f", 自动提交={auto_submit} ..."
        )
        logger.event(
            "校内课作业答题",
            类型=label,
            地址=url,
            总题数=total,
            自动提交=auto_submit,
        )

        seen: set[str] = set()
        visited_card_idxs: set[int] = set()
        stuck = False
        cancelled = False
        max_steps = max(200, total + 10) if total else 200

        for index in range(1, max_steps + 1):
            if cancel_event.is_set():
                cancelled = True
                logger.warn(f"收到停止信号, 已中止{label}作答.")
                break

            question = await _visible_question(page)
            if question is None:
                break

            info = await _extract_question_info(question)
            sig = build_question_signature(info)
            if sig:
                if sig in seen:
                    logger.info("题目未切换（可能已遍历全部题目）, 停止作答.")
                    break
                seen.add(sig)
            else:
                seen.add(f"step:{index}")

            qtype = resolve_question_type(info)
            q_brief = _brief(str(info.get("title") or f"第{index}题"), 48)

            if info.get("hasAnswer") and not force_redo:
                stats["skipped"] += 1
                logger.info(f"第{index}题 已有答案, 跳过: {q_brief}")
                logger.event("校内课作业答题", 题号=index, 题型=qtype, 结果="已作答跳过")
                advanced, had_next = await _goto_next(
                    page, sig or None, seen, visited_card_idxs
                )
                if advanced:
                    continue
                if had_next and not (total and len(seen) >= total):
                    stuck = True
                    logger.warn("点击下一题后题目未切换, 停止作答.")
                break

            if info.get("hasAnswer") and force_redo:
                logger.info(f"第{index}题 已有答案, 已开启「重新作答」, 继续重做: {q_brief}")

            try:
                idxs, fills, source = await _solve_question(
                    question,
                    info,
                    qtype,
                    bank_helper=bank_helper,
                    llm_breaker=llm_breaker,
                    zhidao_answerer=zhidao_answerer,
                    proxy=proxy,
                )
            except TargetClosedError:
                raise
            except Exception as exc:
                stats["fail"] += 1
                logger.warn(f"第{index}题 求解失败: {exc} ({q_brief})")
                logger.event(
                    "校内课作业答题",
                    题号=index,
                    题型=qtype,
                    结果="求解失败",
                    错误=logger.summarize_exception(exc),
                )
                advanced, had_next = await _goto_next(
                    page, sig or None, seen, visited_card_idxs
                )
                if advanced:
                    continue
                if had_next and not (total and len(seen) >= total):
                    stuck = True
                    logger.warn("点击下一题后题目未切换, 停止作答.")
                break

            if qtype == "fill" or (fills and not idxs):
                filled_count = await _fill_inputs(question, fills) if fills else 0
                if filled_count > 0:
                    stats["fill"] += 1
                    ans_brief = _brief(" / ".join(fills), 60)
                    logger.info(f"第{index}题 已填空({source}): {q_brief} -> 「{ans_brief}」")
                    logger.event(
                        "校内课作业答题",
                        题号=index,
                        题型="fill",
                        来源=source,
                        答案=ans_brief,
                        结果="已填空",
                    )
                else:
                    stats["fail"] += 1
                    logger.warn(f"第{index}题 填空写入失败: {q_brief}")
                    logger.event(
                        "校内课作业答题",
                        题号=index,
                        题型="fill",
                        来源=source,
                        结果="填空失败",
                    )
            elif idxs:
                options = await _visible_options(question)
                valid_idxs = [i for i in idxs if 0 <= i < len(options)]
                matched = (
                    await _apply_choice(
                        options,
                        valid_idxs,
                        allow_uncheck=(qtype == "multiple"),
                    )
                    if valid_idxs
                    else 0
                )
                answer_letters = ",".join(chr(65 + i) for i in valid_idxs)
                if valid_idxs and matched == len(valid_idxs):
                    stats["ok"] += 1
                    logger.info(
                        f"第{index}题 已作答({source}): {q_brief} -> {answer_letters}"
                    )
                    logger.event(
                        "校内课作业答题",
                        题号=index,
                        题型=qtype,
                        来源=source,
                        答案=answer_letters,
                        结果="已作答",
                    )
                else:
                    stats["fail"] += 1
                    logger.warn(
                        f"第{index}题 选项点击失败（期望 {answer_letters or idxs}, 成功 {matched}/{len(valid_idxs)}）"
                    )
                    logger.event(
                        "校内课作业答题",
                        题号=index,
                        题型=qtype,
                        来源=source,
                        答案=answer_letters,
                        结果="点击失败",
                    )
            else:
                stats["fail"] += 1
                logger.warn(f"第{index}题 未获得有效答案: {q_brief}")
                logger.event("校内课作业答题", 题号=index, 题型=qtype, 结果="无有效答案")

            await page.wait_for_timeout(300)
            advanced, had_next = await _goto_next(
                page, sig or None, seen, visited_card_idxs
            )
            if advanced:
                continue
            if had_next and not (total and len(seen) >= total):
                stuck = True
                logger.warn("点击下一题后题目未切换, 停止作答.")
            else:
                logger.info(
                    "已到最后一题, 结束逐题作答."
                    if not total
                    else f"已处理全部 {total} 题, 结束作答."
                )
            break

        stats["answered"] = stats["ok"] + stats["fill"]
        logger.info(
            f"{label}作答完成: 选择 {stats['ok']} 题, 填空 {stats['fill']} 题, "
            f"跳过 {stats['skipped']} 题, 失败 {stats['fail']} 题"
        )
        if stats["fail"]:
            logger.warn(f"有 {stats['fail']} 题未能作答, 提交前请人工核对.")

        if cancelled:
            logger.warn(f"任务已取消, 放弃自动提交{label}.")
            stats["submitted"] = False
        elif stuck and auto_submit:
            logger.warn("检测到翻页停滞, 为避免误提交, 本次只暂存答案, 请人工检查后手动提交.")
            await _save_or_submit(page, False, label=label)
            stats["submitted"] = False
        else:
            await page.wait_for_timeout(500)
            stats["submitted"] = bool(await _save_or_submit(page, auto_submit, label=label))

        logger.event(
            "校内课作业答题汇总",
            类型=label,
            **stats,
            自动提交=auto_submit,
        )
        return stats
    finally:
        bank_helper.log_stats()
        bank_helper.close()
        close_ai = getattr(zhidao_answerer, "close", None)
        if callable(close_ai):
            try:
                close_ai()
            except Exception as exc:
                logger.debug(f"关闭智慧树 AI 答题会话失败: {exc}")
