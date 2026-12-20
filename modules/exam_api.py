# encoding=utf-8
"""智慧树 AI 课程考试接口客户端、题库访问封装与通用提示词辅助。"""
from __future__ import annotations

import json
import random
import re
import time
from pathlib import Path
from urllib.parse import unquote

from modules import zhidao_crypto, zhs_api
from modules.answer_parser import QUESTION_TYPE_NAMES
from modules.answer_store import AiQuestionStore
from modules.html_utils import extract_plain_text
from modules.logger import Logger
from modules.text_utils import brief as _text_brief
from modules.utils import get_runtime_path
from modules.zhs_api import (  # noqa: F401  兼容旧的导入路径
    CaptchaRequiredError,
    SessionExpiredError,
    SessionStatus,
    build_session,
)

logger = Logger()

EXAM_BASE = "https://studentexamtest.zhihuishu.com/gateway/t/v1"
KNOWLEDGE_RESOURCE_LIST = (
    "https://kg-ai-run.zhihuishu.com/run/gateway/t/stu/resources/list-knowledge-resource"
)
STUDY_RECORD_COMPLETED = (
    "https://kg-ai-run.zhihuishu.com/run/gateway/t/stu/studyRecord/completed"
)
_VIDEO_EXTS = (".mp4", ".m3u8", ".flv", ".webm", ".mov")
EXAM_OPEN = f"{EXAM_BASE}/exam/user/openExam"
EXAM_USED_TIME = f"{EXAM_BASE}/exam/user/updateUserUsedTime"
EXAM_SHEET = f"{EXAM_BASE}/exam/user/getExamSheetInfo"
EXAM_QUESTION = f"{EXAM_BASE}/question/getExamQuestionInfo"
EXAM_SAVE_ANSWER = f"{EXAM_BASE}/answer/saveAnswer"
EXAM_SUBMIT = f"{EXAM_BASE}/exam/user/submit"
AI_EXAM_PAPER = "https://kg-ai-run.zhihuishu.com/run/gateway/t/stu/exam/questions-paper"
FORMAL_TASK_LIST = (
    "https://kg-run-student.zhihuishu.com/student/gateway/t/task/taskList"
)
FORMAL_START_PULL = (
    "https://kg-ai-run.zhihuishu.com/run/gateway/t/task/exam/start-pull-paper"
)
FORMAL_OPEN_DETAIL = (
    "https://kg-ai-run.zhihuishu.com/run/gateway/t/task/exam/openExamDetail"
)
FORMAL_ANSWER_SHEET = f"{EXAM_BASE}/exam/user/getAnswerSheetInformation"
FORMAL_SAVE_BATCH = f"{EXAM_BASE}/answer/saveBatchAnswer"

MAX_EXAM_ATTEMPTS = 6
DEFAULT_PROMPT_CHAR_LIMIT = 28000
MATERIAL_TRUNCATED_MARK = "\n…[参考资料已截断]"

# 兼容旧名称: 智慧树接口异常统一由 modules.zhs_api.ZhsApiError 表示.
ExamApiError = zhs_api.ZhsApiError


def is_flagged(value) -> bool:
    return str(value).strip().lower() in {"1", "true"}


def normalize_free_exam(value) -> int:
    """将 AI 课程知识点的 freeExam 字段严格归一化为整数 0 或 1."""
    if value is None or value == "":
        return 0
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, (int, float)):
        return 1 if int(value) != 0 else 0
    text = str(value).strip().lower()
    if not text or text in {"0", "false", "no", "n", "none", "null"}:
        return 0
    if text in {"1", "true", "yes", "y"}:
        return 1
    try:
        return 1 if int(text) != 0 else 0
    except ValueError:
        return 0


def is_free_exam(node: dict | None) -> bool:
    """判断知识点节点是否为免考节点."""
    if not isinstance(node, dict):
        return False
    return normalize_free_exam(node.get("freeExam")) == 1


def as_number(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _brief_html(text: str | None, limit: int = 60) -> str:
    """去除 HTML 标签并折叠空白，供答题日志展示题干与选项摘要。"""
    return _text_brief(text, limit=limit, strip_html=True)


def _format_answer_choices(content: dict, answer_ids: list) -> str:
    options = content.get("optionVos") or []
    by_id = {
        str(opt.get("id")): _brief_html(opt.get("content", ""), 36)
        for opt in options
        if "id" in opt
    }
    parts = []
    for aid in answer_ids:
        key = str(aid)
        label = by_id.get(key)
        parts.append(f"{label}({key})" if label else key)
    return "; ".join(parts) or str(answer_ids)


def parse_review_exam_url(url: str | None) -> dict:
    """从浏览器里的复习/模拟考试页提取接口所需参数."""
    match = re.search(
        r"/studentReviewTestOrExam/(\d+)/\d+/\d+/(\d+)/([^/?#]+)", url or ""
    )
    if not match:
        return {}
    params = dict(re.findall(r"[?&]([^=&]+)=([^&]*)", url or ""))
    paper_id = params.get("paperId") or params.get("examPaperId") or ""
    if not paper_id:
        return {}
    return {
        "examTestId": match.group(1),
        "courseId": match.group(2),
        "nodeName": unquote(match.group(3)),
        "paperId": paper_id,
    }


def select_random_answers(choices: list[dict], count: int) -> list:
    count = min(max(count, 1), len(choices))
    picked = random.sample(choices, count)
    return [choice["id"] for choice in picked]


def _trim_reference_materials(materials: list[dict], budget: int) -> str:
    """按字符预算裁剪参考资料, 超出预算的末尾内容直接截断, 保留可读提示."""
    if budget <= 0:
        return ""
    header = "参考资料：\n"
    kept: list[str] = []
    remaining = budget - len(header)
    for item in materials:
        name = str(item.get("name", ""))
        content = str(item.get("content", ""))
        prefix = f"```{name}\n"
        suffix = "\n```"
        block = prefix + content + suffix
        if len(block) <= remaining:
            kept.append(block)
            remaining -= len(block) + 1
            continue
        inner_budget = remaining - len(prefix) - len(suffix) - len(MATERIAL_TRUNCATED_MARK)
        if inner_budget > 0:
            kept.append(prefix + content[:inner_budget] + MATERIAL_TRUNCATED_MARK + suffix)
        break
    if not kept:
        return ""
    return header + "\n".join(kept) + "\n"


def _prompt_context_prefix(extra: dict | None) -> str:
    extra = extra or {}
    background = (
        f"假设你是一名学生，正在学习《{extra.get('courseName', '未知课程')}》，"
        "需要严格按照考试要求完成一道题目，否则无法及格。\n"
    )
    theme = f"当前主题：{extra.get('theme', '')}。\n" if extra.get("theme") else ""
    knowledge = (
        f"考察知识点：{extra.get('knowledgePoint', '')}。\n"
        if extra.get("knowledgePoint")
        else ""
    )
    bank = str(extra.get("题库参考") or "").strip()
    if bank:
        bank_ai = extra.get("题库AI生成")
        if bank_ai is True:
            source_hint = "（来源：题库AI生成，仅供辅助参考，请结合题干重点核实）"
        elif bank_ai is False:
            source_hint = "（来源：题库数据库，请结合题干与选项核对后作答）"
        else:
            source_hint = ", 仅供参考, 请自行判断正确性"
        bank_section = (
            f"【第三方题库参考】以下内容来自外部题库{source_hint}：\n{bank}\n"
        )
    else:
        bank_section = ""
    return background + theme + knowledge + bank_section


def _prepend_reference_materials(
    body: str,
    reference_materials: list[dict] | None = None,
    max_chars: int | None = None,
) -> str:
    materials = ""
    if reference_materials:
        try:
            limit = int(max_chars) if max_chars else DEFAULT_PROMPT_CHAR_LIMIT
        except (TypeError, ValueError):
            limit = DEFAULT_PROMPT_CHAR_LIMIT
        materials = _trim_reference_materials(reference_materials, limit - len(body))
    return materials + body


def build_answer_prompt(
    question_type: int,
    question: str,
    choices: list[dict],
    reference_materials: list[dict] | None = None,
    extra: dict | None = None,
    max_chars: int | None = None,
) -> str:
    type_name = QUESTION_TYPE_NAMES.get(question_type, "客观题")
    requirement = f"""本题为{type_name}，请从选项中选择{'最合适的答案' if question_type == 1 else '所有正确的答案'}，
回答放到 markdown 代码块中，例如：
```answer
[{{"id": 652308395, "content": "<p>仅涉及心、肺、肝、肾及脑相关疾病</p>"}}]
```
答案必须是 JSON 列表，单选也要是列表，否则视为无效答案。代码块外可以简短解释依据。
"""
    body = (
        _prompt_context_prefix(extra)
        + requirement
        + f"现在，请听题：\n\n{question}\n\n"
        + f"选项如下：```choices\n{json.dumps(choices, ensure_ascii=False, indent=4)}\n```\n"
    )
    return _prepend_reference_materials(body, reference_materials, max_chars)


def build_fill_prompt(
    question: str,
    reference_materials: list[dict] | None = None,
    extra: dict | None = None,
    max_chars: int | None = None,
) -> str:
    """组装填空题提示词（与客观题共用课程/主题/知识点/题库参考/PPT 资料上下文）."""
    question_text = extract_plain_text(question or "") or str(question or "")
    requirement = (
        "本题为填空题，可能有多个空。只输出 markdown 代码块，按空的顺序给出答案：\n"
        '```answer\n["答案一", "答案二"]\n```\n'
        "代码块外不要写任何解释。\n"
    )
    body = _prompt_context_prefix(extra) + requirement + f"题目：{question_text}\n"
    return _prepend_reference_materials(body, reference_materials, max_chars)


class AnswerBank:
    """按课程保存题库：完全以 SQLite (AiQuestionStore) 为单一数据源。

    旧版目录中的 *.json 仅在首次初始化时一次性迁移至 SQLite，不再逐题重写 JSON。
    """

    def __init__(self, course_id, base_dir: str | Path | None = None, store=None):
        self.course_id = str(course_id)
        explicit_dir = base_dir is not None
        self.base_dir = Path(
            base_dir
            if base_dir is not None
            else get_runtime_path("data", "exam_answers", self.course_id)
        )
        self.exam_test_id = None
        self.items: dict[str, dict] = {}
        self._owns_store = store is None
        if store is not None:
            self.store = store
        elif explicit_dir:
            # 显式目录通常来自测试: 数据库与旧 JSON 一次性迁移均隔离在该目录内
            self.store = AiQuestionStore(
                self.base_dir / "questions_bank.db", data_root=self.base_dir
            )
            self.store.migrate_course_json_dir(self.course_id, self.base_dir)
        else:
            self.store = AiQuestionStore()

    def close(self) -> None:
        if self._owns_store and self.store is not None:
            close_fn = getattr(self.store, "close", None)
            if callable(close_fn):
                close_fn()

    def __enter__(self) -> AnswerBank:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    @staticmethod
    def _key(question_id, version: int) -> str:
        return str(question_id) if version == 1 else f"{question_id}_{version}"

    @staticmethod
    def _row_to_record(row: dict) -> dict:
        return {
            "version": int(row.get("version") or 1),
            "question": row.get("question_raw") or row.get("question_plain") or "",
            "answer": row.get("answer") or "",
            "answer_content": row.get("answer_content") or "",
            "questionDict": row.get("question_dict") or {},
        }

    def load(self, exam_test_id) -> None:
        self.exam_test_id = exam_test_id
        target_exam = str(exam_test_id or "")
        rows = self.store.load_course_questions(self.course_id)
        merged: dict[str, dict] = {}
        # 先加载同课程历史记录，再用当前 exam_id 的记录覆盖同 key
        for row in rows:
            if str(row.get("exam_id") or "") == target_exam:
                continue
            key = self._key(row.get("question_id", ""), int(row.get("version") or 1))
            merged[key] = self._row_to_record(row)
        for row in rows:
            if str(row.get("exam_id") or "") != target_exam:
                continue
            key = self._key(row.get("question_id", ""), int(row.get("version") or 1))
            merged[key] = self._row_to_record(row)
        self.items = merged

    def get(self, question_id, version: int = 1) -> dict | None:
        key = self._key(question_id, version)
        cached = self.items.get(key)
        if cached is not None:
            return cached
        row = self.store.get_ai_question(
            self.course_id, self.exam_test_id or "", str(question_id), version
        )
        if row is None and self.exam_test_id:
            row = self.store.get_ai_question(
                self.course_id, "", str(question_id), version
            )
        if row is None:
            return None
        record = self._row_to_record(row)
        self.items[key] = record
        return record

    def set(self, question_id, version: int, answer: dict) -> None:
        record = {
            "version": version,
            "question": answer.get("question", ""),
            "answer": answer.get("answer", ""),
            "answer_content": answer.get("answer_content", ""),
            "questionDict": answer.get("questionDict", {}),
        }
        self.items[self._key(question_id, version)] = record
        self.store.upsert_ai_question(
            self.course_id,
            self.exam_test_id or "",
            str(question_id),
            version,
            question_plain=record["question"],
            question_raw=record["question"],
            answer=record["answer"],
            answer_content=record["answer_content"],
            question_dict=record["questionDict"],
        )

    def set_batch(self, entries: list[tuple[object, int, dict]]) -> None:
        """批量写入多道题答案：合并为单次 SQLite 事务，减少逐题提交开销."""
        if not entries:
            return
        batch_fn = getattr(self.store, "upsert_ai_questions_batch", None)
        if not callable(batch_fn):
            for question_id, version, answer in entries:
                self.set(question_id, version, answer)
            return
        batch = []
        exam_id = str(self.exam_test_id or "")
        for question_id, version, answer in entries:
            record = {
                "version": version,
                "question": answer.get("question", ""),
                "answer": answer.get("answer", ""),
                "answer_content": answer.get("answer_content", ""),
                "questionDict": answer.get("questionDict", {}),
            }
            self.items[self._key(question_id, version)] = record
            batch.append(
                {
                    "course_id": self.course_id,
                    "exam_id": exam_id,
                    "question_id": str(question_id),
                    "version": int(version or 1),
                    "question_plain": record["question"],
                    "question_raw": record["question"],
                    "answer": record["answer"],
                    "answer_content": record["answer_content"],
                    "question_dict": record["questionDict"],
                }
            )
        batch_fn(batch)

    def save(self, exam_test_id=None) -> None:
        """SQLite 在 set() 时已落盘；若延迟绑定 exam_test_id，则按新 exam_id 批量同步一次。"""
        if exam_test_id is not None and str(exam_test_id) != str(self.exam_test_id or ""):
            self.exam_test_id = exam_test_id
            batch = []
            for raw_key, record in self.items.items():
                version = int(record.get("version") or 1)
                suffix = f"_{version}"
                if version != 1 and raw_key.endswith(suffix):
                    qid = raw_key[: -len(suffix)]
                else:
                    qid = raw_key
                batch.append(
                    {
                        "course_id": self.course_id,
                        "exam_id": str(exam_test_id),
                        "question_id": qid,
                        "version": version,
                        "question_plain": record.get("question", ""),
                        "question_raw": record.get("question", ""),
                        "answer": record.get("answer", ""),
                        "answer_content": record.get("answer_content", ""),
                        "question_dict": record.get("questionDict", {}),
                    }
                )
            if batch:
                self.store.upsert_ai_questions_batch(batch)

    def search_in_course(self, question: str, exclude_exam_id=None) -> dict | None:
        """跨 exam_id 检索同课程答案 (精确 -> 宽松 -> 模糊)."""
        return self.store.search_in_course(
            self.course_id, question, exclude_exam_id=exclude_exam_id
        )


class ExamApi:
    """带 Cookie/代理/重试的智慧树考试接口客户端（组合 ZhsApiClient，消除 LSP 签名冲突）。"""

    def __init__(self, cookies, proxy: str = "", user_agent: str = "", *, client=None):
        self.client = (
            client
            if client is not None
            else zhs_api.ZhsApiClient(cookies, proxy, user_agent)
        )

    @property
    def session(self):
        return self.client.session

    @session.setter
    def session(self, value) -> None:
        self.client.session = value

    @property
    def lock(self):
        return self.client.lock

    @property
    def proxy(self) -> str:
        return self.client.proxy

    @property
    def timeout(self):
        return self.client.timeout

    @property
    def user_agent(self) -> str:
        return self.client.user_agent

    def execute(self, *args, **kwargs) -> dict:
        return self.client.execute(*args, **kwargs)

    def clone_session(self):
        return self.client.clone_session()

    def sync_cookies(self, cookies) -> None:
        self.client.sync_cookies(cookies)

    def reset_exam_sso(self) -> None:
        self.client.reset_exam_sso()

    def ensure_service_sso(self, service: str) -> bool:
        return self.client.ensure_service_sso(service)

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> ExamApi:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def query(
        self,
        url: str,
        data: dict,
        key: bytes = zhidao_crypto.EXAM_KEY,
        ok_code: int = 0,
        method: str = "POST",
        content_type: str = "form",
        set_timestamp: bool = True,
        extra_fields: dict | None = None,
        allow_retry: bool = True,
        session=None,
    ) -> dict:
        """兼容旧方法签名: 按调用参数临时构造策略后走统一 execute 流程."""
        strategy = zhs_api.QueryStrategy(
            key=key,
            set_timestamp=set_timestamp,
            content_type=content_type,
            ok_field="code",
            ok_value=ok_code,
            allow_retry=allow_retry,
        )
        return self.client.execute(
            strategy,
            url,
            data,
            method=method,
            extra_fields=extra_fields,
            allow_retry=allow_retry,
            session=session,
        )

    def query_strategy(
        self, strategy_name: str, url: str, data: dict, method: str = "POST", **kwargs
    ) -> dict:
        """按命名策略提交 (供知到作业/考试/题库等新接口使用)."""
        return self.client.query(strategy_name, url, data, method, **kwargs)

    def query_paper(self, course_id, class_id, knowledge_id) -> dict | None:
        data = {
            "scMapId": course_id,
            "courseId": class_id,
            "classId": class_id,
            "knowledgeId": knowledge_id,
        }
        try:
            ret = self.query(
                AI_EXAM_PAPER,
                data,
                key=zhidao_crypto.AI_KEY,
                ok_code=200,
                content_type="json",
            )
        except Exception as exc:
            logger.log_exception("查询考试试卷失败.", exc)
            return None
        return ret.get("data") or None

    def list_knowledge_resources(
        self, course_id, class_id, knowledge_id
    ) -> list[dict]:
        """读取知识点关联资源 (PPT 课件等); 失败时返回空列表."""
        data = {
            "courseId": course_id,
            "classId": class_id,
            "knowledgeId": knowledge_id,
        }
        try:
            ret = self.query_strategy("ai_task", KNOWLEDGE_RESOURCE_LIST, data)
        except Exception as exc:
            logger.log_exception("查询知识点课件资源失败.", exc)
            return []
        payload = ret.get("data") if isinstance(ret, dict) else None
        resources = (
            payload.get("resourceList") if isinstance(payload, dict) else None
        )
        return resources if isinstance(resources, list) else []

    def complete_study_resource(
        self, course_id, class_id, knowledge_id, resources_uid
    ) -> bool:
        """上报 AI 智慧课非视频资源(文档/PPT/文本)完成状态；失败返回 False。"""
        data = {
            "courseId": _maybe_int(course_id),
            "classId": _maybe_int(class_id),
            "knowledgeId": _maybe_int(knowledge_id),
            "resourcesUid": _maybe_int(resources_uid),
            "watchUId": 1,
        }
        try:
            self.query_strategy("ai_task", STUDY_RECORD_COMPLETED, data)
            return True
        except Exception as exc:
            logger.debug(
                f"上报 AI 非视频资源完成失败(knowledgeId={knowledge_id}, uid={resources_uid}): {exc}"
            )
            return False


def _maybe_int(value):
    from modules.text_utils import maybe_int

    return maybe_int(value, preserve_unparsed=True)


def _safe_int(value, default: int | None = None) -> int | None:
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def is_video_knowledge_resource(resource: dict | None) -> bool:
    """判断 AI 知识点资源是否为视频类（视频严格走浏览器播放，不走快速完成接口）。"""
    if not isinstance(resource, dict):
        return False
    detail = (
        resource.get("resourcesDetail")
        if isinstance(resource.get("resourcesDetail"), dict)
        else resource
    )
    r_type = _safe_int(detail.get("resourcesType"))
    r_dist = _safe_int(detail.get("resourcesDistributeType"))
    if (r_type == 1 and r_dist == 3) or (r_type == 2 and r_dist == 2):
        return True
    for candidate in (detail.get("resourcesUrl"), detail.get("resourcesName")):
        text = str(candidate or "").strip().lower().split("?", 1)[0]
        if text and any(text.endswith(ext) for ext in _VIDEO_EXTS):
            return True
    return False


def collect_incomplete_non_video_resources(
    resources: list[dict] | None, *, include_optional: bool = False
) -> list[dict]:
    """筛选未完成的必学非视频资源(PPT/文档/文本)，排除选学与视频资源。"""
    targets: list[dict] = []
    seen_uids: set[str] = set()
    for item in resources or []:
        if not isinstance(item, dict):
            continue
        detail = (
            item.get("resourcesDetail")
            if isinstance(item.get("resourcesDetail"), dict)
            else item
        )
        sync_type = detail.get("resourcesSyncType")
        if not include_optional and sync_type is not None and _safe_int(sync_type) != 1:
            continue
        if _safe_int(item.get("studyStatus")) == 1:
            continue
        if is_video_knowledge_resource(item):
            continue
        uid = detail.get("resourcesUid")
        if uid in (None, "", 0, "0"):
            uid = item.get("resourcesUid")
        uid_key = str(uid or "").strip()
        if not uid_key or uid_key == "0" or uid_key in seen_uids:
            continue
        seen_uids.add(uid_key)
        name = str(
            detail.get("resourcesName") or item.get("resourcesName") or uid_key
        ).strip()
        targets.append(
            {
                "resourcesUid": _maybe_int(uid),
                "name": name,
                "resourcesType": detail.get("resourcesType"),
                "resourcesDistributeType": detail.get("resourcesDistributeType"),
            }
        )
    return targets


def complete_non_video_resources_via_api(
    api: ExamApi,
    course_id,
    class_id,
    knowledge_id,
    *,
    include_optional: bool = False,
    delay: float = 0.2,
    sleep=time.sleep,
    logger=None,
) -> dict:
    """通过 studyRecord/completed 快速完成单个知识点的必学非视频资源。"""
    resources = api.list_knowledge_resources(course_id, class_id, knowledge_id)
    if not resources:
        return {
            "ok": False,
            "done": 0,
            "failed": 0,
            "skipped": 0,
            "unhandled": 0,
            "has_incomplete_video": False,
            "total": 0,
        }

    total_required = 0
    skipped = 0
    unhandled = 0
    has_incomplete_video = False
    for item in resources:
        if not isinstance(item, dict):
            continue
        detail = (
            item.get("resourcesDetail")
            if isinstance(item.get("resourcesDetail"), dict)
            else item
        )
        sync_type = detail.get("resourcesSyncType")
        if not include_optional and sync_type is not None and _safe_int(sync_type) != 1:
            continue
        total_required += 1
        if _safe_int(item.get("studyStatus")) == 1:
            skipped += 1
            continue
        if is_video_knowledge_resource(item):
            has_incomplete_video = True
            continue
        uid = detail.get("resourcesUid")
        if uid in (None, "", 0, "0"):
            uid = item.get("resourcesUid")
        uid_key = str(uid or "").strip()
        if not uid_key or uid_key == "0":
            unhandled += 1

    targets = collect_incomplete_non_video_resources(
        resources, include_optional=include_optional
    )
    done = 0
    failed = 0
    for target in targets:
        if api.complete_study_resource(
            course_id, class_id, knowledge_id, target["resourcesUid"]
        ):
            done += 1
            if logger is not None:
                logger.info(f"API 快速完成非视频资源: {target['name']}")
                logger.event(
                    "ai-smart 资源完成",
                    标题=target["name"],
                    类型="document",
                    方式="API",
                )
        else:
            failed += 1
        if delay > 0 and callable(sleep):
            sleep(delay)

    return {
        "ok": True,
        "done": done,
        "failed": failed,
        "skipped": skipped,
        "unhandled": unhandled,
        "has_incomplete_video": has_incomplete_video,
        "total": total_required,
    }
