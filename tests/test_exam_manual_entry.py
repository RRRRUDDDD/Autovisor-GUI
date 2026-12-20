import json
import threading
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import Autovisor
from modules.answer_store import AiQuestionStore
from modules.stages import zhidao_assessment as za
from modules.zhidao_homework_api import extract_exam_questions
from modules.zhidao_exam_worker import ZhidaoExamWorker
from modules.zhs_api import CaptchaRequiredError


def _payload(*questions):
    return {
        "rt": {
            "examBase": {
                "workExamParts": [{"questionDtos": list(questions)}]
            }
        }
    }


def _question(eid="q1", content="1+1=?", options=((1, "1"), (2, "2"))):
    return {
        "eid": eid,
        "id": eid,
        "name": content,
        "questionType": {"id": 1},
        "questionOptions": [
            {"id": oid, "content": text} for oid, text in options
        ],
    }


def _ids(*values):
    return "```answer\n" + json.dumps([{"id": value} for value in values]) + "\n```"


class _QuietLogger:
    def __getattr__(self, _name):
        return lambda *args, **kwargs: None


class FakeExamApi:
    def __init__(
        self, lock=1, questions=None, answered_eids=(), save_response=None
    ):
        self.lock = lock
        self.questions = questions if questions is not None else [_question()]
        self.answered_eids = set(answered_eids)
        self.save_response = save_response
        self.do_calls = []
        self.saved = []
        self.submit_calls = []

    def get_save_answer_lock_result(self, **kwargs):
        return {"rt": {"state": self.lock}}

    def get_login_school_info(self):
        return {"rt": {"schoolId": "999"}}

    def get_stu_answer_info(self, **kwargs):
        ids = kwargs.get("question_ids") or []
        return {
            "rt": {
                eid: {"questionId": eid, "answer": "521018795"}
                for eid in ids
                if eid in self.answered_eids
            }
        }

    def do_exam(self, **kwargs):
        self.do_calls.append(kwargs)
        return _payload(*self.questions)

    def save_student_answer(self, **kwargs):
        self.saved.append(kwargs)
        if self.save_response is not None:
            return self.save_response
        return {"status": "200", "rt": {"statu": "1"}}

    def submit(self, **kwargs):
        self.submit_calls.append(kwargs)
        return {"rt": {"statu": "1"}}


class ExamWindowTests(unittest.TestCase):
    def test_open_exam_without_student_start_time_is_allowed(self):
        exam = {
            "startTime": "2026-12-16 00:00:00",
            "endDate": "2026-12-25 23:59:59",
            "studentStartTime": "",
        }
        ok, reason, start = za.resolve_exam_window(
            exam, now=datetime(2026, 12, 17, 12, 53, 30)
        )
        self.assertEqual((ok, reason, start), (True, "", "2026-12-16 00:00:00"))

    def test_future_and_expired_exams_are_skipped(self):
        future = {
            "startTime": "2099-12-01 00:00:00",
            "endDate": "2099-12-04 23:59:59",
        }
        ok, reason, _ = za.resolve_exam_window(
            future, now=datetime(2026, 12, 17, 12, 0, 0)
        )
        self.assertEqual((ok, reason), (False, "not_started"))
        expired = {
            "startTime": "2020-01-01 00:00:00",
            "endDate": "2020-01-02 23:59:59",
        }
        ok, reason, _ = za.resolve_exam_window(
            expired, now=datetime(2026, 12, 17, 12, 0, 0)
        )
        self.assertEqual((ok, reason), (False, "expired"))


class AllowLockedExamTests(unittest.TestCase):
    def test_allow_locked_exam_continues_when_enabled(self):
        api = FakeExamApi(lock=1)
        with (
            patch("modules.zhidao_exam_worker.logger", _QuietLogger()),
            tempfile.TemporaryDirectory() as tmp,
        ):
            root = Path(tmp)
            with AiQuestionStore(
                db_path=root / "bank.db", data_root=root, migrate=False
            ) as store:
                worker = ZhidaoExamWorker(
                    api,
                    allow_locked_exam=True,
                    course_id="C1",
                    recruit_id="R1",
                    store=store,
                    answerer=lambda _prompt: _ids(2),
                    auto_submit=True,
                    sleep=lambda _seconds: None,
                )
                stats = worker.run(
                    recruit_id="R1",
                    course_id="C1",
                    exam_id="E1",
                    student_exam_id="S1",
                    school_id="9",
                )
        self.assertFalse(stats["skipped"])
        self.assertEqual(stats["lock_state"], 1)
        self.assertEqual(stats["answered"], 1)
        self.assertTrue(stats["submitted"])
        self.assertTrue(stats["auto_submit"])
        self.assertEqual(len(api.do_calls), 1)
        self.assertEqual(len(api.submit_calls), 1)

    def test_resume_and_submit_counts_top_level_groups(self):
        parent = {
            "eid": "P1",
            "name": "<p>阅读材料</p>",
            "questionType": {"id": 9},
            "questionOptions": None,
            "questionChildrens": [
                _question(eid="C1", content="子题1"),
                _question(eid="C2", content="子题2"),
            ],
        }
        questions = [_question(eid="Q1"), _question(eid="Q2"), parent]
        api = FakeExamApi(lock=0, questions=questions, answered_eids={"Q1", "Q2", "C1"})
        with (
            patch("modules.zhidao_exam_worker.logger", _QuietLogger()),
            tempfile.TemporaryDirectory() as tmp,
        ):
            root = Path(tmp)
            with AiQuestionStore(
                db_path=root / "bank.db", data_root=root, migrate=False
            ) as store:
                worker = ZhidaoExamWorker(
                    api,
                    allow_locked_exam=True,
                    course_id="C1",
                    recruit_id="R1",
                    store=store,
                    answerer=lambda _prompt: _ids(2),
                    auto_submit=True,
                    sleep=lambda _seconds: None,
                )
                stats = worker.run(
                    recruit_id="R1",
                    course_id="C1",
                    exam_id="E1",
                    student_exam_id="S1",
                    school_id="9",
                )
        self.assertEqual(stats["resumed_answered"], 3)
        self.assertEqual(stats["answered"], 4)
        self.assertEqual(stats["groups_answered"], 3)
        self.assertTrue(stats["submitted"])
        self.assertEqual([s["eid"] for s in api.saved], ["C2"])
        self.assertEqual(api.submit_calls[0]["achieve_count"], 3)


class CompositeQuestionTests(unittest.TestCase):
    def test_extract_exam_questions_flattens_composite_children(self):
        payload = {
            "rt": {
                "examBase": {
                    "workExamParts": [
                        {
                            "questionDtos": [
                                {
                                    "eid": "P1",
                                    "name": "<p>阅读材料</p>",
                                    "questionType": {"id": 9},
                                    "questionOptions": None,
                                    "questionChildrens": [
                                        _question(eid="C1", content="<p>子题1</p>"),
                                        _question(eid="C2", content="<p>子题2</p>"),
                                    ],
                                }
                            ]
                        }
                    ]
                }
            }
        }
        questions = extract_exam_questions(payload)
        self.assertEqual([q["eid"] for q in questions], ["C1", "C2"])
        self.assertTrue(all("阅读材料" in q["content"] for q in questions))
        self.assertEqual({q["group_eid"] for q in questions}, {"P1"})


class ExamManualEntryTests(unittest.IsolatedAsyncioTestCase):
    def test_exam_url_helpers_distinguish_list_and_answering_pages(self):
        self.assertTrue(
            za._exam_page_is_answering(
                "https://onlineexamh5new.zhihuishu.com/stuExamWeb.html"
                "#/webExamList/doexamination/1/2/3/4/5/0"
            )
        )
        self.assertFalse(
            za._exam_page_is_list(
                "https://onlineexamh5new.zhihuishu.com/stuExamWeb.html"
                "#/webExamList/doexamination/1/2/3/4/5/0"
            )
        )
        self.assertTrue(
            za._exam_page_is_list(
                "https://onlineexamh5new.zhihuishu.com/stuExamWeb.html"
                "#/webExamList?recruitId=x"
            )
        )

    async def test_manual_verification_is_noop_for_mock_page(self):
        exam = {"examName": "测试考试", "examId": "E1"}
        result = await za._wait_for_exam_manual_verification(
            MagicMock(), exam, MagicMock(), MagicMock()
        )
        self.assertFalse(result)

    async def test_open_exam_list_page_bails_fast_when_no_visible_link(self):
        class FakePage:
            def __init__(self, url):
                self.url = url
                self.context = MagicMock()
                self.expect_called = False

                def _expect(**_kw):
                    self.expect_called = True
                    raise AssertionError("expect_page should not be entered when no visible link")

                self.context.expect_page = _expect

            async def evaluate(self, _expression, arg=None):
                return False

        page = FakePage("https://studyvideoh5.zhihuishu.com/stuStudy?recruitAndCourseId=x")
        logger = MagicMock()
        result = await za._open_exam_list_page(page, logger, "测试考试")
        self.assertIsNone(result)
        self.assertFalse(page.expect_called)
        logger.warn.assert_called()

    async def test_wait_manual_verification_exits_when_exam_page_closed(self):
        from playwright.async_api import Page

        exam_page = MagicMock(spec=Page)
        exam_page.url = "https://onlineexamh5new.zhihuishu.com/stuExamWeb.html#/webExamList"
        exam_page.is_closed.return_value = True
        exam_page.bring_to_front = AsyncMock()

        main_page = MagicMock(spec=Page)
        main_page.url = "https://studyvideoh5.zhihuishu.com/stuStudy"
        main_page.context = MagicMock()
        main_page.context.pages = [main_page, exam_page]

        with (
            patch.object(za, "_open_exam_list_page", new=AsyncMock(return_value=exam_page)),
            patch("modules.window_control.should_hide_window", return_value=False),
            patch("modules.window_control.is_window_hidden", return_value=False),
        ):
            ok = await za._wait_for_exam_manual_verification(
                main_page,
                {"examName": "期末考试", "examId": "E1", "studentExamId": "S1"},
                SimpleNamespace(enableHideWindow=False),
                MagicMock(),
            )
        self.assertFalse(ok)

    def test_exam_page_identity_matches_only_target_exam(self):
        page_url = (
            "https://onlineexamh5new.zhihuishu.com/stuExamWeb.html"
            "#/webExamList/doexamination/471062/ymQ719M2/exrgjZxy/1000007407/584"
        )
        target = {"examId": "exrgjZxy", "studentExamId": "ymQ719M2"}
        other = {"examId": "er4mONXy", "studentExamId": "yO4RB1Xk"}
        self.assertTrue(za._exam_page_matches_exam(page_url, target))
        self.assertFalse(za._exam_page_matches_exam(page_url, other))
        self.assertFalse(
            za._exam_page_matches_exam(
                page_url,
                {"examId": "exrgjZxy", "studentExamId": "OLD_ATTEMPT"},
            )
        )
        self.assertTrue(
            za._exam_page_matches_url(
                page_url,
                "https://exam.zhihuishu.com/webExamList/doexam/"
                "471062/ymQ719M2/exrgjZxy/1000007407/584/0",
            )
        )
        self.assertFalse(
            za._exam_page_matches_url(
                page_url,
                "https://exam.zhihuishu.com/webExamList/doexam/"
                "473172/yO4RB1Xk/er4mONXy/1000006248/584/0",
            )
        )


class AutoSubmitReportingTests(unittest.IsolatedAsyncioTestCase):
    async def _run_item(self, stats):
        bucket = {"found": 1, "done": 0, "skipped": 0, "failed": 0, "details": []}
        logger = MagicMock()
        logger.summarize_exception.return_value = "err"
        with patch.object(
            za, "_run_zhidao_with_captcha", new=AsyncMock(return_value=stats)
        ):
            await za._execute_assessment_item(
                page=MagicMock(),
                client=MagicMock(),
                config=MagicMock(),
                logger=logger,
                cancel_event=threading.Event(),
                summary_bucket=bucket,
                idx=1,
                total_count=1,
                item_kind="考试",
                event_name="知到考试",
                item_name="测试考试",
                item_url="https://example.test/exam",
                start_log="start",
                run_fn=AsyncMock(),
                check_locked=True,
                include_score=False,
            )
        return bucket

    async def test_exam_auto_submit_failure_counts_as_failed(self):
        bucket = await self._run_item(
            {
                "answered": 2,
                "submitted": False,
                "auto_submit": True,
                "needs_vision": False,
            }
        )
        self.assertEqual(bucket["failed"], 1)
        self.assertEqual(bucket["done"], 0)
        self.assertEqual(bucket["details"][0]["reason"], "auto_submit_failed")

    async def test_exam_manual_submit_mode_still_counts_as_done(self):
        bucket = await self._run_item(
            {
                "answered": 2,
                "submitted": False,
                "auto_submit": False,
                "needs_vision": False,
            }
        )
        self.assertEqual(bucket["done"], 1)
        self.assertEqual(bucket["failed"], 0)


class NotStartedExamStageTests(unittest.IsolatedAsyncioTestCase):
    async def test_unstarted_exam_without_verification_does_not_call_api(self):
        logger = MagicMock()
        page = MagicMock()
        page.context = MagicMock()
        client = MagicMock()
        client.session = MagicMock()
        exam_worker = MagicMock()
        exam_worker.scan.return_value = [
            {
                "studentExamId": "S1",
                "examId": "E1",
                "examName": "未开考考试",
                "courseId": "C1",
                "state": 1,
                "studentStartTime": "",
                "startTime": "2020-01-01 00:00:00",
                "endDate": "2099-12-31 23:59:59",
            }
        ]
        cfg = SimpleNamespace(
            enableHomeworkApi=False,
            enableFormalExamApi=True,
            enableAutoCaptcha=False,
            proxy="",
            reviewMode=False,
            homeworkThreshold=100,
            homeworkMaxRedo=3,
        )
        with (
            patch.object(
                za, "build_page_zhs_client", AsyncMock(return_value=client)
            ),
            patch.object(
                za,
                "resolve_zhidao_course_meta",
                return_value={
                    "recruitId": "R1",
                    "courseId": "C1",
                    "schoolId": "SCH1",
                    "courseName": "测试课程",
                },
            ),
            patch(
                "modules.zhidao_exam_worker.ZhidaoExamWorker",
                return_value=exam_worker,
            ),
            patch.object(
                Autovisor.quiz_page.llm, "conf", return_value={"auto_submit": True}
            ),
            patch.object(Autovisor.quiz_page.llm, "enabled", return_value=True),
            patch.object(
                za,
                "_wait_for_exam_manual_verification",
                new=AsyncMock(return_value=False),
            ),
        ):
            summary = await Autovisor.run_zhidao_assessment_stage(
                page,
                "https://studyvideoh5.zhihuishu.com/stuStudy?recruitAndCourseId=abc",
                {"kind": "course", "recruitAndCourseId": "abc"},
                cfg,
                logger,
            )
        self.assertEqual(summary["exam"]["found"], 1)
        self.assertEqual(summary["exam"]["failed"], 1)
        self.assertEqual(summary["exam"]["done"], 0)
        exam_worker.run.assert_not_called()


class ExamWorkerSafetyTests(unittest.TestCase):
    def _worker(self, api, **kwargs):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        store = AiQuestionStore(
            db_path=root / "bank.db", data_root=root, migrate=False
        )
        options = {
            "allow_locked_exam": True,
            "course_id": "C1",
            "recruit_id": "R1",
            "store": store,
            "answerer": lambda _prompt: _ids(2),
            "auto_submit": True,
            "sleep": lambda _seconds: None,
        }
        options.update(kwargs)
        return ZhidaoExamWorker(api, **options)

    def test_cancel_before_run_does_not_call_exam_api(self):
        cancel = threading.Event()
        cancel.set()
        api = FakeExamApi(lock=1)
        worker = self._worker(api, cancel_event=cancel)
        with patch("modules.zhidao_exam_worker.logger", _QuietLogger()):
            stats = worker.run(
                recruit_id="R1",
                course_id="C1",
                exam_id="E1",
                student_exam_id="S1",
                school_id="9",
            )
        self.assertEqual(stats["answered"], 0)
        self.assertFalse(stats["submitted"])
        self.assertEqual(api.do_calls, [])

    def test_cancel_answer_does_not_save_empty_answer(self):
        api = FakeExamApi(lock=0)
        worker = self._worker(api)
        worker._answer_question = lambda _q, _row: ([], "取消")
        with patch("modules.zhidao_exam_worker.logger", _QuietLogger()):
            stats = worker.run(
                recruit_id="R1",
                course_id="C1",
                exam_id="E1",
                student_exam_id="S1",
                school_id="9",
            )
        self.assertEqual(api.saved, [])
        self.assertEqual(api.submit_calls, [])
        self.assertEqual(stats["answered"], 0)

    def test_empty_answer_without_cancel_raises_failure(self):
        api = FakeExamApi(lock=0)
        worker = self._worker(api, auto_submit=False)
        worker._answer_question = lambda _q, _row: ([], "大模型")
        with (
            patch("modules.zhidao_exam_worker.logger", _QuietLogger()),
            self.assertRaises(RuntimeError),
        ):
            worker.run(
                recruit_id="R1",
                course_id="C1",
                exam_id="E1",
                student_exam_id="S1",
                school_id="9",
            )

    def test_load_answered_eids_ignores_non_dict_entries(self):
        api = FakeExamApi(lock=0)
        api.get_stu_answer_info = lambda **_kw: {
            "rt": {"q1": "unexpected_str", "q2": {"answer": "123"}}
        }
        worker = self._worker(api)
        with patch("modules.zhidao_exam_worker.logger", _QuietLogger()):
            eids = worker._load_answered_eids(
                recruit_id="R1",
                exam_id="E1",
                student_exam_id="S1",
                school_id="9",
                course_id="C1",
                questions=[{"eid": "q1"}, {"eid": "q2"}],
            )
        self.assertEqual(eids, {"q2"})

    def test_save_answer_reports_captcha_and_disabled_states(self):
        cases = [
            ({"status": "200", "rt": {"statu": "-10"}}, CaptchaRequiredError),
            ({"status": "200", "rt": {"statu": "-20"}}, RuntimeError),
            ({"status": "200", "rt": {"statu": "0"}}, RuntimeError),
            ({"status": "200", "rt": {}}, RuntimeError),
            ({"status": "200"}, RuntimeError),
            ({}, RuntimeError),
            ({"status": 1}, RuntimeError),
        ]
        for response, expected in cases:
            with self.subTest(response=response):
                api = FakeExamApi(lock=0, save_response=response)
                worker = self._worker(api)
                with (
                    patch("modules.zhidao_exam_worker.logger", _QuietLogger()),
                    self.assertRaises(expected),
                ):
                    worker._save_answer(
                        question={
                            "eid": "Q1",
                            "type": 1,
                            "options": [
                                {"id": "1", "content": "A"},
                                {"id": "2", "content": "B"},
                            ],
                        },
                        values=["2"],
                        recruit_id="R1",
                        course_id="C1",
                        homework_id="E1",
                        stu_exam_id="S1",
                        exam_id="E1",
                        school_id="9",
                    )


class ExamTaskAttentionTests(unittest.TestCase):
    def test_exam_failure_event_sets_attention(self):
        from backend_server import TaskManager

        with tempfile.TemporaryDirectory() as tmp:
            mgr = TaskManager(tmp)
            try:
                with mgr._lock:
                    mgr._state["status"] = "running"
                mgr.on_logger_event(
                    "event",
                    {
                        "name": "知到考试",
                        "fields": {
                            "状态": "失败",
                            "名称": "测试考试",
                            "原因": "自动交卷失败",
                        },
                    },
                )
                snap = mgr.snapshot()
            finally:
                mgr.shutdown()
        self.assertIn("知到考试失败", snap["needsAttention"])
        self.assertIn("自动交卷失败", snap["needsAttention"])
        self.assertTrue(snap["criticalFailure"])
        self.assertIn("自动交卷失败", snap["criticalFailureReason"])

    def test_homework_failure_does_not_set_critical_failure(self):
        from backend_server import TaskManager

        with tempfile.TemporaryDirectory() as tmp:
            mgr = TaskManager(tmp)
            try:
                with mgr._lock:
                    mgr._state["status"] = "running"
                mgr.on_logger_event(
                    "event",
                    {
                        "name": "知到作业",
                        "fields": {
                            "状态": "失败",
                            "名称": "测试作业",
                            "原因": "vision_failed",
                        },
                    },
                )
                snap = mgr.snapshot()
            finally:
                mgr.shutdown()
        self.assertFalse(snap["criticalFailure"])
        self.assertEqual(snap["criticalFailureReason"], "")

    def test_subsequent_events_do_not_clear_critical_failure(self):
        from backend_server import TaskManager

        with tempfile.TemporaryDirectory() as tmp:
            mgr = TaskManager(tmp)
            try:
                with mgr._lock:
                    mgr._state["status"] = "running"
                mgr.on_logger_event(
                    "event",
                    {
                        "name": "知到考试",
                        "fields": {
                            "状态": "失败",
                            "名称": "期末考试",
                            "原因": "未完成考试验证",
                        },
                    },
                )
                mgr.on_logger_event(
                    "context",
                    {"fields": {"课时名称": "下一门课的第一节"}},
                )
                mgr.on_logger_event(
                    "event",
                    {"name": "恢复播放", "fields": {}},
                )
                snap = mgr.snapshot()
            finally:
                mgr.shutdown()
        self.assertTrue(snap["criticalFailure"])
        self.assertIn("未完成考试验证", snap["criticalFailureReason"])

    def test_plain_manual_attention_is_not_a_critical_failure(self):
        from backend_server import TaskManager

        with tempfile.TemporaryDirectory() as tmp:
            mgr = TaskManager(tmp)
            try:
                with mgr._lock:
                    mgr._state["status"] = "running"
                mgr.on_logger_event(
                    "event",
                    {
                        "name": "人工介入",
                        "fields": {"状态": "需要", "原因": "作业接口触发人机验证"},
                    },
                )
                snap = mgr.snapshot()
            finally:
                mgr.shutdown()
        self.assertIn("作业接口触发人机验证", snap["needsAttention"])
        self.assertFalse(snap["criticalFailure"])
        self.assertEqual(snap["criticalFailureReason"], "")


if __name__ == "__main__":
    unittest.main()
