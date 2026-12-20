# encoding=utf-8
"""知到作业/考试的题干解析、得分/重做判定、答卷索引与 Prompt 构建纯函数."""
from __future__ import annotations

import re

from modules.html_utils import extract_plain_text, has_meaningful_image
from modules.zhidao_homework_api import (
    QUESTION_TYPE_NAMES,
    check_time_window,
    iter_answer_info_items,
)

_LETTERS = "ABCDEFGH"

ROLLBACK_RETRIES = 3
AUTO_MAX_ROUNDS = 10
_CAPTCHA_HINTS = ("滑块", "验证码", "captcha", "slider")
_RESET_HINTS = ("已提交", "不能继续答题", "已交卷", "试卷已提交")


def _plain(html_text) -> str:
    text = extract_plain_text(html_text)
    return text or re.sub(r"<[^>]+>", " ", str(html_text or "")).strip()


def question_has_image(question: dict) -> bool:
    if has_meaningful_image(question.get("content")):
        return True
    return any(
        has_meaningful_image(option.get("content"))
        for option in question.get("options") or []
    )


def _wrong_combos(row: dict | None) -> list[list[str]]:
    if not row:
        return []
    history = row.get("wrong_options") or []
    combos = []
    for combo in history:
        if isinstance(combo, list):
            cleaned = [str(item) for item in combo if str(item).strip()]
            if cleaned:
                combos.append(cleaned)
    return combos


def _split_user_answer(text, question_type: int) -> list[str]:
    raw = str(text or "")
    separator = "/" if question_type == 3 else ","
    parts = [item.strip() for item in raw.split(separator)]
    return [item for item in parts if item]


def _source_dict(payload) -> list[dict]:
    if not isinstance(payload, dict):
        return []
    rt = payload.get("rt")
    sources = []
    if isinstance(rt, dict):
        if isinstance(rt.get("examBase"), dict):
            sources.append(rt["examBase"])
        sources.append(rt)
    sources.append(payload)
    return sources


def payload_needs_reset(payload) -> bool:
    """doHomework 返回已提交/不可继续作答时, 需要先 saveCourseTran 重置."""
    message = " ".join(
        str(source.get(key) or "")
        for source in _source_dict(payload)
        for key in ("message", "msg")
    )
    if any(hint in message for hint in _RESET_HINTS):
        return True
    for source in _source_dict(payload):
        try:
            if int(source.get("state")) == 4:
                return True
        except (TypeError, ValueError):
            continue
    return False


def payload_total_score(payload, default: float = 100.0) -> float:
    for source in _source_dict(payload):
        raw = source.get("totalScore")
        if raw is None:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    return default


def payload_is_marking(payload) -> int | None:
    for source in _source_dict(payload):
        for key in ("isMarking", "markingCount"):
            raw = source.get(key)
            if raw is None:
                continue
            try:
                return int(raw)
            except (TypeError, ValueError):
                continue
    return None


def payload_max_redo(payload) -> int | None:
    for source in _source_dict(payload):
        for key in ("maxRedo", "maxRedoNum", "redoLimit", "backNum"):
            raw = source.get(key)
            if raw is None:
                continue
            try:
                value = int(raw)
            except (TypeError, ValueError):
                continue
            if value > 0:
                return value
    return None


def should_redo_submitted(
    item: dict, *, target_score: float, now=None
) -> bool:
    """判断一份已提交作业 (flag=2) 是否未达标且仍允许重做."""
    if not isinstance(item, dict) or target_score <= 0:
        return False
    raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
    start_time = item.get("startTime") or raw.get("startTime")
    end_date = item.get("endDate") or raw.get("endDate")
    in_window, _ = check_time_window(start_time, end_date, now=now)
    if not in_window:
        return False

    score_raw = item.get("score") if item.get("score") is not None else raw.get("score")
    if score_raw is None:
        return False
    try:
        score = float(score_raw)
    except (TypeError, ValueError):
        return False

    total_raw = (
        item.get("totalScore")
        if item.get("totalScore") is not None
        else raw.get("totalScore")
    )
    total = 0.0
    if total_raw is not None:
        try:
            total = float(total_raw)
        except (TypeError, ValueError):
            total = 0.0
    score_percent = (score / total * 100.0) if total > 0 else score
    if score_percent >= target_score:
        return False

    limit_raw = item.get("backNum")
    if limit_raw is None:
        for key in ("backNum", "maxRedo", "maxRedoNum", "redoLimit"):
            if raw.get(key) is not None:
                limit_raw = raw.get(key)
                break
    marking_raw = item.get("isMarking")
    if marking_raw is None:
        marking_raw = raw.get("isMarking")
    if limit_raw is not None:
        try:
            limit = int(limit_raw)
        except (TypeError, ValueError):
            limit = None
        if limit is not None:
            if limit <= 0:
                return False
            try:
                marking = int(marking_raw or 0)
            except (TypeError, ValueError):
                marking = 0
            if marking >= limit:
                return False
    return True


def answer_info_by_question_id(payload) -> dict[str, dict]:
    """把 getStuAnswerInfo 的条目按数字 questionId 建索引.

    同时兼容真实接口 ``rt={questionId: entry_dict}`` 映射与列表结构。
    """
    if not isinstance(payload, dict):
        return {}
    result: dict[str, dict] = {}
    for fallback_key, entry in iter_answer_info_items(payload):
        key = str(
            entry.get("questionId")
            or fallback_key
            or entry.get("id")
            or entry.get("eid")
            or ""
        )
        if key:
            result[key] = entry
    return result


def _entry_correctness(entry: dict | None, *keys) -> bool | None:
    """三态解析判分结果：明确答对返回 True，明确答错返回 False，缺失或空串返回 None。"""
    if not isinstance(entry, dict):
        return None
    sources = [entry]
    user = entry.get("userAnswerVo")
    if isinstance(user, dict):
        sources.append(user)
    for src in sources:
        for key in keys:
            value = src.get(key)
            if value is None:
                continue
            if isinstance(value, bool):
                return value
            text = str(value).strip().lower()
            if not text:
                continue
            if text in {"1", "true", "yes", "y"}:
                return True
            if text in {"0", "false", "no", "n"}:
                return False
    return None


def _entry_flag(entry: dict | None, *keys) -> bool:
    return _entry_correctness(entry, *keys) is True


def _entry_answer(entry: dict | None) -> str:
    if not isinstance(entry, dict):
        return ""
    user = entry.get("userAnswerVo")
    if isinstance(user, dict):
        value = user.get("answer")
    else:
        value = entry.get("userAnswer") or entry.get("stuAnswer") or entry.get("answer")
    if isinstance(value, list):
        return ",".join(str(item) for item in value)
    return str(value or "")


def merge_question_rows(remembered: dict | None, existing: dict | None) -> dict | None:
    """合并当前题目入库行与已有/跨卷提示行，不丢弃错题组合与已有解析."""
    if remembered is None:
        return existing
    if existing is None:
        return remembered
    same_record = (
        remembered.get("id") is not None
        and remembered.get("id") == existing.get("id")
    )
    merged = dict(remembered)
    if not merged.get("correct_options") and existing.get("correct_options"):
        merged["correct_options"] = list(existing["correct_options"])
    if not merged.get("ai_analysis") and existing.get("ai_analysis"):
        merged["ai_analysis"] = existing["ai_analysis"]
    if not same_record:
        if not merged.get("question_id") and existing.get("question_id"):
            merged["question_id"] = existing["question_id"]
        existing_wrong = _wrong_combos(existing)
        if existing_wrong:
            combined = _wrong_combos(merged)
            for combo in existing_wrong:
                if combo not in combined:
                    combined.append(combo)
            merged["wrong_options"] = combined
    return merged


def build_homework_prompt(
    question: dict,
    *,
    wrong_combos: list[list[str]] | None = None,
    analysis: str = "",
    excluded: list[str] | None = None,
    bank_reference: str = "",
    bank_is_ai: bool | None = None,
) -> str:
    qtype = question.get("type", 1)
    type_name = QUESTION_TYPE_NAMES.get(qtype, "single")
    option_map = {str(option["id"]): option for option in question.get("options") or []}
    lines = [
        "你是网课作业答题助手，请给出正确答案。",
        f"题型：{type_name}",
        f"题目：{_plain(question.get('content'))}",
    ]
    if question.get("options"):
        lines.append("选项：")
        for idx, option in enumerate(question["options"]):
            letter = _LETTERS[idx] if idx < len(_LETTERS) else str(idx + 1)
            opt_text = _plain(option.get("content"))
            if re.match(rf"^{re.escape(letter)}[\.、．:：\)\]]\s*", opt_text, re.IGNORECASE):
                lines.append(f"{opt_text} (id={option['id']})")
            else:
                lines.append(f"{letter}. {opt_text} (id={option['id']})")
    if excluded:
        texts = [
            f"{ident}:{_plain(option_map[ident].get('content'))}"
            for ident in excluded
            if ident in option_map
        ]
        if texts:
            lines.append("【排除选项】以下选项已被判定错误，不要选择：" + "；".join(texts))
    if wrong_combos:
        rendered = [
            "、".join(_plain(option_map.get(item, {}).get("content")) or item for item in combo)
            for combo in wrong_combos
        ]
        lines.append("【错误选择方式】历史提交中这些组合已被判错：" + " | ".join(rendered))
    if analysis:
        lines.append("【历史AI解析】" + _plain(analysis))
    if bank_reference:
        if bank_is_ai is True:
            source_hint = "（来源：题库AI生成，仅供辅助参考，请结合题干重点核实）"
        elif bank_is_ai is False:
            source_hint = "（来源：题库数据库，请结合题干与选项核对后作答）"
        else:
            source_hint = ", 仅供参考, 请自行判断正确性"
        cleaned_ref = (
            "\n".join(
                part
                for line in str(bank_reference).splitlines()
                for part in [_plain(line)]
                if part
            )
            or _plain(bank_reference)
        )
        lines.append(
            f"【第三方题库参考】以下内容来自外部题库{source_hint}：{cleaned_ref}"
        )
    if qtype == 3:
        lines.append(
            '只输出 markdown 代码块：```answer\n["答案一", "答案二"]\n```，不要解释。'
        )
    elif qtype == 2:
        lines.append(
            "只输出 markdown 代码块（多选题请列出全部正确选项）："
            '```answer\n[{"id": 选项id1}, {"id": 选项id2}]\n```，不要解释。'
        )
    else:
        lines.append(
            '只输出 markdown 代码块：```answer\n[{"id": 选项id}]\n```，不要解释。'
        )
    return "\n".join(lines)
