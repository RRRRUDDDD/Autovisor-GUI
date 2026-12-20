# encoding=utf-8
import unittest
from unittest.mock import patch

from modules import llm
from modules import question_bank as qb
from modules.exam_ctx import (
    AiExamBase,
    AiFormalExamCtx,
    AiHomeworkCtx,
    build_answer_prompt,
    build_fill_prompt,
)
from modules.zhidao_exam_worker import ZhidaoExamWorker
from modules.zhidao_homework_worker import ZhidaoHomeworkWorker, build_homework_prompt

TOKEN = "test-token"

QUESTION = {
    "eid": 1,
    "type": 1,
    "content": "<p>2 + 2 = ?</p>",
    "options": [
        {"id": 11, "content": "<b>3</b>"},
        {"id": 12, "content": "<b>4</b>"},
    ],
}

HOMEWORK_QUESTION = {
    "eid": 7,
    "type": 1,
    "content": "<p>地球自转方向</p>",
    "options": [
        {"id": 21, "content": "<p>自西向东</p>"},
        {"id": 22, "content": "<p>自东向西</p>"},
    ],
}


class _Response:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status_code = status

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


class _Session:
    def __init__(self, handler, headers=None):
        self.handler = handler
        self.headers = dict(headers or {})
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        result = self.handler(url, kwargs)
        if isinstance(result, Exception):
            raise result
        return result


class QuestionBankClientTests(unittest.TestCase):
    def _client(self, handler, token=TOKEN, **kwargs):
        kwargs.setdefault("retry_delay", 0.0)
        session = _Session(handler)
        client = qb.QuestionBankClient(
            token=token, query_url="https://bank.example/query", session=session, **kwargs
        )
        return client, session

    def test_disabled_when_token_empty(self):
        def handler(url, kwargs):  # pragma: no cover - 不应被调用
            raise AssertionError(f"空 token 不应发起请求: {url}")

        client, session = self._client(handler, token="")
        self.assertFalse(client.enabled())
        self.assertIsNone(client.query("题目", ["A", "B"]))
        self.assertEqual(session.calls, [])
        self.assertEqual(client.stats(), (0, 0))

    def test_probe_reports_disabled_without_network(self):
        def handler(url, kwargs):  # pragma: no cover - 不应被调用
            raise AssertionError(f"空 token 不应发起请求: {url}")

        client, session = self._client(handler, token="")
        result = client.probe()
        self.assertFalse(result["ok"])
        self.assertIn("Token", result["message"])
        self.assertEqual(session.calls, [])

    def test_probe_reads_remaining_from_info(self):
        def handler(url, kwargs):
            self.assertTrue(url.endswith("/info"))
            return _Response({"code": 1, "data": {"times": 42}})

        client, session = self._client(handler)
        result = client.probe()
        self.assertTrue(result["ok"])
        self.assertEqual(result["remaining"], 42)
        self.assertIn("42", result["message"])
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(client.remaining, 42)

    def test_probe_without_remaining_still_succeeds(self):
        def handler(url, kwargs):
            return _Response({"code": 1, "data": {}})

        client, _ = self._client(handler)
        result = client.probe()
        self.assertTrue(result["ok"])
        self.assertIsNone(result["remaining"])

    def test_probe_degrades_on_network_error(self):
        def handler(url, kwargs):
            return RuntimeError("boom")

        client, _ = self._client(handler)
        result = client.probe()
        self.assertFalse(result["ok"])
        self.assertIn("失败", result["message"])

    def test_probe_rejects_http_error_statuses(self):
        for status in (401, 403, 500):
            with self.subTest(status=status):

                def handler(url, kwargs, code=status):
                    return _Response({"code": 1, "data": {"times": 5}}, status=code)

                client, _ = self._client(handler)
                result = client.probe()
                self.assertFalse(result["ok"])
                self.assertIn("失败", result["message"])

    def test_probe_rejects_invalid_token_code_zero(self):
        def handler(url, kwargs):
            return _Response({"code": 0, "message": "token 无效"})

        client, _ = self._client(handler)
        result = client.probe()
        self.assertFalse(result["ok"])
        self.assertIn("token 无效", result["message"])

    def test_info_url_ignores_trailing_slash(self):
        client = qb.QuestionBankClient(
            token=TOKEN, query_url="https://bank.example/query/"
        )
        self.assertEqual(client.info_url, "https://bank.example/info")

    def test_proxy_is_shared_with_requests_helper(self):
        def handler(url, kwargs):
            return _Response({"code": 1, "data": {"times": 1}})

        client, session = self._client(handler, proxy="http://127.0.0.1:7890")
        client.probe()
        self.assertEqual(
            session.calls[0][1]["proxies"],
            {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"},
        )

    def test_malformed_proxy_degrades_gracefully_in_probe_and_query(self):
        def handler(url, kwargs):  # pragma: no cover - 畸形代理不应发出请求
            raise AssertionError("畸形代理不应发起网络请求")

        client, session = self._client(handler, proxy="not-a-valid-proxy")
        result = client.probe()
        self.assertFalse(result["ok"])
        self.assertIn("失败", result["message"])
        self.assertIsNone(client.query("题目", ["A", "B"]))
        self.assertEqual(session.calls, [])

    def test_sanitize_session_clears_cookies(self):
        class _Cookies:
            def __init__(self):
                self.cleared = False

            def clear(self):
                self.cleared = True

        session = _Session(lambda url, kwargs: _Response({"code": 0}))
        session.cookies = _Cookies()
        qb.QuestionBankClient(token=TOKEN, session=session)
        self.assertTrue(session.cookies.cleared)

    def test_info_is_lazy_loaded_once_before_first_query(self):
        def handler(url, kwargs):
            if url.endswith("/info"):
                return _Response({"code": 1, "data": {"times": 3}})
            return _Response({"code": 0, "data": None})

        client, session = self._client(handler)
        client.query("题一", ["A"])
        client.query("题二", ["B"])
        info_calls = [call for call in session.calls if call[0].endswith("/info")]
        query_calls = [call for call in session.calls if call[0].endswith("/query")]
        self.assertEqual(len(info_calls), 1)
        self.assertEqual(info_calls[0][1]["params"], {"token": TOKEN})
        self.assertEqual(len(query_calls), 2)
        self.assertEqual(client.remaining, 3)
        self.assertEqual(client.stats(), (0, 2))

    def test_hit_syncs_remaining_times(self):
        def handler(url, kwargs):
            if url.endswith("/info"):
                return _Response({"code": 1, "data": {"times": 10}})
            return _Response({"code": 1, "data": {"answer": "B", "times": 9}})

        client, _ = self._client(handler)
        self.assertEqual(client.query("2 + 2 = ?", ["3", "4"]), "B")
        self.assertEqual(client.remaining, 9)
        self.assertEqual(client.stats(), (1, 1))

    def test_miss_does_not_decrement_remaining(self):
        def handler(url, kwargs):
            if url.endswith("/info"):
                return _Response({"code": 1, "data": {"times": 10}})
            return _Response({"code": 0, "data": None})

        client, _ = self._client(handler)
        self.assertIsNone(client.query("未知题目", ["A"]))
        self.assertEqual(client.remaining, 10)
        self.assertEqual(client.stats(), (0, 1))

    def test_zero_remaining_skips_query_requests(self):
        def handler(url, kwargs):
            if url.endswith("/info"):
                return _Response({"code": 1, "data": {"times": 0}})
            raise AssertionError("余额为 0 时不应请求查询接口")

        client, session = self._client(handler)
        self.assertIsNone(client.query("题目", ["A"]))
        self.assertEqual(len(session.calls), 1)
        self.assertEqual(client.stats(), (0, 0))

    def test_network_and_json_errors_degrade_to_none(self):
        def handler(url, kwargs):
            if url.endswith("/info"):
                return ConnectionError("boom")
            return _Response(ValueError("bad json"))

        client, _ = self._client(handler)
        self.assertIsNone(client.query("题目", ["A"]))
        self.assertEqual(client.stats(), (0, 1))

    def test_session_headers_strip_sensitive_fields(self):
        def handler(url, kwargs):
            return _Response({"code": 0, "data": None})

        session = _Session(
            handler,
            headers={
                "Cookie": "CASTGC=x",
                "Origin": "https://www.zhihuishu.com",
                "Referer": "https://www.zhihuishu.com/",
                "Authorization": "Bearer x",
            },
        )
        client = qb.QuestionBankClient(
            token=TOKEN, query_url="https://bank.example/query", session=session
        )
        self.assertTrue(client.enabled())
        lowered = {key.lower(): value for key, value in session.headers.items()}
        for key in ("cookie", "origin", "referer", "authorization"):
            self.assertNotIn(key, lowered)
        self.assertEqual(session.headers["User-Agent"], qb.USER_AGENT)
        client.query("题目", ["A"])
        for _, kwargs in session.calls:
            self.assertNotIn("headers", kwargs)
            self.assertNotIn("cookies", kwargs)

    def test_fresh_session_never_carries_cookies(self):
        client = qb.QuestionBankClient(token=TOKEN)
        lowered = {key.lower() for key in client.session.headers}
        self.assertNotIn("cookie", lowered)
        self.assertNotIn("origin", lowered)
        self.assertNotIn("referer", lowered)
        self.assertFalse(client.session.trust_env)
        self.assertEqual(len(client.session.cookies), 0)

    def test_type_mapping_and_params(self):
        seen = []

        def handler(url, kwargs):
            if url.endswith("/info"):
                return _Response({"code": 1, "data": {"times": 5}})
            seen.append(kwargs["params"])
            return _Response({"code": 0, "data": None})

        client, _ = self._client(handler)
        for qtype in (1, 2, 3, 14, 99):
            client.query("题目", ["选项A", "选项B"], qtype)
        self.assertEqual(
            [params["type"] for params in seen],
            ["single", "multiple", "completion", "judgement", "unknown"],
        )
        self.assertEqual(seen[0]["title"], "题目")
        self.assertEqual(seen[0]["options"], "选项A\n选项B")
        self.assertEqual(seen[0]["token"], TOKEN)

    def test_answer_extraction_supports_lists_and_dicts(self):
        def handler(url, kwargs):
            if url.endswith("/info"):
                return _Response({"code": 1, "data": {"times": 5}})
            return _Response(
                {"code": 1, "data": {"answer": [{"content": "A"}, {"content": "B"}]}}
            )

        client, _ = self._client(handler)
        self.assertEqual(client.query("多选题", ["A", "B"], 2), "A | B")

    def test_log_stats_emits_event(self):
        def handler(url, kwargs):
            if url.endswith("/info"):
                return _Response({"code": 1, "data": {"times": 5}})
            return _Response({"code": 1, "data": {"answer": "A", "times": 4}})

        client, _ = self._client(handler)
        client.query("题目", ["A"])
        with patch("modules.question_bank.logger.event") as event:
            client.log_stats()
        event.assert_called_once()
        self.assertEqual(event.call_args[0][0], "第三方题库统计")
        self.assertEqual(event.call_args[1], {"命中": 1, "查询": 1, "剩余": 4})

    def test_from_config_builds_disabled_client_for_blank_token(self):
        with patch(
            "modules.llm.question_bank_conf",
            return_value={"token": "", "url": "https://tk.enncy.cn/query"},
        ):
            client = qb.QuestionBankClient.from_config()
        self.assertFalse(client.enabled())
        self.assertEqual(client.query_url, "https://tk.enncy.cn/query")
        self.assertIsNone(client.scopes)

    def test_retries_transient_network_5xx_and_json_errors_up_to_3_attempts(self):
        for kind in ("network", "5xx", "json"):
            with self.subTest(kind=kind):
                attempts = {"n": 0}
                sleeps = []

                def handler(url, kwargs, mode=kind, attempts=attempts):
                    if url.endswith("/info"):
                        return _Response({"code": 1, "data": {"times": 10}})
                    attempts["n"] += 1
                    if attempts["n"] < 3:
                        if mode == "network":
                            return ConnectionError("transient")
                        if mode == "5xx":
                            return _Response({"error": "bad gateway"}, status=502)
                        return _Response(ValueError("truncated json"))
                    return _Response(
                        {"code": 1, "data": {"answer": "正确答案#", "times": 9, "ai": False}}
                    )

                client, _ = self._client(
                    handler, max_retries=3, retry_delay=0.1, sleep=sleeps.append
                )
                result = client.query_result("题目", ["A", "B"])
                self.assertIsNotNone(result)
                self.assertEqual(result.answer, "正确答案")
                self.assertFalse(result.ai)
                self.assertEqual(attempts["n"], 3)
                self.assertEqual(sleeps, [0.1, 0.2])

    def test_4xx_errors_do_not_retry(self):
        attempts = {"n": 0}
        sleeps = []

        def handler(url, kwargs):
            attempts["n"] += 1
            return _Response({"code": 0}, status=401)

        session = _Session(handler)
        client = qb.QuestionBankClient(
            token=TOKEN,
            query_url="https://bank.example/query",
            session=session,
            max_retries=3,
            retry_delay=0.1,
            sleep=sleeps.append,
        )
        res = client.probe()
        self.assertFalse(res["ok"])
        self.assertEqual(attempts["n"], 1)
        self.assertEqual(sleeps, [])

    def test_extract_answer_strips_trailing_hash_per_line_and_parses_ai_flag(self):
        self.assertEqual(
            qb._extract_answer("连续性#\n创新性#"),
            "连续性\n创新性",
        )
        self.assertEqual(
            qb._extract_answer("  答案一### \n#\n  答案二#  "),
            "答案一\n答案二",
        )

        def handler(url, kwargs):
            if url.endswith("/info"):
                return _Response({"code": 1, "data": {"times": 8}})
            return _Response(
                {
                    "code": 1,
                    "data": {
                        "answer": "选项A#\n选项B#",
                        "times": 7,
                        "ai": True,
                    },
                }
            )

        client, _ = self._client(handler)
        result = client.query_result("多选题", ["选项A", "选项B"], 2)
        self.assertIsNotNone(result)
        self.assertEqual(result.answer, "选项A\n选项B")
        self.assertTrue(result.ai)
        self.assertEqual(result.source_label, "题库AI生成")

    def test_scope_filtering_and_normalization(self):
        self.assertEqual(
            llm.normalize_conf({})["question_bank_scopes"],
            ["zhidao_exam", "ai_exam"],
        )
        self.assertEqual(
            llm.normalize_conf({"question_bank_scopes": []})["question_bank_scopes"],
            [],
        )
        self.assertEqual(
            llm.normalize_conf(
                {"questionBankScopes": ["AI_HOMEWORK", "invalid", "zhidao_exam", "ai_homework"]}
            )["question_bank_scopes"],
            ["zhidao_exam", "ai_homework"],
        )
        self.assertEqual(
            llm.normalize_conf({"question_bank_scopes": "zhidao_homework, ai_exam"})[
                "question_bank_scopes"
            ],
            ["zhidao_homework", "ai_exam"],
        )

        def handler(url, kwargs):
            if url.endswith("/info"):
                return _Response({"code": 1, "data": {"times": 5}})
            return _Response({"code": 1, "data": {"answer": "A", "times": 4, "ai": False}})

        client, session = self._client(handler, scopes=["zhidao_exam", "ai_exam"])
        self.assertIsNone(client.query("题目", ["A"], scope="zhidao_homework"))
        self.assertIsNone(client.query("题目", ["A"], scope="ai_homework"))
        self.assertEqual(session.calls, [])
        self.assertEqual(client.stats(), (0, 0))

        self.assertEqual(client.query("题目", ["A"], scope="zhidao_exam"), "A")
        self.assertEqual(client.stats(), (1, 1))


class BankReferenceInjectionTests(unittest.TestCase):
    def test_homework_prompt_includes_bank_reference(self):
        prompt = build_homework_prompt(HOMEWORK_QUESTION, bank_reference="答案是 自西向东")
        self.assertIn("【第三方题库参考】", prompt)
        self.assertIn("答案是 自西向东", prompt)

    def test_exam_prompt_includes_bank_reference(self):
        prompt = build_answer_prompt(
            1,
            "2 + 2 = ?",
            [{"id": 11, "content": "3"}, {"id": 12, "content": "4"}],
            extra={"题库参考": "答案选 4"},
        )
        self.assertIn("【第三方题库参考】", prompt)
        self.assertIn("答案选 4", prompt)

    def test_exam_without_reference_has_no_bank_section(self):
        prompt = build_answer_prompt(
            1, "2 + 2 = ?", [{"id": 11, "content": "3"}], extra={}
        )
        self.assertNotIn("第三方题库参考", prompt)

    def test_prompts_distinguish_database_and_ai_generated_sources(self):
        hw_db = build_homework_prompt(
            HOMEWORK_QUESTION, bank_reference="自西向东", bank_is_ai=False
        )
        hw_ai = build_homework_prompt(
            HOMEWORK_QUESTION, bank_reference="自西向东", bank_is_ai=True
        )
        self.assertIn("题库数据库", hw_db)
        self.assertNotIn("题库AI生成", hw_db)
        self.assertIn("题库AI生成", hw_ai)

        ex_db = build_answer_prompt(
            1,
            "2 + 2 = ?",
            [{"id": 11, "content": "3"}, {"id": 12, "content": "4"}],
            extra={"题库参考": "4", "题库AI生成": False},
        )
        ex_ai = build_fill_prompt(
            "2 + 2 = ___",
            extra={"题库参考": "4", "题库AI生成": True},
        )
        self.assertIn("题库数据库", ex_db)
        self.assertIn("题库AI生成", ex_ai)


class _FakeBank:
    def __init__(self, answer="B"):
        self.answer = answer
        self.calls = []
        self.logged = 0

    def enabled(self):
        return True

    def query(self, title, options=None, question_type=1):
        self.calls.append((title, list(options or []), question_type))
        return self.answer

    def log_stats(self):
        self.logged += 1


class _DisabledBank(_FakeBank):
    def enabled(self):
        return False


class _DummyApi:
    session = object()
    proxy = ""
    lock = None


class _DummyExam(AiExamBase):
    def _fetch_sheet_items(self):
        return []

    def _finish(self, submit, sheets):
        return (True, 0, 0)


class _CapturingAnswerer:
    def __init__(self, ids):
        self.ids = ids
        self.prompts = []

    def answer(self, prompt):
        self.prompts.append(prompt)
        return list(self.ids)


class ExamAnswerPipelineBankTests(unittest.TestCase):
    def _exam(self, bank):
        exam = _DummyExam(
            _DummyApi(), "course", "knowledge", "exam-test", "exam-paper", question_bank=bank
        )
        return exam

    def test_bank_reference_uses_plain_text(self):
        bank = _FakeBank("B")
        exam = self._exam(bank)
        reference = exam._bank_reference(
            {"content": "<p>2 + 2 = ?</p>"},
            1,
            [{"id": 11, "content": "<b>3</b>"}, {"id": 12, "content": "<b>4</b>"}],
        )
        self.assertEqual(reference, "B")
        self.assertEqual(bank.calls, [("2 + 2 = ?", ["3", "4"], 1)])

    def test_disabled_bank_returns_empty_reference(self):
        bank = _DisabledBank()
        exam = self._exam(bank)
        self.assertEqual(exam._bank_reference({"content": "题目"}, 1, []), "")
        self.assertEqual(bank.calls, [])

    def test_generate_answer_injects_reference_into_prompt(self):
        exam = self._exam(_FakeBank("B"))
        answerer = _CapturingAnswerer([12])
        exam.zhidao_answerer = answerer
        ids = exam._generate_answer(
            1,
            {"content": "2 + 2 = ?"},
            [{"id": 11, "content": "3"}, {"id": 12, "content": "4"}],
        )
        self.assertEqual(ids, [12])
        self.assertEqual(len(answerer.prompts), 1)
        self.assertIn("【第三方题库参考】", answerer.prompts[0])
        self.assertIn("B", answerer.prompts[0])

    def test_bank_errors_do_not_break_answer_generation(self):
        class _BrokenBank(_FakeBank):
            def query(self, *args, **kwargs):
                raise RuntimeError("bank down")

        exam = self._exam(_BrokenBank())
        answerer = _CapturingAnswerer([11])
        exam.zhidao_answerer = answerer
        ids = exam._generate_answer(
            1, {"content": "2 + 2 = ?"}, [{"id": 11, "content": "3"}]
        )
        self.assertEqual(ids, [11])
        self.assertNotIn("第三方题库参考", answerer.prompts[0])


class HomeworkWorkerBankTests(unittest.TestCase):
    def _worker(self, answerer, bank):
        return ZhidaoHomeworkWorker(
            None,
            course_id="course",
            store=object(),
            answerer=answerer,
            question_bank=bank,
            sleep=lambda _: None,
        )

    def test_worker_injects_bank_reference_before_llm(self):
        prompts = []

        def answerer(prompt):
            prompts.append(prompt)
            return '```answer\n[{"id": 21}]\n```'

        bank = _FakeBank("自西向东")
        worker = self._worker(answerer, bank)
        ids, source = worker._answer_question(HOMEWORK_QUESTION, None)
        self.assertEqual(ids, ["21"])
        self.assertEqual(source, "AI")
        self.assertEqual(bank.calls, [("地球自转方向", ["自西向东", "自东向西"], 1)])
        self.assertIn("【第三方题库参考】", prompts[0])
        self.assertIn("自西向东", prompts[0])

    def test_worker_skips_bank_when_cache_hit(self):
        bank = _FakeBank("自西向东")
        worker = self._worker(lambda _: self.fail("缓存命中不应调用 LLM"), bank)
        ids, source = worker._answer_question(
            HOMEWORK_QUESTION, {"correct_options": ["22"]}
        )
        self.assertEqual(ids, ["22"])
        self.assertEqual(source, "题库")
        self.assertEqual(bank.calls, [])

    def test_worker_survives_bank_failure(self):
        class _BrokenBank(_FakeBank):
            def query(self, *args, **kwargs):
                raise RuntimeError("bank down")

        prompts = []

        def answerer(prompt):
            prompts.append(prompt)
            return '```answer\n[{"id": 22}]\n```'

        worker = self._worker(answerer, _BrokenBank())
        ids, source = worker._answer_question(HOMEWORK_QUESTION, None)
        self.assertEqual(ids, ["22"])
        self.assertEqual(source, "AI")
        self.assertNotIn("第三方题库参考", prompts[0])

    def test_context_manager_closes_owned_session_and_redacts_token_in_debug_log(self):
        secret_tok = "enncy-secret-token-987654"
        logged = []

        class _BoomSession:
            headers = {}

            def get(self, url, **kwargs):
                raise RuntimeError(f"GET {url}?token={secret_tok} failed with {secret_tok}")

        with patch.object(qb.logger, "debug", side_effect=logged.append):
            client = qb.QuestionBankClient(
                token=secret_tok,
                query_url=f"https://bank.example/query?token={secret_tok}",
                session=_BoomSession(),
                retry_delay=0.0,
            )
            res = client.probe()
        self.assertFalse(res["ok"])
        self.assertTrue(logged)
        for msg in logged:
            self.assertNotIn(secret_tok, msg)
            self.assertIn("***REDACTED***", msg)

        closed = []
        with qb.QuestionBankClient(token=secret_tok) as owned_client:
            orig_close = owned_client.session.close

            def _track_close():
                closed.append(True)
                orig_close()

            owned_client.session.close = _track_close
        self.assertEqual(closed, [True])

    def test_workers_and_exam_ctxs_enforce_question_bank_scopes_and_ai_label(self):
        def handler(url, kwargs):
            if url.endswith("/info"):
                return _Response({"code": 1, "data": {"times": 10}})
            return _Response(
                {"code": 1, "data": {"answer": "自西向东#", "times": 9, "ai": True}}
            )

        session = _Session(handler)
        scoped_client = qb.QuestionBankClient(
            token=TOKEN,
            query_url="https://bank.example/query",
            session=session,
            scopes=["zhidao_exam", "ai_exam"],
            retry_delay=0.0,
        )

        # Homework workers / AI homework ctx skipped under exam-only scopes
        hw_prompts = []
        hw_worker = ZhidaoHomeworkWorker(
            None,
            course_id="course",
            store=object(),
            answerer=lambda p: (hw_prompts.append(p), '```answer\n[{"id": 21}]\n```')[1],
            question_bank=scoped_client,
            sleep=lambda _: None,
        )
        hw_worker._answer_question(HOMEWORK_QUESTION, None)
        self.assertNotIn("第三方题库参考", hw_prompts[0])
        self.assertEqual(session.calls, [])

        ai_hw = AiHomeworkCtx(
            _DummyApi(), "course", "k1", "t1", "p1", question_bank=scoped_client
        )
        self.assertEqual(ai_hw._bank_reference({"content": "题干"}, 1, []), "")
        self.assertEqual(session.calls, [])

        # Exam worker & AI formal exam ctx allowed and inject ai=True label
        exam_prompts = []
        exam_worker = ZhidaoExamWorker(
            None,
            course_id="course",
            store=object(),
            answerer=lambda p: (exam_prompts.append(p), '```answer\n[{"id": 21}]\n```')[1],
            question_bank=scoped_client,
            sleep=lambda _: None,
        )
        exam_worker._answer_question(HOMEWORK_QUESTION, None)
        self.assertIn("题库AI生成", exam_prompts[0])
        self.assertIn("自西向东", exam_prompts[0])
        self.assertNotIn("自西向东#", exam_prompts[0])

        ai_exam = AiFormalExamCtx(
            _DummyApi(), "course", "k1", "t1", "p1", question_bank=scoped_client
        )
        extra = ai_exam._build_prompt_extra({"content": "题干"}, 1, [])
        self.assertEqual(extra.get("题库参考"), "自西向东")
        self.assertIs(extra.get("题库AI生成"), True)

    def test_retries_http_429_and_preserves_multiline_bank_answer_in_zhidao_prompt(self):
        attempts = {"n": 0}
        sleeps = []

        def handler(url, kwargs):
            if url.endswith("/info"):
                return _Response({"code": 1, "data": {"times": 10}})
            attempts["n"] += 1
            if attempts["n"] == 1:
                return _Response({"error": "too many requests"}, status=429)
            return _Response(
                {
                    "code": 1,
                    "data": {
                        "answer": "选项一#\n选项二#",
                        "times": 9,
                        "ai": False,
                    },
                }
            )

        session = _Session(handler)
        client = qb.QuestionBankClient(
            token=TOKEN,
            query_url="https://bank.example/query",
            session=session,
            max_retries=3,
            retry_delay=0.1,
            sleep=sleeps.append,
        )
        res = client.query_result("多选题", ["选项一", "选项二"])
        self.assertIsNotNone(res)
        self.assertEqual(res.answer, "选项一\n选项二")
        self.assertEqual(attempts["n"], 2)
        self.assertEqual(sleeps, [0.1])

        # 验证知到作业/考试 prompt 保留多行题库参考换行，不被 _plain() 拍平
        exam_prompts = []
        exam_worker = ZhidaoExamWorker(
            None,
            course_id="course",
            store=object(),
            answerer=lambda p: (exam_prompts.append(p), '```answer\n[{"id": 21}]\n```')[1],
            question_bank=client,
            sleep=lambda _: None,
        )
        exam_worker._answer_question(HOMEWORK_QUESTION, None)
        self.assertIn("选项一\n选项二", exam_prompts[0])

        # 验证仅实现纯字符串 query() 的旧式题库来源标记为未知（ai=None）而非强行标为题库数据库
        from modules.answer_service import QuestionBankHelper

        class _LegacyBank:
            def enabled(self):
                return True

            def query(self, title, options, qtype):
                return "传统答案"

        helper = QuestionBankHelper(_LegacyBank())
        legacy_res = helper.query_result("题目", ["A"], 1)
        self.assertIsNotNone(legacy_res)
        self.assertEqual(legacy_res.answer, "传统答案")
        self.assertIsNone(legacy_res.ai)


class UnifiedAnswerPipelineTests(unittest.TestCase):
    def test_llm_config_normalizes_mode_and_popup_quiz_scope(self):
        conf = llm.normalize_conf(
            {
                "question_bank_token": "tok",
                "question_bank_mode": "DIRECT_FIRST",
                "question_bank_scopes": ["popup_quiz", "zhidao_exam", "unknown"],
            }
        )
        self.assertEqual(conf["question_bank_mode"], "direct_first")
        self.assertEqual(conf["question_bank_scopes"], ["zhidao_exam", "popup_quiz"])
        self.assertEqual(
            llm.normalize_conf({"question_bank_mode": "bad"})["question_bank_mode"],
            "assist",
        )

    def test_match_bank_options_and_fill_safety_rules(self):
        from modules.answer_service import match_bank_fill, match_bank_options

        opts = [
            {"id": 101, "content": "<p>自西向东</p>"},
            {"id": 102, "content": "<p>自东向西</p>"},
            {"id": 103, "content": "<p>自南向北</p>"},
        ]
        # 数据库原题精确命中
        self.assertEqual(
            match_bank_options(qb.QuestionBankResult("自西向东", ai=False), opts, 1),
            [101],
        )
        # 裸字母拒绝直出（防止选项乱序误选）
        self.assertIsNone(
            match_bank_options(qb.QuestionBankResult("A", ai=False), opts, 1)
        )
        # 题库 AI 生成与未知来源拒绝直出
        self.assertIsNone(
            match_bank_options(qb.QuestionBankResult("自西向东", ai=True), opts, 1)
        )
        self.assertIsNone(
            match_bank_options(qb.QuestionBankResult("自西向东", ai=None), opts, 1)
        )
        # 已知错题拒绝直出
        self.assertIsNone(
            match_bank_options(
                qb.QuestionBankResult("自西向东", ai=False),
                opts,
                1,
                excluded={"101"},
            )
        )
        # 判断题按极性匹配
        judge_opts = [{"id": 1, "content": "正确"}, {"id": 2, "content": "错误"}]
        self.assertEqual(
            match_bank_options(qb.QuestionBankResult("×", ai=False), judge_opts, 14),
            [2],
        )
        # 多选题要求全部片段命中；任一片段无法匹配则整体放弃直出
        self.assertEqual(
            match_bank_options(
                qb.QuestionBankResult("自西向东\n自南向北", ai=False), opts, 2
            ),
            [101, 103],
        )
        self.assertIsNone(
            match_bank_options(
                qb.QuestionBankResult("自西向东\n不存在选项", ai=False), opts, 2
            )
        )
        # 填空题
        self.assertEqual(
            match_bank_fill(qb.QuestionBankResult("牛顿第一定律#惯性", ai=False)),
            ["牛顿第一定律", "惯性"],
        )
        self.assertIsNone(
            match_bank_fill(qb.QuestionBankResult("暂无答案", ai=False))
        )
        self.assertIsNone(
            match_bank_fill(
                qb.QuestionBankResult("牛顿第一定律", ai=False),
                wrong_signatures={("牛顿第一定律",)},
            )
        )

    def test_homework_worker_direct_first_skips_llm_and_falls_back_on_ai_or_wrong(self):
        responses = []

        def handler(url, kwargs):
            if url.endswith("/info"):
                return _Response({"code": 1, "data": {"times": 10}})
            return _Response(responses.pop(0))

        session = _Session(handler)
        client = qb.QuestionBankClient(
            token=TOKEN,
            query_url="https://bank.example/query",
            session=session,
            scopes=["zhidao_homework", "zhidao_exam"],
            mode="direct_first",
            retry_delay=0.0,
        )

        # 1. 数据库原题直出：即使没有大模型也能直接作答
        responses.append({"code": 1, "data": {"answer": "自西向东", "times": 9, "ai": False}})
        worker = ZhidaoHomeworkWorker(
            None,
            course_id="course",
            store=object(),
            answerer=lambda _: self.fail("direct_first 精确命中时不应调用 LLM"),
            question_bank=client,
            sleep=lambda _: None,
        )
        worker._llm_disabled = True
        ids, source = worker._answer_question(HOMEWORK_QUESTION, None)
        self.assertEqual(ids, ["21"])
        self.assertEqual(source, "外部题库")

        # 2. 题库返回 ai=True 时不直出，自动注入参考并回退大模型复核
        responses.append({"code": 1, "data": {"answer": "自西向东", "times": 8, "ai": True}})
        prompts = []
        worker_llm = ZhidaoHomeworkWorker(
            None,
            course_id="course",
            store=object(),
            answerer=lambda p: (prompts.append(p), '```answer\n[{"id": 21}]\n```')[1],
            question_bank=client,
            sleep=lambda _: None,
        )
        ids, source = worker_llm._answer_question(HOMEWORK_QUESTION, None)
        self.assertEqual(ids, ["21"])
        self.assertEqual(source, "AI")
        self.assertEqual(len(prompts), 1)
        self.assertIn("题库AI生成", prompts[0])

    def test_ai_exam_direct_first_handles_options_and_fill_without_double_query(self):
        calls = []

        def handler(url, kwargs):
            calls.append(url)
            if url.endswith("/info"):
                return _Response({"code": 1, "data": {"times": 10}})
            if "填空" in kwargs["params"]["title"]:
                return _Response({"code": 1, "data": {"answer": "光速", "times": 8, "ai": False}})
            return _Response({"code": 1, "data": {"answer": "4", "times": 9, "ai": False}})

        session = _Session(handler)
        client = qb.QuestionBankClient(
            token=TOKEN,
            query_url="https://bank.example/query",
            session=session,
            scopes=["ai_exam"],
            mode="direct_first",
            retry_delay=0.0,
        )
        exam = AiFormalExamCtx(_DummyApi(), "course", "k1", "t1", "p1", question_bank=client)
        exam.zhidao_answerer = _CapturingAnswerer([11])
        exam.deepseek_answerer = _CapturingAnswerer([11])

        ids = exam._generate_answer(
            1,
            {"content": "2 + 2 = ?"},
            [{"id": 11, "content": "3"}, {"id": 12, "content": "4"}],
        )
        self.assertEqual(ids, [12])
        self.assertEqual(exam._last_ai_provider, "外部题库")
        self.assertEqual(exam.zhidao_answerer.prompts, [])
        self.assertEqual(exam.deepseek_answerer.prompts, [])

        fills = exam._generate_fill_answer({"content": "填空：真空中最快速度是____"})
        self.assertEqual(fills, ["光速"])
        self.assertEqual(exam._last_ai_provider, "外部题库")
        query_calls = [u for u in calls if u.endswith("/query")]
        self.assertEqual(len(query_calls), 2)


class PopupQuizBankTests(unittest.IsolatedAsyncioTestCase):
    async def test_popup_pick_option_direct_first_without_llm(self):
        fake_res = qb.QuestionBankResult(answer="自西向东", ai=False)

        with (
            patch("modules.llm.enabled", return_value=False),
            patch(
                "modules.llm.question_bank_conf",
                return_value={
                    "token": TOKEN,
                    "url": "https://bank.example/query",
                    "scopes": ["popup_quiz"],
                    "mode": "direct_first",
                },
            ),
            patch(
                "modules.quiz_llm._query_popup_bank",
                return_value=(0, fake_res),
            ),
        ):
            idx = await llm.pick_option("地球自转方向", ["自西向东", "自东向西"])
            self.assertEqual(idx, 0)

    async def test_popup_pick_option_assist_mode_injects_reference_into_llm(self):
        fake_res = qb.QuestionBankResult(answer="自西向东", ai=False)
        captured_prompts = []

        def fake_chat(prompt, json_mode=False):
            captured_prompts.append(prompt)
            return "自西向东"

        with (
            patch("modules.llm.enabled", return_value=True),
            patch("modules.llm.chat_sync", side_effect=fake_chat),
            patch(
                "modules.llm.question_bank_conf",
                return_value={
                    "token": TOKEN,
                    "url": "https://bank.example/query",
                    "scopes": ["popup_quiz"],
                    "mode": "assist",
                },
            ),
            patch(
                "modules.quiz_llm._query_popup_bank",
                return_value=(None, fake_res),
            ),
        ):
            idx = await llm.pick_option("地球自转方向", ["自西向东", "自东向西"])
            self.assertEqual(idx, 0)
            self.assertEqual(len(captured_prompts), 1)
            self.assertIn("【第三方题库参考】", captured_prompts[0])
            self.assertIn("自西向东", captured_prompts[0])


if __name__ == "__main__":
    unittest.main()