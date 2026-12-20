# encoding=utf-8
"""校内课 / 翻转课（Hike）作业列表自动扫描与顺序作答阶段。

流程：
1. 优先复用浏览器会话 Cookie 通过官方接口
   `GET https://hiexam-server.zhihuishu.com/zhsathome/homeworkUser/List`
   （`completeTab=2` 未完成，支持分页与 CAS SSO 换票重试）拉取未完成作业；
2. 接口不可用时，自动回退打开 `https://wenda.zhihuishu.com/stu/courseInfo/homeworkExam/?courseId=<cid>`，
   通过页内会话 `fetch` 或 Vue 组件数据提取未完成作业；
3. 过滤出可在线作答的客观/组卷作业（`status in (1, 2)`、未截止禁止提交且 `paperId > 0`），
   依次跳转 `hiexam.zhihuishu.com/atHomeworkExam/stu/homeworkQ/exerciseList/...`
   并调用 `homework.auto_answer_hike_homework` 自动作答。
"""
from __future__ import annotations

import asyncio
import sys
import time
from urllib.parse import quote

from playwright.async_api import Page, TimeoutError as PlaywrightTimeoutError

from modules import homework, quiz_page
from modules.hike_navigation import parse_hike_course_url
from modules.login import is_login_page
from modules.quiz_dom import TargetClosedError
from modules.runtime_bootstrap import resolve_cancel_event
from modules.url_router import parse_hike_homework_list, parse_url

HIKE_HOMEWORK_PAGE_URL = "https://wenda.zhihuishu.com/stu/courseInfo/homeworkExam/"
HIKE_HOMEWORK_LIST_URL = (
    "https://hiexam-server.zhihuishu.com/zhsathome/homeworkUser/List"
)
HIKE_HOMEWORK_SSO_URL = HIKE_HOMEWORK_LIST_URL
HIKE_EXERCISE_URL_PREFIX = (
    "https://hiexam.zhihuishu.com/atHomeworkExam/stu/homeworkQ/exerciseList"
)

_API_TIMEOUT = 15
_DEFAULT_PAGE_SIZE = 20
_MAX_PAGES = 20


def _av(name: str, fallback):
    """兼容测试通过 patch.object(Autovisor, ...) 替换运行时依赖。"""
    mod = sys.modules.get("Autovisor")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return fallback


def build_hike_homework_list_url(course_id: str) -> str:
    """构造校内课 / 翻转课作业考试列表页 URL。"""
    cid = str(course_id or "").strip()
    if not cid:
        return ""
    return f"{HIKE_HOMEWORK_PAGE_URL}?courseId={quote(cid, safe='')}"


def build_hike_exercise_url(homework_id: str, course_id: str) -> str:
    """构造校内课在线作业答题页（exerciseList）直达 URL。"""
    hw_id = str(homework_id or "").strip()
    cid = str(course_id or "").strip()
    if not hw_id or not cid:
        return ""
    return (
        f"{HIKE_EXERCISE_URL_PREFIX}/"
        f"{quote(hw_id, safe='')}/exerciseList/7/6/{quote(cid, safe='')}"
    )


def _as_int(value, default: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _as_id(value) -> str:
    if isinstance(value, bool) or value is None:
        return ""
    text = str(value).strip()
    return "" if not text or text == "0" else text


def classify_hike_homework_item(item: dict, course_id: str) -> tuple[str, dict]:
    """按 wenda homeworkExam 前端规则归类单条作业记录。

    返回 (category, normalized_item):
    - ``actionable``: 未完成/被打回、可提交且 ``paperId > 0``（在线组卷作业）
    - ``skip_non_paper``: 未完成/被打回但 ``paperId <= 0``（主观/附件作业）
    - ``skip_ended``: 未完成但 ``isEndSubmit == 1``（已截止禁止提交）
    - ``skip_done``: 已提交/批阅中/已批阅/已出分（``status not in (1, 2)``）
    - ``invalid``: 缺少有效 ``homeworkId`` 或 ``courseId``
    """
    if not isinstance(item, dict):
        return "invalid", {}
    cid = str(course_id or item.get("courseId") or "").strip()
    hw_id = _as_id(item.get("homeworkId") or item.get("id"))
    if not cid or not hw_id:
        return "invalid", {}

    title = str(item.get("title") or item.get("homeworkName") or "").strip() or f"作业 #{hw_id}"
    status = _as_int(item.get("status"), default=0)
    paper_id = _as_int(item.get("paperId"), default=0)
    is_end_submit = _as_int(item.get("isEndSubmit"), default=0)

    normalized = {
        "homeworkId": hw_id,
        "courseId": cid,
        "title": title,
        "status": status,
        "paperId": paper_id,
        "isEndSubmit": is_end_submit,
        "endTime": item.get("endTime"),
        "url": build_hike_exercise_url(hw_id, cid) if paper_id > 0 else "",
        "raw": item,
    }

    if status not in (1, 2):
        return "skip_done", normalized
    # 官方前端规则：status === 1 且 isEndSubmit === 1 显示「查看作业」不可作答；
    # status === 2（被打回）显示「重新做题」允许重做。
    if status == 1 and is_end_submit == 1:
        return "skip_ended", normalized
    if paper_id <= 0:
        return "skip_non_paper", normalized
    return "actionable", normalized


def select_pending_hike_homeworks(
    items: list[dict], course_id: str
) -> tuple[list[dict], list[dict]]:
    """从原始作业列表中去重并筛选待自动作答的在线作业与需提示跳过的未完成作业。"""
    actionable: list[dict] = []
    skipped: list[dict] = []
    seen: set[str] = set()
    for raw in items or ():
        category, normalized = classify_hike_homework_item(raw, course_id)
        if category == "invalid":
            continue
        hw_id = normalized["homeworkId"]
        if hw_id in seen:
            continue
        seen.add(hw_id)
        if category == "actionable":
            actionable.append(normalized)
        elif category == "skip_non_paper":
            skipped.append({**normalized, "reason": "non_paper"})
        elif category == "skip_ended":
            skipped.append({**normalized, "reason": "ended"})
    return actionable, skipped


def _has_host_cookie(session, host: str, names: tuple[str, ...]) -> bool:
    jar = getattr(session, "cookies", None)
    if jar is None:
        return False
    target = host.lower()
    allowed = set(names)
    for cookie in jar:
        if getattr(cookie, "name", "") not in allowed:
            continue
        domain = str(getattr(cookie, "domain", "") or "").lstrip(".").lower()
        if domain == target or (domain and target.endswith("." + domain)):
            if getattr(cookie, "value", ""):
                return True
    return False


def _is_hiexam_auth_error(
    status: int,
    headers: dict | None,
    body: dict | None,
    *,
    non_json: bool = False,
) -> bool:
    if status in (401, 403):
        return True
    hdrs = headers or {}
    for k, v in hdrs.items():
        if str(k).lower() == "loginstatus" and str(v or "").strip().lower() == "timeout":
            return True
    if non_json or not isinstance(body, dict):
        return True
    code = body.get("code")
    st = str(body.get("status") or "").strip()
    msg = str(body.get("message") or body.get("msg") or "").lower()
    return bool(
        code in (401, 403, "401", "403")
        or st in ("401", "403")
        or any(tok in msg for tok in ("未登录", "unauthorized", "forbidden", "timeout"))
    )


def _hiexam_get_json(
    client,
    url: str,
    params: dict,
    *,
    state: dict,
    own_client: bool = False,
) -> tuple[int, dict | None, bool]:
    """带 hiexam-server 单次 CAS SSO 换票重试的只读 GET 请求。"""
    headers = {
        "Origin": "https://wenda.zhihuishu.com",
        "Referer": "https://wenda.zhihuishu.com/",
    }

    def _ensure_sso_once() -> None:
        if state.get("refreshed"):
            return
        state["refreshed"] = True
        ensure_fn = getattr(client, "ensure_service_sso", None)
        if callable(ensure_fn):
            ensure_fn(HIKE_HOMEWORK_SSO_URL)

    def _once() -> tuple[int, dict | None, bool]:
        lock = getattr(client, "lock", None)
        if lock is not None:
            with lock:
                resp = client.session.get(
                    url, params=params, headers=headers, timeout=_API_TIMEOUT
                )
        else:
            resp = client.session.get(
                url, params=params, headers=headers, timeout=_API_TIMEOUT
            )
        status = int(getattr(resp, "status_code", 0) or 0)
        resp_headers = dict(getattr(resp, "headers", None) or {})
        if status in (401, 403):
            return status, None, True
        for k, v in resp_headers.items():
            if str(k).lower() == "loginstatus" and str(v or "").strip().lower() == "timeout":
                return status, None, True
        if status != 200:
            return status, None, False
        try:
            body = resp.json()
        except ValueError:
            return status, None, True
        if not isinstance(body, dict):
            return status, None, True
        return status, body, _is_hiexam_auth_error(status, resp_headers, body)

    if (
        own_client
        and not state.get("refreshed")
        and not _has_host_cookie(
            client.session, "hiexam-server.zhihuishu.com", ("SESSION", "JSESSIONID")
        )
    ):
        _ensure_sso_once()

    status, body, need_retry = _once()
    if need_retry and not state.get("refreshed"):
        _ensure_sso_once()
        status, body, need_retry = _once()
    return status, body, need_retry


def fetch_hike_homeworks_via_api(
    client,
    course_id: str,
    *,
    uuid: str = "",
    own_client: bool = False,
    sso_state: dict | None = None,
    complete_tab: int = 2,
    page_size: int = _DEFAULT_PAGE_SIZE,
    max_pages: int = _MAX_PAGES,
    logger=None,
) -> tuple[bool, list[dict]]:
    """分页调用 hiexam-server 官方接口拉取校内课作业列表（completeTab=2 为未完成）。"""
    cid = str(course_id or "").strip()
    if not cid or client is None:
        return False, []
    state = sso_state if sso_state is not None else {"refreshed": False}
    effective_page_size = max(1, int(page_size or _DEFAULT_PAGE_SIZE))
    effective_max_pages = max(1, int(max_pages or _MAX_PAGES))

    collected: list[dict] = []
    try:
        for page_index in range(1, effective_max_pages + 1):
            params = {
                "courseId": cid,
                "pageIndex": page_index,
                "pageSize": effective_page_size,
                "key": "",
                "completeTab": complete_tab,
                "dateFormate": int(time.time() * 1000),
            }
            if uuid:
                params["uuid"] = uuid

            status, body, auth_err = _hiexam_get_json(
                client,
                HIKE_HOMEWORK_LIST_URL,
                params,
                state=state,
                own_client=own_client,
            )
            if status != 200 or auth_err or not isinstance(body, dict):
                if page_index == 1:
                    return False, []
                break
            if str(body.get("status") or "").strip() not in ("200", "0"):
                if page_index == 1:
                    return False, []
                break
            rt = body.get("rt")
            if not isinstance(rt, dict):
                if page_index == 1:
                    return True, []
                break
            page_items = rt.get("list")
            if not isinstance(page_items, list):
                if page_index == 1:
                    return True, []
                break
            collected.extend(item for item in page_items if isinstance(item, dict))
            row_count = _as_int(rt.get("rowCount"), default=len(collected))
            if not page_items or len(collected) >= row_count or len(page_items) < effective_page_size:
                break
        return True, collected
    except Exception as exc:
        if logger:
            logger.debug(f"接口拉取校内课作业列表失败 (courseId={cid}): {exc}")
        return False, []


def _fetch_hike_homeworks_from_cookies(
    cookies,
    course_id: str,
    *,
    proxy: str = "",
    logger=None,
) -> tuple[bool, list[dict]]:
    from modules.zhs_api import ZhsApiClient, extract_caslogc_info

    if not cookies:
        return False, []
    client = ZhsApiClient(
        cookies,
        proxy=proxy,
        total_retries=1,
        timeout=_API_TIMEOUT,
    )
    try:
        caslogc = extract_caslogc_info(cookies)
        uuid = str(caslogc.get("uuid") or "").strip()
        return fetch_hike_homeworks_via_api(
            client,
            course_id,
            uuid=uuid,
            own_client=True,
            logger=logger,
        )
    finally:
        client.close()


_JS_FETCH_HOMEWORK_LIST = r"""
async ({ baseUrl, courseId, pageSize, maxPages }) => {
  const getUuid = () => {
    try {
      const m = document.cookie.match(/(?:^|;\s*)CASLOGC=([^;]+)/);
      if (!m) return "";
      const parsed = JSON.parse(decodeURIComponent(m[1]));
      return parsed && parsed.uuid ? String(parsed.uuid) : "";
    } catch (_) {
      return "";
    }
  };
  const uuid = getUuid();
  const collected = [];
  for (let pageIndex = 1; pageIndex <= maxPages; pageIndex++) {
    const qs = new URLSearchParams({
      courseId: String(courseId),
      pageIndex: String(pageIndex),
      pageSize: String(pageSize),
      key: "",
      completeTab: "2",
      dateFormate: String(Date.now()),
    });
    if (uuid) qs.set("uuid", uuid);
    const resp = await fetch(`${baseUrl}?${qs.toString()}`, { credentials: "include" });
    if (!resp.ok) return { ok: pageIndex > 1, items: collected };
    const loginStatus = (resp.headers.get("loginstatus") || "").toLowerCase();
    if (loginStatus === "timeout") return { ok: false, items: [] };
    let data = null;
    try {
      data = await resp.json();
    } catch (_) {
      return { ok: false, items: [] };
    }
    if (!data || String(data.status || "") !== "200") {
      return { ok: pageIndex > 1, items: collected };
    }
    const rt = data.rt || {};
    const list = Array.isArray(rt.list) ? rt.list : [];
    for (const item of list) {
      if (item && typeof item === "object") collected.push(item);
    }
    const rowCount = Number(rt.rowCount || collected.length);
    if (!list.length || collected.length >= rowCount || list.length < pageSize) {
      break;
    }
  }
  return { ok: true, items: collected };
}
"""

_JS_READ_VUE_HOMEWORK_ITEMS = r"""
() => {
  const items = [];
  const nodes = document.querySelectorAll(".homework-content .homework-item, .homework-item");
  for (const el of nodes) {
    const vm = el.__vue__;
    const data = vm && (vm.itemData || (vm.$props && vm.$props.itemData));
    if (data && typeof data === "object" && data.homeworkId) {
      items.push({
        homeworkId: data.homeworkId,
        title: data.title || "",
        status: data.status,
        paperId: data.paperId,
        isEndSubmit: data.isEndSubmit,
        endTime: data.endTime,
      });
    }
  }
  const noData = Boolean(document.querySelector(".homework-content ~ .no-data, .no-data"));
  const hasTabs = Boolean(document.querySelector(".state-tabs"));
  return { items, noData, hasTabs };
}
"""


async def _fetch_hike_homeworks_via_browser(
    page: Page,
    course_id: str,
    *,
    logger=None,
) -> tuple[bool, list[dict]]:
    """浏览器回退：打开 wenda 作业考试列表页并通过页内 fetch 或 Vue 数据提取未完成作业。"""
    list_url = build_hike_homework_list_url(course_id)
    if not list_url:
        return False, []
    try:
        current_list = parse_hike_homework_list(getattr(page, "url", ""))
        if current_list.get("courseId") != course_id:
            try:
                await page.goto(list_url, wait_until="domcontentloaded", timeout=30000)
            except PlaywrightTimeoutError:
                pass
        if is_login_page(str(getattr(page, "url", "") or "")):
            return False, []
        try:
            await page.wait_for_selector(
                ".homework-item, .no-data, .state-tabs",
                state="attached",
                timeout=10000,
            )
        except PlaywrightTimeoutError:
            pass
        if is_login_page(str(getattr(page, "url", "") or "")):
            return False, []

        # 1) 优先在页面会话上下文内调用官方未完成作业接口
        try:
            res = await page.evaluate(
                _JS_FETCH_HOMEWORK_LIST,
                {
                    "baseUrl": HIKE_HOMEWORK_LIST_URL,
                    "courseId": course_id,
                    "pageSize": _DEFAULT_PAGE_SIZE,
                    "maxPages": _MAX_PAGES,
                },
            )
            if isinstance(res, dict) and res.get("ok"):
                items = res.get("items")
                return True, (list(items) if isinstance(items, list) else [])
        except Exception as exc:
            if logger:
                logger.debug(f"作业页内 fetch homeworkUser/List 失败: {exc}")

        # 2) 兜底：切到「未完成」标签页并读取 Vue 组件绑定的 itemData
        try:
            unfinished_tab = page.locator('.state-tabs .menu-pane[data-type="2"]').first
            if await unfinished_tab.count() > 0:
                await unfinished_tab.click(timeout=5000)
                await page.wait_for_timeout(1500)
        except Exception as exc:
            if logger:
                logger.debug(f"切换「未完成」标签失败: {exc}")

        try:
            dom_res = await page.evaluate(_JS_READ_VUE_HOMEWORK_ITEMS)
            if isinstance(dom_res, dict):
                items = dom_res.get("items") or []
                if items:
                    return True, list(items)
                if dom_res.get("noData") or dom_res.get("hasTabs"):
                    return True, []
        except Exception as exc:
            if logger:
                logger.debug(f"读取作业列表页 Vue 数据失败: {exc}")
    except TargetClosedError:
        raise
    except Exception as exc:
        if logger:
            logger.debug(f"经由 wenda 作业列表页扫描校内课作业失败: {exc}")
    return False, []


def _extract_hike_course_id(hike_info: dict | None, course_url: str, page) -> str:
    cid = str((hike_info or {}).get("courseId") or "").strip()
    if cid:
        return cid
    for candidate in (course_url, getattr(page, "url", "")):
        parsed = parse_hike_course_url(str(candidate or "")) or parse_hike_homework_list(
            str(candidate or "")
        )
        cid = str(parsed.get("courseId") or "").strip()
        if cid:
            return cid
    return ""


async def run_hike_assessment_stage(
    page: Page,
    course_url: str,
    hike_info: dict | None,
    config,
    logger,
) -> dict:
    """校内课 / 翻转课：自动扫描未完成在线作业并依次跳转完成作答。"""
    course_id = _extract_hike_course_id(hike_info, course_url, page)
    summary = {
        "course_id": course_id,
        "homework": {
            "found": 0,
            "done": 0,
            "skipped": 0,
            "failed": 0,
            "details": [],
        },
    }
    if not course_id:
        return summary

    hw_mod = _av("homework", homework)
    qp_mod = _av("quiz_page", quiz_page)
    cancel_event = resolve_cancel_event(config)
    proxy = str(getattr(config, "proxy", "") or "").strip()
    auto_submit = bool(qp_mod.llm.conf().get("auto_submit", False))

    logger.section("校内课作业")
    hw_summary = summary["homework"]

    # 1. 优先复用浏览器 Cookie 走官方作业列表接口，失败回退 wenda 作业考试页
    scan_ok = False
    raw_items: list[dict] = []
    context = getattr(page, "context", None)
    if context is not None and hasattr(context, "cookies"):
        try:
            cookies = await context.cookies()
            if cookies:
                scan_ok, raw_items = await asyncio.to_thread(
                    _fetch_hike_homeworks_from_cookies,
                    cookies,
                    course_id,
                    proxy=proxy,
                    logger=logger,
                )
        except Exception as exc:
            logger.debug(f"通过浏览器 Cookie 扫描校内课作业失败 (courseId={course_id}): {exc}")

    if not scan_ok:
        logger.info("正在通过校内课作业列表页扫描未完成作业...")
        scan_ok, raw_items = await _fetch_hike_homeworks_via_browser(
            page, course_id, logger=logger
        )

    if not scan_ok:
        logger.warn(f"扫描校内课作业列表失败 (courseId={course_id}), 已跳过本课程作业.")
        hw_summary["failed"] += 1
        hw_summary["details"].append(
            {"name": "作业扫描", "ok": False, "error": "扫描校内课作业列表失败"}
        )
        logger.event(
            "校内课作业",
            状态="失败",
            名称="作业扫描",
            原因="扫描接口失败",
        )
        logger.event(
            "校内课作业汇总",
            发现=hw_summary["found"],
            完成=hw_summary["done"],
            跳过=hw_summary["skipped"],
            失败=hw_summary["failed"],
        )
        return summary

    actionable, skipped_items = select_pending_hike_homeworks(raw_items, course_id)
    for item in skipped_items:
        hw_summary["skipped"] += 1
        reason = item.get("reason", "")
        if reason == "non_paper":
            logger.info(
                f"校内课作业「{item['title']}」为主观/附件作业（非在线答题卷），暂不支持自动作答，跳过."
            )
        elif reason == "ended":
            logger.info(f"校内课作业「{item['title']}」已截止不可提交，跳过.")
        hw_summary["details"].append(
            {
                "name": item["title"],
                "homeworkId": item["homeworkId"],
                "skipped": True,
                "reason": reason,
            }
        )

    hw_summary["found"] = len(actionable)
    if not actionable:
        logger.info("当前课程暂无待处理的校内课在线作业.")
        logger.event(
            "校内课作业汇总",
            发现=0,
            完成=0,
            跳过=hw_summary["skipped"],
            失败=0,
        )
        return summary

    total = len(actionable)
    logger.info(
        f"扫描到 {total} 份待处理校内课作业 (自动提交={auto_submit})，开始依次作答..."
    )

    for idx, item in enumerate(actionable, 1):
        if cancel_event.is_set():
            logger.warn("收到停止信号, 已中止剩余校内课作业作答.")
            break

        title = item["title"]
        item_url = item["url"]
        hw_id = item["homeworkId"]
        seq = f"{idx}/{total}"
        logger.info(f"[{seq}] 开始作答校内课作业: {title}")
        logger.event("校内课作业", 状态="开始", 名称=title, 序号=seq)

        try:
            try:
                await page.goto(item_url, wait_until="domcontentloaded", timeout=30000)
            except PlaywrightTimeoutError:
                logger.warn(f"[{seq}] 作业「{title}」页面加载较慢，继续等待题目渲染...")
            await page.wait_for_timeout(1500)

            if is_login_page(str(getattr(page, "url", "") or "")):
                raise RuntimeError("跳转作业页时登录状态已失效")

            stats = await hw_mod.auto_answer_hike_homework(
                page, config=config, parsed=parse_url(item_url)
            )
            stats = stats if isinstance(stats, dict) else {}
            answered = int(
                stats.get("answered", int(stats.get("ok", 0)) + int(stats.get("fill", 0)))
                or 0
            )
            skipped_q = int(stats.get("skipped", 0) or 0)
            failed_q = int(stats.get("fail", 0) or 0)
            submitted = bool(stats.get("submitted", False))

            if answered == 0 and skipped_q == 0 and failed_q == 0 and not submitted:
                hw_summary["failed"] += 1
                hw_summary["details"].append(
                    {
                        "name": title,
                        "homeworkId": hw_id,
                        "ok": False,
                        "error": "页面未识别到题目或未配置可用答题源",
                    }
                )
                logger.warn(
                    f"[{seq}] 校内课作业「{title}」未作答任何题目（可能未加载出题目或未配置答题源）."
                )
                logger.event(
                    "校内课作业",
                    状态="失败",
                    名称=title,
                    序号=seq,
                    原因="未识别到题目或未配置答题源",
                )
            else:
                hw_summary["done"] += 1
                hw_summary["details"].append(
                    {
                        "name": title,
                        "homeworkId": hw_id,
                        "ok": True,
                        "answered": answered,
                        "skipped_questions": skipped_q,
                        "failed_questions": failed_q,
                        "submitted": submitted,
                    }
                )
                logger.info(
                    f"[{seq}] 校内课作业「{title}」完成: "
                    f"作答 {answered} 题, 跳过 {skipped_q} 题, 失败 {failed_q} 题, 已交卷={submitted}"
                )
                logger.event(
                    "校内课作业",
                    状态="完成",
                    名称=title,
                    序号=seq,
                    作答=answered,
                    已交卷=submitted,
                )
        except TargetClosedError:
            raise
        except Exception as exc:
            hw_summary["failed"] += 1
            err_msg = logger.summarize_exception(exc) if hasattr(logger, "summarize_exception") else str(exc)
            hw_summary["details"].append(
                {"name": title, "homeworkId": hw_id, "ok": False, "error": err_msg}
            )
            logger.warn(f"[{seq}] 校内课作业「{title}」处理失败: {err_msg}")
            logger.event(
                "校内课作业",
                状态="失败",
                名称=title,
                序号=seq,
                错误=err_msg,
            )

    logger.event(
        "校内课作业汇总",
        发现=hw_summary["found"],
        完成=hw_summary["done"],
        跳过=hw_summary["skipped"],
        失败=hw_summary["failed"],
    )
    return summary
