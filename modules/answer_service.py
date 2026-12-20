# encoding=utf-8
"""跨答题引擎共享的外部题库懒加载器、高置信度直出匹配与 LLM 熔断/多级回退服务。"""
from __future__ import annotations

from collections.abc import Callable
import re

from modules import llm
from modules.answer_parser import QuestionType
from modules.html_utils import extract_plain_text
from modules.logger import Logger
from modules.question_bank import (
    DEFAULT_QUESTION_BANK_MODE,
    QUESTION_BANK_MODES,
    QuestionBankClient,
    QuestionBankResult,
    normalize_question_bank_mode,
)
from modules.text_utils import brief, compact_text, loose_key, similarity

logger = Logger()

_ANSWER_PREFIX_RE = re.compile(
    r"^(?:【?\s*(?:参考答案|正确答案|标准答案|答案)\s*】?\s*[:：]?\s*)+",
    re.IGNORECASE,
)
_OPTION_LABEL_PREFIX_RE = re.compile(
    r"^(?:[\(（\[]?[A-Ha-h][\)）\]]?\s*[\.、．:：\)）\]]\s*)(.+)$"
)
_BARE_LETTER_RE = re.compile(r"^[A-Ha-h]+$")
_STRONG_SPLIT_RE = re.compile(r"(?:\r?\n|###|#@#|&&&|\||#)+")
_WEAK_MULTI_SPLIT_RE = re.compile(r"[；;、]+")

_TRUE_TOKENS = frozenset(
    {"对", "正确", "是", "√", "✓", "true", "t", "yes", "right", "对的", "正确的"}
)
_FALSE_TOKENS = frozenset(
    {"错", "错误", "否", "×", "✗", "✕", "false", "f", "no", "wrong", "错的", "错误的"}
)
_INVALID_FILL_HINTS = (
    "暂无答案",
    "未找到",
    "无答案",
    "暂无",
    "请联系",
    "题目不完整",
    "无法回答",
    "抱歉",
    "暂未收录",
)


def _clean_bank_text(raw: str | None) -> str:
    text = extract_plain_text(raw or "") or str(raw or "").strip()
    text = _ANSWER_PREFIX_RE.sub("", text).strip()
    while text.endswith("#"):
        text = text[:-1].strip()
    return text


def _strip_option_label(text: str) -> str:
    cleaned = str(text or "").strip()
    match = _OPTION_LABEL_PREFIX_RE.match(cleaned)
    if match:
        tail = match.group(1).strip()
        if tail:
            return tail
    return cleaned


def _judge_polarity(text: str | None) -> bool | None:
    cleaned = _strip_option_label(_clean_bank_text(text))
    token = compact_text(cleaned).lower().strip("。；;.!！?？()（）[]【】'\"")
    if not token:
        return None
    if token in _TRUE_TOKENS:
        return True
    if token in _FALSE_TOKENS:
        return False
    return None


def _normalize_choices(choices: list) -> list[tuple[object, str, str, str]]:
    """把选项统一转为 (option_id, plain_text, compact, loose) 列表。"""
    normalized: list[tuple[object, str, str, str]] = []
    for idx, item in enumerate(choices or []):
        if isinstance(item, dict):
            opt_id = item.get("id")
            if opt_id is None:
                continue
            plain = extract_plain_text(item.get("content", "")) or str(
                item.get("content") or item.get("text") or ""
            ).strip()
        else:
            opt_id = idx
            plain = extract_plain_text(str(item or "")) or str(item or "").strip()
        plain = _strip_option_label(plain)
        normalized.append((opt_id, plain, compact_text(plain), loose_key(plain)))
    return normalized


def _match_single_option_text(
    candidate: str,
    normalized_options: list[tuple[object, str, str, str]],
) -> object | None:
    """仅按选项内容高置信度唯一匹配单个选项；绝不盲信裸选项字母（防选项乱序）。"""
    cleaned = _strip_option_label(_clean_bank_text(candidate))
    if not cleaned:
        return None
    # 裸选项字母受选项随机乱序影响，拒绝直出，交由大模型结合上下文复核
    if _BARE_LETTER_RE.fullmatch(cleaned):
        return None

    cand_compact = compact_text(cleaned)
    if cand_compact:
        exact_compact = [
            opt_id for opt_id, _, opt_compact, _ in normalized_options if opt_compact == cand_compact
        ]
        if len(exact_compact) == 1:
            return exact_compact[0]

    cand_loose = loose_key(cleaned)
    if cand_loose:
        exact_loose = [
            opt_id for opt_id, _, _, opt_loose in normalized_options if opt_loose == cand_loose
        ]
        if len(exact_loose) == 1:
            return exact_loose[0]

    if len(cand_loose) >= 4:
        scored = sorted(
            (
                (similarity(cleaned, opt_plain, compact=True), opt_id)
                for opt_id, opt_plain, _, _ in normalized_options
                if opt_plain
            ),
            key=lambda pair: pair[0],
            reverse=True,
        )
        if scored:
            best_score, best_id = scored[0]
            second_score = scored[1][0] if len(scored) > 1 else 0.0
            if best_score >= 0.90 and (len(scored) == 1 or second_score <= 0.75):
                return best_id

    return None


def _match_multiple_segments(
    segments: list[str],
    normalized_options: list[tuple[object, str, str, str]],
) -> list | None:
    matched: list = []
    seen: set[str] = set()
    for seg in segments:
        hit = _match_single_option_text(seg, normalized_options)
        if hit is None:
            return None
        key = str(hit)
        if key not in seen:
            seen.add(key)
            matched.append(hit)
    return matched if matched else None


def match_bank_options(
    result: QuestionBankResult | None,
    choices: list,
    question_type,
    *,
    excluded: set[str] | None = None,
    wrong_signatures: set[tuple] | None = None,
) -> list | None:
    """尝试把外部题库数据库原题（ai=False）高置信度直接映射到选项 ID（或 0-based 下标）。

    若来源为题库 AI 生成（ai=True）、来源未知（ai=None）、命中裸字母、存在歧义
    或与历史错题冲突，则一律返回 None，由调用方安全回退至大模型复核。
    """
    if result is None or not str(result.answer or "").strip():
        return None
    if result.ai is not False:
        return None

    try:
        qtype = int(question_type)
    except (TypeError, ValueError):
        qtype = int(QuestionType.SINGLE)

    if qtype == int(QuestionType.FILL):
        return None

    normalized_options = _normalize_choices(choices)
    if not normalized_options:
        return None

    excluded_set = {str(item) for item in (excluded or ())}
    wrong_sigs = {
        tuple(sorted(str(x) for x in sig)) for sig in (wrong_signatures or ())
    }

    raw_answer = str(result.answer or "").strip()

    # 1. 判断题优先按极性唯一匹配（同时支持 2 选项是非题）
    if qtype == int(QuestionType.JUDGE) or len(normalized_options) == 2:
        ans_pol = _judge_polarity(raw_answer)
        if ans_pol is not None:
            pol_map: dict[bool, list] = {True: [], False: []}
            for opt_id, opt_plain, _, _ in normalized_options:
                opt_pol = _judge_polarity(opt_plain)
                if opt_pol is not None:
                    pol_map[opt_pol].append(opt_id)
            if len(pol_map[True]) == 1 and len(pol_map[False]) == 1:
                chosen = pol_map[ans_pol][0]
                if str(chosen) in excluded_set:
                    return None
                if (str(chosen),) in wrong_sigs:
                    return None
                return [chosen]

    # 2. 单选题 / 判断题精确文本匹配
    if qtype in (int(QuestionType.SINGLE), int(QuestionType.JUDGE)):
        parts = [p.strip() for p in _STRONG_SPLIT_RE.split(raw_answer) if p.strip()]
        if len(parts) > 1:
            # 题库返回多段文本时仅在整体恰好匹配某选项时才直出
            hit = _match_single_option_text(raw_answer, normalized_options)
        else:
            hit = _match_single_option_text(raw_answer, normalized_options)
        if hit is None:
            return None
        if str(hit) in excluded_set or (str(hit),) in wrong_sigs:
            return None
        return [hit]

    # 3. 多选题：要求拆分后的每一个片段都能唯一命中有效选项
    if qtype == int(QuestionType.MULTIPLE):
        strong_parts = [p.strip() for p in _STRONG_SPLIT_RE.split(raw_answer) if p.strip()]
        matched = None
        if len(strong_parts) >= 2:
            matched = _match_multiple_segments(strong_parts, normalized_options)
        else:
            # 只有一段时：先试弱分隔符（；;、）拆成 >=2 个选项；若不成立再尝试单选项完整匹配
            weak_parts = [p.strip() for p in _WEAK_MULTI_SPLIT_RE.split(raw_answer) if p.strip()]
            if len(weak_parts) >= 2:
                matched = _match_multiple_segments(weak_parts, normalized_options)
            if matched is None and strong_parts:
                single_hit = _match_single_option_text(strong_parts[0], normalized_options)
                if single_hit is not None:
                    matched = [single_hit]
        if not matched:
            return None
        sig = tuple(sorted(str(item) for item in matched))
        if sig in wrong_sigs:
            return None
        return matched

    return None


def match_bank_fill(
    result: QuestionBankResult | None,
    *,
    wrong_signatures: set[tuple] | None = None,
) -> list[str] | None:
    """尝试把外部题库数据库原题（ai=False）高置信度直接解析为填空答案列表。"""
    if result is None or not str(result.answer or "").strip():
        return None
    if result.ai is not False:
        return None

    raw = str(result.answer or "").strip()
    parts = [_clean_bank_text(p) for p in _STRONG_SPLIT_RE.split(raw)]
    cleaned = [p for p in parts if p]
    if not cleaned:
        return None
    for item in cleaned:
        if len(item) > 120:
            return None
        if any(hint in item for hint in _INVALID_FILL_HINTS):
            return None

    wrong_sigs = {tuple(str(x) for x in sig) for sig in (wrong_signatures or ())}
    if tuple(cleaned) in wrong_sigs:
        return None
    return cleaned


class QuestionBankHelper:
    """统一管理 QuestionBankClient 的懒加载、作用域校验、直出匹配、查询降级与统计输出。"""

    def __init__(
        self,
        client=None,
        *,
        proxy: str = "",
        scope: str = "",
        mode: str | None = None,
    ):
        self.client = client
        self.proxy = str(proxy or "")
        self.scope = str(scope or "").strip().lower()
        self._explicit_mode = (
            normalize_question_bank_mode(mode) if mode is not None else None
        )
        self.ready = client is not None
        self.owns_client = False
        self.direct_hit_count = 0

    def get(self):
        if self.ready:
            return self.client
        self.ready = True
        try:
            self.client = QuestionBankClient.from_config(proxy=self.proxy)
            self.owns_client = self.client is not None
        except Exception as exc:
            logger.debug(f"初始化外部题库失败: {exc}")
            self.client = None
            self.owns_client = False
        return self.client

    @property
    def mode(self) -> str:
        if self._explicit_mode is not None:
            return self._explicit_mode
        client_mode = getattr(self.client, "mode", None)
        if client_mode is not None:
            return normalize_question_bank_mode(client_mode)
        try:
            conf = llm.question_bank_conf()
            return normalize_question_bank_mode(conf.get("mode"))
        except Exception:
            return DEFAULT_QUESTION_BANK_MODE

    def is_direct_first(self) -> bool:
        return self.mode == "direct_first"

    def can_query(self) -> bool:
        bank = self.get()
        if bank is None or not bank.enabled():
            return False
        return self.allows_scope(bank)

    def allows_scope(self, bank=None) -> bool:
        target = self.client if bank is None else bank
        if target is None or not self.scope:
            return True
        allows_fn = getattr(target, "allows_scope", None)
        if callable(allows_fn):
            try:
                return bool(allows_fn(self.scope))
            except Exception as exc:
                logger.debug(f"外部题库作用域判断异常: {exc}")
                return False
        return True

    def query_result(
        self, title: str, options: list[str], question_type
    ) -> QuestionBankResult | None:
        if (
            type(self).query is not QuestionBankHelper.query
            or "query" in self.__dict__
        ):
            try:
                answer = self.query(title, options, question_type) or ""
            except Exception as exc:
                logger.debug(f"外部题库查询降级: {exc}")
                return None
            return QuestionBankResult(answer=str(answer), ai=None) if answer else None
        bank = self.get()
        if bank is None or not bank.enabled():
            return None
        if not self.allows_scope(bank):
            return None
        try:
            query_result_fn = getattr(bank, "query_result", None)
            if callable(query_result_fn):
                if self.scope:
                    return query_result_fn(
                        title, options, question_type, scope=self.scope
                    )
                return query_result_fn(title, options, question_type)
            answer = bank.query(title, options, question_type) or ""
            if not answer:
                return None
            return QuestionBankResult(answer=str(answer), ai=None)
        except Exception as exc:
            logger.debug(f"外部题库查询降级: {exc}")
            return None

    def query(self, title: str, options: list[str], question_type) -> str:
        result = self.query_result(title, options, question_type)
        return result.answer if result is not None else ""

    def resolve_direct_options(
        self,
        result: QuestionBankResult | None,
        choices: list,
        question_type,
        *,
        excluded: set[str] | None = None,
        wrong_signatures: set[tuple] | None = None,
    ) -> list | None:
        if not self.is_direct_first():
            return None
        matched = match_bank_options(
            result,
            choices,
            question_type,
            excluded=excluded,
            wrong_signatures=wrong_signatures,
        )
        if matched:
            self.direct_hit_count += 1
        return matched

    def resolve_direct_fill(
        self,
        result: QuestionBankResult | None,
        *,
        wrong_signatures: set[tuple] | None = None,
    ) -> list[str] | None:
        if not self.is_direct_first():
            return None
        matched = match_bank_fill(result, wrong_signatures=wrong_signatures)
        if matched:
            self.direct_hit_count += 1
        return matched

    def log_stats(self) -> None:
        if self.client is None:
            return
        try:
            self.client.log_stats()
        except Exception as exc:
            logger.debug(f"外部题库统计输出失败: {exc}")

    def close(self) -> None:
        if self.owns_client and self.client is not None:
            close_fn = getattr(self.client, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
            self.owns_client = False

    def __enter__(self) -> QuestionBankHelper:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


class LlmCircuitBreaker:
    """记录自定义大模型不可重试故障（401/402 等），避免整卷逐题重复超时。"""

    def __init__(self) -> None:
        self.disabled = False
        self.warned = False

    def trip(
        self,
        exc: BaseException,
        *,
        warn_message: str | None = None,
        event_name: str | None = None,
    ) -> None:
        self.disabled = True
        if not self.warned:
            self.warned = True
            msg = warn_message or (
                f"自定义大模型不可用({exc}), 本试卷后续题目将跳过 LLM 直接降级."
            )
            logger.warn(msg, shift=True)
            if event_name:
                logger.event(
                    event_name,
                    结果="LLM 已禁用",
                    错误=logger.summarize_exception(exc),
                )

    def reset(self) -> None:
        self.disabled = False
        self.warned = False

    def run_fallback_chain(
        self,
        providers: list[tuple[str, Callable[[], object], bool]],
        *,
        validate: Callable[[object], object] | None = None,
        warn_message_factory: Callable[[BaseException], str] | None = None,
        fail_log_prefix: str = "答题",
    ) -> tuple[str, object]:
        """按优先级依次调用答题提供方；遇到 NonRetryableLLMError 时对受控 LLM 触发熔断。

        providers 元素格式: (provider_name, invoke_fn, is_custom_llm)
        返回 (命中提供方名, 有效结果)；全部失败抛出 ValueError。
        """
        for name, invoke_fn, is_custom_llm in providers:
            if is_custom_llm and self.disabled:
                continue
            try:
                raw = invoke_fn()
            except llm.NonRetryableLLMError as exc:
                if is_custom_llm:
                    warn_msg = (
                        warn_message_factory(exc)
                        if callable(warn_message_factory)
                        else None
                    )
                    self.trip(exc, warn_message=warn_msg)
                logger.debug(f"{name} {fail_log_prefix}快速失败: {exc}")
                continue
            except Exception as exc:
                logger.debug(f"{name} {fail_log_prefix}失败: {exc}")
                continue
            result = validate(raw) if callable(validate) else raw
            if result:
                return name, result
            raw_preview = brief(str(raw), 160) if raw is not None else "None"
            logger.debug(f"{name} 返回结果无效, 继续兜底. 原始回复={raw_preview}")
        raise ValueError(f"AI 未给出有效的{fail_log_prefix}结果")
