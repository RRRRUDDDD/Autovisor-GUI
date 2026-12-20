# encoding=utf-8
"""跨答题引擎共享的题型枚举与模型回复解析器（```answer``` 块 / JSON / 字母 / 填空）。"""
from __future__ import annotations

import ast
import json
import re
from enum import IntEnum

from modules.html_utils import extract_plain_text
from modules.text_utils import normalize_text, strip_think_tags

_ANSWER_BLOCK_RE = re.compile(r"```answer\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_LIST_RE = re.compile(r"\[.*\]", re.DOTALL)
_LETTER_TOKEN_RE = re.compile(r"^[A-H](?:[A-H])*$", re.IGNORECASE)
_LETTER_ANSWER_RE = re.compile(
    r"(?:答案|正确选项|选择|应选|选)\s*(?:是|为)?\s*[:：]?\s*([A-Ha-h]{1,8})"
)
_SEPARATED_LETTERS_RE = re.compile(
    r"^[A-Ha-h](?:[\s,，、;/|+]+[A-Ha-h])*$"
)
_OPTION_PREFIX_RE = re.compile(
    r"^(?:[\(（\[]?[A-Ha-h][\)）\]]?\s*[\.、．:：\)）\]]\s*)(.+)$"
)
_TRAILING_ID_RE = re.compile(
    r"\s*[\(（]\s*id\s*[:=：]\s*([^\)）\s]+)\s*[\)）]\s*$", re.IGNORECASE
)
_ID_PREFIX_RE = re.compile(r"^id\s*[:=：]\s*(.+)$", re.IGNORECASE)
_DICT_RE = re.compile(r"\{[^{}]*\}", re.DOTALL)
_SHORT_LIST_RE = re.compile(r"\[[^\[\]]*\]", re.DOTALL)
_JUDGE_ANSWER_RE = re.compile(
    r"(?:答案|结论|判断|结果|说法)\s*(?:是|为)?\s*[:：]?\s*"
    r"(正确|错误|对|错|是|否|true|false|yes|no|√|✓|×|✗|✕)",
    re.IGNORECASE,
)
_FILL_RE = re.compile(r"FILL\s*[:：]\s*(.+)", re.IGNORECASE | re.DOTALL)
_LETTERS = "ABCDEFGH"

_TRUE_TOKENS = frozenset(
    {"对", "正确", "是", "√", "✓", "true", "t", "yes", "right", "对的", "正确的"}
)
_FALSE_TOKENS = frozenset(
    {"错", "错误", "否", "×", "✗", "✕", "false", "f", "no", "wrong", "错的", "错误的"}
)


class QuestionType(IntEnum):
    SINGLE = 1
    MULTIPLE = 2
    FILL = 3
    JUDGE = 14


QUESTION_TYPE_NAMES: dict[int, str] = {
    int(QuestionType.SINGLE): "单选题",
    int(QuestionType.MULTIPLE): "多选题",
    int(QuestionType.FILL): "填空题",
    int(QuestionType.JUDGE): "判断题",
}


def answer_separator(question_type) -> str:
    """填空题多空用 '/' 拼接，其余题型沿用 '#@#'。"""
    try:
        return "/" if int(question_type) == QuestionType.FILL else "#@#"
    except (TypeError, ValueError):
        return "#@#"


def extract_answer_block(text: str | None) -> str:
    """去除思考标签后提取 ```answer ... ``` 代码块内容；无代码块时返回清理后原文。"""
    cleaned = strip_think_tags(text)
    if not cleaned:
        return ""
    match = _ANSWER_BLOCK_RE.search(cleaned)
    return match.group(1).strip() if match else cleaned


def parse_json_list(text: str | None, *, allow_literal_eval: bool = False) -> list | None:
    """从 ```answer``` 块或裸文本中解析 JSON 列表（可选回退 ast.literal_eval）。"""
    raw = strip_think_tags(text)
    if not raw:
        return None
    block = _ANSWER_BLOCK_RE.search(raw)
    candidates = [block.group(1).strip()] if block else []
    candidates.append(raw)
    for candidate in candidates:
        for snippet in (candidate,):
            data = _try_parse_list(snippet, allow_literal_eval=allow_literal_eval)
            if isinstance(data, list):
                return data
            match = _LIST_RE.search(snippet)
            if match:
                data = _try_parse_list(
                    match.group(0), allow_literal_eval=allow_literal_eval
                )
                if isinstance(data, list):
                    return data
            for short_match in reversed(list(_SHORT_LIST_RE.finditer(snippet))):
                data = _try_parse_list(
                    short_match.group(0), allow_literal_eval=allow_literal_eval
                )
                if isinstance(data, list):
                    return data
            dict_data = _try_parse_list(snippet, allow_literal_eval=allow_literal_eval)
            if isinstance(dict_data, dict):
                return [dict_data]
            for dict_match in reversed(list(_DICT_RE.finditer(snippet))):
                dict_data = _try_parse_list(
                    dict_match.group(0), allow_literal_eval=allow_literal_eval
                )
                if isinstance(dict_data, dict):
                    return [dict_data]
    return None


def _try_parse_list(snippet: str, *, allow_literal_eval: bool = False):
    try:
        return json.loads(snippet)
    except (ValueError, TypeError):
        if allow_literal_eval:
            try:
                return ast.literal_eval(snippet)
            except (ValueError, SyntaxError):
                return None
        return None


def parse_answer_ids(text: str | None) -> list:
    """从 ```answer``` 代码块或裸 JSON/列表文本中解析出选项 ID / 填空值列表。"""
    data = parse_json_list(text, allow_literal_eval=True)
    if not isinstance(data, list):
        return []
    ids = []
    for item in data:
        if isinstance(item, dict) and item.get("id") is not None:
            ids.append(item["id"])
        elif (
            isinstance(item, (int, str))
            and not isinstance(item, bool)
            and str(item).strip()
        ):
            ids.append(item)
    return ids


def _plain_html(html_text) -> str:
    text = extract_plain_text(html_text)
    return text or re.sub(r"<[^>]+>", " ", str(html_text or "")).strip()


def _strip_option_prefix(text: str) -> str:
    cleaned = str(text or "").strip()
    match = _OPTION_PREFIX_RE.match(cleaned)
    if match:
        tail = match.group(1).strip()
        if tail:
            return tail
    return cleaned


def _judge_polarity(text: str | None) -> bool | None:
    cleaned = _strip_option_prefix(_plain_html(text))
    token = re.sub(r"\s+", "", cleaned).lower().strip("。；;.!！?？:：()（）[]【】'\"`")
    if not token:
        return None
    if token in _TRUE_TOKENS:
        return True
    if token in _FALSE_TOKENS:
        return False
    return None


def _judge_polarity_map(options: list[dict]) -> dict[bool, str]:
    """当选项明确构成唯一的一正一负判断题选项时，返回 {True: id, False: id}。"""
    buckets: dict[bool, list[str]] = {True: [], False: []}
    for option in options:
        pol = _judge_polarity(option.get("content"))
        if pol is not None:
            buckets[pol].append(str(option["id"]))
    if len(buckets[True]) == 1 and len(buckets[False]) == 1:
        return {True: buckets[True][0], False: buckets[False][0]}
    return {}


def parse_judge_answer(text: str | None, option_texts: list[str]) -> list[int]:
    """从裸文本或 ```answer``` 块中按判断题极性（对/错/正确/错误/True/False）匹配选项下标。"""
    if len(option_texts) < 2:
        return []
    synthetic = [
        {"id": str(idx), "content": opt} for idx, opt in enumerate(option_texts)
    ]
    pol_map = _judge_polarity_map(synthetic)
    if not pol_map:
        return []

    block = extract_answer_block(text)
    if not block:
        return []
    cleaned = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", block).strip()
    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    for cand in [cleaned, *reversed(lines)]:
        pol = _judge_polarity(cand)
        if pol is not None:
            return [int(pol_map[pol])]
        match = _JUDGE_ANSWER_RE.search(cand)
        if match:
            pol = _judge_polarity(match.group(1))
            if pol is not None:
                return [int(pol_map[pol])]
    return []


def _extract_dict_choice_value(item: dict):
    for key in ("id", "content", "answer"):
        if key not in item:
            continue
        candidate = item.get(key)
        if candidate is None:
            continue
        if isinstance(candidate, str) and not candidate.strip():
            continue
        return candidate
    return None


def parse_homework_answer(text: str, question: dict) -> tuple[list, list]:
    """解析作业/考试模型回复，返回 (选项 ID 列表, 填空文本列表)。"""
    data = parse_json_list(text, allow_literal_eval=True)
    if data is None:
        return [], []
    options = question.get("options") or []
    by_id = {str(option["id"]): str(option["id"]) for option in options}
    by_text: dict[str, str] = {}
    by_stripped_text: dict[str, str] = {}
    stripped_counts: dict[str, int] = {}
    for option in options:
        opt_id = str(option["id"])
        plain = _plain_html(option.get("content"))
        if plain:
            by_text[plain] = opt_id
            stripped = _strip_option_prefix(plain)
            if stripped:
                stripped_counts[stripped] = stripped_counts.get(stripped, 0) + 1
                by_stripped_text[stripped] = opt_id
    by_stripped_text = {
        k: v for k, v in by_stripped_text.items() if stripped_counts.get(k) == 1
    }

    qtype = question.get("type")
    if qtype == QuestionType.FILL:
        values = []
        for item in data:
            if isinstance(item, dict):
                item = item.get("content") or item.get("text") or item.get("answer")
            cleaned = "" if item is None else str(item).strip()
            if cleaned:
                values.append(cleaned)
        return [], values

    judge_map = (
        _judge_polarity_map(options)
        if (qtype == QuestionType.JUDGE or len(options) == 2)
        else {}
    )

    selected: list[str] = []
    for item in data:
        value = _extract_dict_choice_value(item) if isinstance(item, dict) else item
        if value is None:
            continue
        if isinstance(value, bool):
            target = judge_map.get(value) if judge_map else None
            if target and target not in selected:
                selected.append(target)
            continue
        token = str(value).strip()
        if not token:
            continue
        id_prefix_match = _ID_PREFIX_RE.fullmatch(token)
        if id_prefix_match:
            token = id_prefix_match.group(1).strip()
        trailing_id_match = _TRAILING_ID_RE.search(token)
        if trailing_id_match and trailing_id_match.group(1).strip() in by_id:
            target = by_id[trailing_id_match.group(1).strip()]
            if target not in selected:
                selected.append(target)
            continue
        if trailing_id_match:
            token = token[: trailing_id_match.start()].strip()
        stripped_token = _strip_option_prefix(token)
        if token in by_id:
            target = by_id[token]
        elif token in by_text:
            target = by_text[token]
        elif stripped_token in by_stripped_text:
            target = by_stripped_text[stripped_token]
        elif (
            (
                re.fullmatch(r"[A-Ha-h]+", token)
                or _SEPARATED_LETTERS_RE.fullmatch(token)
            )
            and all(
                _LETTERS.index(char) < len(options)
                for char in re.findall(r"[A-Ha-h]", token.upper())
            )
        ):
            for char in re.findall(r"[A-Ha-h]", token.upper()):
                idx = _LETTERS.index(char)
                ident = str(options[idx]["id"])
                if ident not in selected:
                    selected.append(ident)
            continue
        elif judge_map and _judge_polarity(token) is not None:
            target = judge_map.get(_judge_polarity(token))
        elif token.isdigit() and 0 < int(token) <= len(options):
            target = str(options[int(token) - 1]["id"])
        else:
            target = None
        if target and target not in selected:
            selected.append(target)
    return selected, []


def letters_to_indexes(letters: str, option_count: int = 0) -> list[int]:
    """将选项字母串（如 'ABD'）转换为去重后的 0-based 下标列表。"""
    idxs: list[int] = []
    for ch in (letters or "").upper():
        idx = ord(ch) - ord("A")
        if idx < 0 or idx > 7 or idx in idxs:
            continue
        if option_count and idx >= option_count:
            continue
        idxs.append(idx)
    return idxs


def parse_vision_answer(answer: str, option_count: int = 0) -> tuple[list[int], str]:
    """解析视觉模型回复，返回 (选项下标列表, 填空文本)。"""
    text = strip_think_tags(str(answer or ""), drop_unclosed=False).strip()
    if not text:
        return [], ""

    fill = _FILL_RE.search(text)
    if fill:
        value = fill.group(1).strip().splitlines()[0].strip().strip("`\"'。；; ")
        return [], value

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for cand in [text, *reversed(lines)]:
        compact = re.sub(r"[\s,，、和/|+]+", "", cand).strip("。；;.!！?？:：()（）[]【】")
        if _LETTER_TOKEN_RE.match(compact):
            idxs = letters_to_indexes(compact, option_count)
            if idxs:
                return idxs, ""

    match = _LETTER_ANSWER_RE.search(text)
    if match:
        idxs = letters_to_indexes(match.group(1), option_count)
        if idxs:
            return idxs, ""
    return [], ""


def parse_reference_answer_text(value: str | None) -> dict:
    """把「参考答案：B」/「参考答案：错」/「参考答案：A、B、C」解析成答案字典。"""
    raw = normalize_text(value)
    raw = raw.replace("参考答案", "").replace("：", " ").replace(":", " ").strip()
    cleaned = re.sub(r"[\s、，,;；/]+", "", raw)
    if cleaned and re.fullmatch(r"[A-Za-z]+", cleaned):
        return {"letters": [letter.upper() for letter in cleaned]}
    return {"text": raw} if raw else {}
