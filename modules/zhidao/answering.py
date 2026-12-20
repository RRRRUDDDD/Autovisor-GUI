# encoding=utf-8
"""知到作业/考试单题作答策略: 本地题库 -> 排除法 -> 外部题库直出 -> 大模型重试 -> 随机兜底."""
from __future__ import annotations

import random

from modules import llm
from modules.answer_parser import parse_homework_answer
from modules.zhidao.prompts import (
    ROLLBACK_RETRIES,
    _wrong_combos,
    build_homework_prompt,
)


class HomeworkAnswerStrategy:
    """封装单题答案生成流水线, 通过回调与 worker 的题库/LLM/取消状态协作."""

    @staticmethod
    def fallback_values(question: dict, options: list | None = None) -> list[str]:
        qtype = question.get("type", 1)
        pool = options if options is not None else question.get("options") or []
        if qtype == 3:
            raise ValueError(f"题目 {question.get('eid')} 未获得有效填空答案")
        if not pool:
            raise ValueError(f"题目 {question.get('eid')} 没有可选项")
        count = min(2, len(pool)) if qtype == 2 else 1
        return [str(item["id"]) for item in random.sample(pool, count)]

    def answer_question(
        self,
        question: dict,
        row: dict | None,
        *,
        bank_helper,
        llm_disabled: bool,
        is_cancelled,
        ask_fn,
        disable_llm_fn,
        fallback_fn,
        bank_result_fn,
        bank_reference_fn=None,
    ) -> tuple[list, str]:
        qtype = question.get("type", 1)
        options = question.get("options") or []
        combos = _wrong_combos(row)
        analysis = (row or {}).get("ai_analysis") or ""
        valid_ids = {str(option["id"]) for option in options}

        cached = [str(item) for item in (row or {}).get("correct_options") or []]
        if cached:
            if qtype == 3:
                fills = [item for item in cached if item.strip()]
                if fills:
                    return fills, "题库"
            elif all(item in valid_ids for item in cached):
                return cached, "题库"

        if not options and qtype != 3:
            raise ValueError(f"题目 {question.get('eid')} 没有可选项")

        excluded: list[str] = []
        candidates: list[dict] = list(options)
        if qtype in (1, 14):
            for combo in combos:
                excluded.extend(item for item in combo if item not in excluded)
            candidates = [option for option in options if str(option["id"]) not in excluded]
            if len(candidates) == 1:
                return [str(candidates[0]["id"])], "排除法"
            if not candidates:
                candidates = list(options)

        if qtype == 3:
            wrong_signatures = {tuple(combo) for combo in combos}
        else:
            wrong_signatures = {tuple(sorted(combo)) for combo in combos}

        direct_first = bank_helper.is_direct_first()
        if llm_disabled and not direct_first:
            return fallback_fn(question, candidates if qtype in (1, 14) else None), "随机"

        bank_res = None
        if bank_reference_fn is None:
            bank_res = bank_result_fn(question)
            bank_reference = bank_res.answer if bank_res is not None else ""
            bank_is_ai = bank_res.ai if bank_res is not None else None
        else:
            bank_reference = bank_reference_fn(question)
            bank_is_ai = None

        if direct_first and bank_res is not None:
            direct = self._resolve_direct_bank(
                bank_helper,
                bank_res,
                qtype=qtype,
                options=options,
                valid_ids=valid_ids,
                excluded=excluded,
                wrong_signatures=wrong_signatures,
            )
            if direct is not None:
                return direct

        if llm_disabled:
            return fallback_fn(question, candidates if qtype in (1, 14) else None), "随机"

        if qtype in (1, 14):
            return self._ask_single_or_judge(
                question,
                options=options,
                candidates=candidates,
                valid_ids=valid_ids,
                combos=combos,
                analysis=analysis,
                excluded=excluded,
                bank_reference=bank_reference,
                bank_is_ai=bank_is_ai,
                is_cancelled=is_cancelled,
                ask_fn=ask_fn,
                disable_llm_fn=disable_llm_fn,
                fallback_fn=fallback_fn,
            )

        return self._ask_multiple_or_fill(
            question,
            qtype=qtype,
            valid_ids=valid_ids,
            combos=combos,
            analysis=analysis,
            wrong_signatures=wrong_signatures,
            bank_reference=bank_reference,
            bank_is_ai=bank_is_ai,
            is_cancelled=is_cancelled,
            ask_fn=ask_fn,
            disable_llm_fn=disable_llm_fn,
            fallback_fn=fallback_fn,
        )

    @staticmethod
    def _resolve_direct_bank(
        bank_helper,
        bank_res,
        *,
        qtype: int,
        options: list[dict],
        valid_ids: set[str],
        excluded: list[str],
        wrong_signatures: set[tuple],
    ) -> tuple[list, str] | None:
        if qtype == 3:
            direct_fills = bank_helper.resolve_direct_fill(
                bank_res, wrong_signatures=wrong_signatures
            )
            if direct_fills:
                return direct_fills, "外部题库"
            return None
        direct_ids = bank_helper.resolve_direct_options(
            bank_res,
            options,
            qtype,
            excluded=set(excluded) if qtype in (1, 14) else None,
            wrong_signatures=wrong_signatures,
        )
        if direct_ids:
            resolved = [str(item) for item in direct_ids if str(item) in valid_ids]
            if qtype in (1, 14) and resolved:
                return resolved[:1], "外部题库"
            if qtype == 2 and resolved:
                return resolved, "外部题库"
        return None

    @staticmethod
    def _ask_single_or_judge(
        question: dict,
        *,
        options: list[dict],
        candidates: list[dict],
        valid_ids: set[str],
        combos: list[list[str]],
        analysis: str,
        excluded: list[str],
        bank_reference: str,
        bank_is_ai: bool | None,
        is_cancelled,
        ask_fn,
        disable_llm_fn,
        fallback_fn,
    ) -> tuple[list, str]:
        prompt = build_homework_prompt(
            question,
            wrong_combos=combos,
            analysis=analysis,
            excluded=excluded,
            bank_reference=bank_reference,
            bank_is_ai=bank_is_ai,
        )
        excluded_set = set(excluded)
        for _attempt in range(ROLLBACK_RETRIES):
            if is_cancelled():
                return [], "取消"
            try:
                reply = ask_fn(prompt)
            except llm.NonRetryableLLMError as exc:
                disable_llm_fn(exc)
                return fallback_fn(question, candidates), "随机"
            ids, _ = parse_homework_answer(reply, question)
            ids = [item for item in ids if item in valid_ids]
            if ids and not any(item in excluded_set for item in ids):
                return ids[:1], "AI"
            prompt += "\n【重要】你上次给出的答案已被判定错误，请重新选择。"
        pool = candidates or options
        return [str(random.choice(pool)["id"])], "随机"

    @staticmethod
    def _ask_multiple_or_fill(
        question: dict,
        *,
        qtype: int,
        valid_ids: set[str],
        combos: list[list[str]],
        analysis: str,
        wrong_signatures: set[tuple],
        bank_reference: str,
        bank_is_ai: bool | None,
        is_cancelled,
        ask_fn,
        disable_llm_fn,
        fallback_fn,
    ) -> tuple[list, str]:
        prompt = build_homework_prompt(
            question,
            wrong_combos=combos,
            analysis=analysis,
            bank_reference=bank_reference,
            bank_is_ai=bank_is_ai,
        )
        last: tuple[list, str] = ([], "")
        for _attempt in range(ROLLBACK_RETRIES):
            if is_cancelled():
                return [], "取消"
            try:
                reply = ask_fn(prompt)
            except llm.NonRetryableLLMError as exc:
                disable_llm_fn(exc)
                return fallback_fn(question), "随机"
            ids, fills = parse_homework_answer(reply, question)
            if qtype == 3:
                fills = [item for item in fills if item.strip()]
                if not fills:
                    prompt += "\n【重要】答案不能为空，请重新作答。"
                    continue
                last = (fills, "AI")
                if tuple(fills) not in wrong_signatures:
                    return last
            else:
                ids = [item for item in ids if item in valid_ids]
                if not ids:
                    prompt += "\n【重要】你上次没有给出有效选项，请重新作答。"
                    continue
                last = (ids, "AI")
                if tuple(sorted(ids)) not in wrong_signatures:
                    return last
            prompt += "\n【重要】该答案组合已被判定错误，请换一个答案。"
        if last[0]:
            return last
        return fallback_fn(question), "随机"
