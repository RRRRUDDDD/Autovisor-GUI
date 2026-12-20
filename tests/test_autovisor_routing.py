import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import ANY, AsyncMock, MagicMock, patch

import Autovisor
from modules.stages import ai_smart_stage, zhidao_assessment
from modules.url_router import (
    KIND_EXAM,
    KIND_HIKE_EXAM,
    KIND_HIKE_HOMEWORK,
    KIND_HIKE_HOMEWORK_LIST,
    KIND_HOMEWORK,
    KIND_KNOWLEDGE_STUDY,
    KIND_LEARN_PAGE,
    KIND_TEST_DETAIL,
    parse_url,
)

HOMEWORK_URL = "https://exam.zhihuishu.com/webExamList/dohomework/R1/S1/E1/C1/SCH1"
EXAM_URL = "https://exam.zhihuishu.com/webExamList/doexam/R1/S1/E1/C1/0"
HIKE_HOMEWORK_URL = (
    "https://hiexam.zhihuishu.com/atHomeworkExam/stu/homeworkQ/"
    "exerciseList/3931467/exerciseList/6/6/11528980?formFlag=1"
)
HIKE_EXAM_URL = (
    "https://hiexam.zhihuishu.com/atHomeworkExam/stu/examQ/"
    "examexercise/4093623/examexercise/6/6/11528980?formFlag=1"
)
HIKE_HOMEWORK_LIST_URL = (
    "https://wenda.zhihuishu.com/stu/courseInfo/homeworkExam/?courseId=11528980"
)
HIKE_COURSE_URL = (
    "https://hike.zhihuishu.com/aidedteaching/sourceLearning/sourceLearning"
    "?courseId=11528980&fileId=35338435"
)
TEST_DETAIL_URL = "https://ai-smart-course-student-pro.zhihuishu.com/testDetail/100/200/300/400"
LEARN_PAGE_URL = "https://ai-smart-course-student-pro.zhihuishu.com/learnPage/100/200/300"
KNOWLEDGE_URL = "https://ai-smart-course-student-pro.zhihuishu.com/knowledgeStudy/100/200"
CATALOG_URL = "https://studyvideoh5.zhihuishu.com/stuStudy?recruitAndCourseId=abc"


def _config(**overrides):
    values = {
        "reviewMode": False,
        "quizOnlyMode": False,
        "enableExamApi": True,
        "enableFormalExamApi": True,
        "enablePptReference": True,
        "masteryTarget": 80,
        "limitMaxTime": 0,
        "proxy": "",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class CourseRouteTests(unittest.TestCase):
    def test_direct_task_links_are_not_sent_to_catalog(self):
        cases = {
            HOMEWORK_URL: KIND_HOMEWORK,
            EXAM_URL: KIND_EXAM,
            HIKE_HOMEWORK_URL: KIND_HIKE_HOMEWORK,
            HIKE_EXAM_URL: KIND_HIKE_EXAM,
            HIKE_HOMEWORK_LIST_URL: KIND_HIKE_HOMEWORK_LIST,
            TEST_DETAIL_URL: KIND_TEST_DETAIL,
            LEARN_PAGE_URL: KIND_LEARN_PAGE,
        }
        for url, kind in cases.items():
            parsed = parse_url(url)
            self.assertEqual(parsed.get("kind"), kind)
            self.assertEqual(Autovisor.course_route(parsed, url), "task")

    def test_knowledge_study_and_ai_smart_host_use_ai_smart_flow(self):
        parsed = parse_url(KNOWLEDGE_URL)
        self.assertEqual(parsed.get("kind"), KIND_KNOWLEDGE_STUDY)
        self.assertEqual(
            Autovisor.course_route(parsed, KNOWLEDGE_URL), "ai_smart"
        )
        self.assertEqual(
            Autovisor.course_route({}, "https://ai-smart-course-student-pro.zhihuishu.com/home"),
            "ai_smart",
        )

    def test_catalog_url_stays_on_catalog_flow(self):
        self.assertEqual(
            Autovisor.course_route(parse_url(CATALOG_URL), CATALOG_URL),
            "catalog",
        )


class TaskUrlDispatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_homework_and_exam_urls_use_homework_handler(self):
        logger = MagicMock()
        for url, kind in ((HOMEWORK_URL, KIND_HOMEWORK), (EXAM_URL, KIND_EXAM)):
            parsed = parse_url(url)
            assert parsed.get("kind") == kind
            handler = AsyncMock(return_value={"answered": 3, "submitted": True})
            formal = AsyncMock()
            learn = AsyncMock()
            with (
                patch.object(ai_smart_stage.homework, "auto_answer_homework", handler),
                patch.object(ai_smart_stage, "run_formal_exam_route", formal),
                patch.object(ai_smart_stage, "run_learn_page_route", learn),
            ):
                stats = await Autovisor.run_task_url(
                    None, url, parsed, _config(), logger, None
                )
            handler.assert_awaited_once()
            formal.assert_not_awaited()
            learn.assert_not_awaited()
            self.assertEqual(stats["answered"], 3)
            logger.event.assert_any_call(
                "任务链接", 类型=kind, 作答=3, 已交卷=True
            )

    async def test_hike_homework_and_exam_urls_use_hike_handler(self):
        logger = MagicMock()
        for url, kind in ((HIKE_HOMEWORK_URL, KIND_HIKE_HOMEWORK), (HIKE_EXAM_URL, KIND_HIKE_EXAM)):
            parsed = parse_url(url)
            assert parsed.get("kind") == kind
            hike_handler = AsyncMock(return_value={"answered": 4, "submitted": False})
            homework_handler = AsyncMock()
            formal = AsyncMock()
            learn = AsyncMock()
            with (
                patch.object(ai_smart_stage.homework, "auto_answer_hike_homework", hike_handler),
                patch.object(ai_smart_stage.homework, "auto_answer_homework", homework_handler),
                patch.object(ai_smart_stage, "run_formal_exam_route", formal),
                patch.object(ai_smart_stage, "run_learn_page_route", learn),
            ):
                stats = await Autovisor.run_task_url(
                    None, url, parsed, _config(), logger, None
                )
            hike_handler.assert_awaited_once()
            homework_handler.assert_not_awaited()
            formal.assert_not_awaited()
            learn.assert_not_awaited()
            self.assertEqual(stats["answered"], 4)
            logger.event.assert_any_call(
                "任务链接", 类型=kind, 作答=4, 已交卷=False
            )

    async def test_hike_homework_list_url_routes_to_hike_assessment_stage(self):
        logger = MagicMock()
        parsed = parse_url(HIKE_HOMEWORK_LIST_URL)
        self.assertEqual(parsed.get("kind"), KIND_HIKE_HOMEWORK_LIST)
        hike_stage = AsyncMock(
            return_value={
                "course_id": "11528980",
                "homework": {"found": 2, "done": 2, "skipped": 0, "failed": 0, "details": []},
            }
        )
        with patch.object(ai_smart_stage, "run_hike_assessment_stage", hike_stage):
            summary = await Autovisor.run_task_url(
                None, HIKE_HOMEWORK_LIST_URL, parsed, _config(), logger, None
            )
        hike_stage.assert_awaited_once()
        self.assertEqual(summary["homework"]["done"], 2)
        logger.event.assert_any_call(
            "任务链接", 类型=KIND_HIKE_HOMEWORK_LIST, 发现=2, 完成=2, 失败=0
        )

    async def test_test_detail_routes_to_formal_exam(self):
        parsed = parse_url(TEST_DETAIL_URL)
        formal = AsyncMock(return_value={"success": True})
        homework_handler = AsyncMock()
        with (
            patch.object(ai_smart_stage, "run_formal_exam_route", formal),
            patch.object(ai_smart_stage.homework, "auto_answer_homework", homework_handler),
        ):
            await Autovisor.run_task_url(
                None, TEST_DETAIL_URL, parsed, _config(), MagicMock(), None
            )
        formal.assert_awaited_once()
        homework_handler.assert_not_awaited()

    async def test_learn_page_routes_to_single_node_flow(self):
        parsed = parse_url(LEARN_PAGE_URL)
        learn = AsyncMock(return_value={})
        formal = AsyncMock()
        with (
            patch.object(ai_smart_stage, "run_learn_page_route", learn),
            patch.object(ai_smart_stage, "run_formal_exam_route", formal),
        ):
            await Autovisor.run_task_url(
                None, LEARN_PAGE_URL, parsed, _config(), MagicMock(), None
            )
        learn.assert_awaited_once()
        formal.assert_not_awaited()


class LearnPageRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_completes_resources_then_runs_single_node_exam(self):
        parsed = parse_url(LEARN_PAGE_URL)
        resource = AsyncMock(
            return_value={"ok": True, "done": 2, "skipped": 0, "failed": 0}
        )
        runner = MagicMock()
        runner.run.return_value = {"done": ["200"], "skipped": [], "failed": []}
        with (
            patch.object(ai_smart_stage, "complete_resources_for_node", resource),
            patch.object(
                ai_smart_stage, "build_page_exam_api", AsyncMock(return_value=object())
            ),
            patch.object(ai_smart_stage, "ExamRunner", return_value=runner) as runner_cls,
            patch.object(ai_smart_stage, "build_learn_url", return_value="https://learn"),
        ):
            summary = await Autovisor.run_learn_page_route(
                MagicMock(), parsed, _config(), MagicMock(), asyncio.Event()
            )
        resource.assert_awaited_once()
        runner_cls.assert_called_once()
        self.assertEqual(runner_cls.call_args[0][:2], ("100", "300"))
        nodes = runner.run.call_args[0][0]
        self.assertEqual(nodes, [{"nodeUid": "200", "name": "知识点 200"}])
        self.assertEqual(summary["done"], ["200"])

    async def test_missing_node_uid_skips_without_side_effects(self):
        parsed = parse_url("https://ai-smart-course-student-pro.zhihuishu.com/learnPage?courseId=1&classId=2")
        with (
            patch.object(ai_smart_stage, "complete_resources_for_node", AsyncMock()) as resource,
            patch.object(ai_smart_stage, "ExamRunner") as runner,
        ):
            summary = await Autovisor.run_learn_page_route(
                MagicMock(), parsed, _config(), MagicMock(), asyncio.Event()
            )
        self.assertEqual(summary, {})
        resource.assert_not_awaited()
        runner.assert_not_called()


class FormalExamRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_test_detail_parameters_are_forwarded_to_ctx(self):
        parsed = parse_url(TEST_DETAIL_URL)
        api = object()
        ctx = MagicMock()
        ctx.start.return_value = (True, 5, 5)
        with (
            patch.object(
                ai_smart_stage, "build_page_exam_api", AsyncMock(return_value=api)
            ),
            patch.object(ai_smart_stage, "AiFormalExamCtx") as ctx_cls,
            patch.object(
                ai_smart_stage.quiz_page.llm, "conf", return_value={"auto_submit": True}
            ),
        ):
            ctx_cls.from_task.return_value = ctx
            stats = await Autovisor.run_formal_exam_route(
                MagicMock(), parsed, _config(), MagicMock()
            )
        task = ctx_cls.from_task.call_args[0][1]
        self.assertEqual(
            task,
            {
                "courseId": "100",
                "classId": "200",
                "examTestId": "300",
                "examPaperId": "400",
            },
        )
        ctx_cls.from_task.assert_called_once_with(
            api, task, auto_submit=True, cancel_event=ANY
        )
        self.assertEqual(stats, {"success": True, "answered": 5, "total": 5})

    async def test_test_detail_auto_submit_false_saved_all_succeeds(self):
        parsed = parse_url(TEST_DETAIL_URL)
        api = object()
        ctx = MagicMock()
        ctx._failed_saves = 0
        ctx.start.return_value = (False, 4, 4)
        with (
            patch.object(
                ai_smart_stage, "build_page_exam_api", AsyncMock(return_value=api)
            ),
            patch.object(ai_smart_stage, "AiFormalExamCtx") as ctx_cls,
            patch.object(
                ai_smart_stage.quiz_page.llm, "conf", return_value={"auto_submit": False}
            ),
        ):
            ctx_cls.from_task.return_value = ctx
            stats = await Autovisor.run_formal_exam_route(
                MagicMock(), parsed, _config(), MagicMock()
            )
        self.assertEqual(stats, {"success": True, "answered": 4, "total": 4})

    def test_formal_task_scan_executes_each_task_with_auto_submit(self):
        api = object()
        probe = MagicMock()
        probe.scan_pending_tasks.return_value = [
            {"examTestId": "E1", "classId": "C2"},
            {"examTestId": "E2", "courseId": "C1"},
        ]
        ctx = MagicMock()
        ctx.start.return_value = (True, 2, 2)
        logger = MagicMock()
        with patch.object(
            Autovisor.AiFormalExamCtx,
            "from_task",
            side_effect=[probe, ctx, ctx],
        ) as factory:
            summary = Autovisor.run_formal_exam_tasks(
                api, "C1", "C9", True, logger
            )
        self.assertEqual(
            summary["found"], 2
        )
        self.assertEqual(summary["done"], 2)
        self.assertEqual(summary["failed"], 0)
        calls = factory.call_args_list
        self.assertEqual(calls[0][0][1], {"courseId": "C1", "classId": "C9"})
        self.assertEqual(calls[1][0][1]["classId"], "C2")
        self.assertEqual(calls[2][0][1]["courseId"], "C1")
        self.assertEqual(calls[1][1]["auto_submit"], True)
        self.assertEqual(ctx.start.call_count, 2)
        self.assertEqual(ctx.start.call_args[1], {"submit": True})

    def test_formal_task_failure_is_counted_without_aborting(self):
        api = object()
        probe = MagicMock()
        probe.scan_pending_tasks.return_value = [{"examTestId": "E1"}]
        boom = MagicMock()
        boom.start.side_effect = RuntimeError("no paper")
        logger = MagicMock()
        with patch.object(
            Autovisor.AiFormalExamCtx,
            "from_task",
            side_effect=[probe, boom],
        ):
            summary = Autovisor.run_formal_exam_tasks(
                api, "C1", "", False, logger
            )
        self.assertEqual(summary["found"], 1)
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["done"], 0)
        logger.log_exception.assert_called_once()

    def test_auto_submit_false_saved_all_counts_as_done_not_failed(self):
        api = object()
        probe = MagicMock()
        probe.scan_pending_tasks.return_value = [{"examTestId": "E1", "taskName": "单元测试"}]
        ctx = MagicMock()
        ctx._failed_saves = 0
        ctx.start.return_value = (False, 5, 5)
        logger = MagicMock()
        with patch.object(
            Autovisor.AiFormalExamCtx,
            "from_task",
            side_effect=[probe, ctx],
        ):
            summary = Autovisor.run_formal_exam_tasks(
                api, "C1", "CL1", False, logger
            )
        self.assertEqual(summary["found"], 1)
        self.assertEqual(summary["done"], 1)
        self.assertEqual(summary["submitted"], 0)
        self.assertEqual(summary["failed"], 0)
        self.assertTrue(summary["details"][0]["ok"])
        self.assertFalse(summary["details"][0]["submitted"])

    def test_auto_submit_false_with_failed_saves_counts_as_failed(self):
        api = object()
        probe = MagicMock()
        probe.scan_pending_tasks.return_value = [{"examTestId": "E1"}]
        ctx = MagicMock()
        ctx._failed_saves = 2
        ctx.start.return_value = (False, 3, 5)
        logger = MagicMock()
        with patch.object(
            Autovisor.AiFormalExamCtx,
            "from_task",
            side_effect=[probe, ctx],
        ):
            summary = Autovisor.run_formal_exam_tasks(
                api, "C1", "CL1", False, logger
            )
        self.assertEqual(summary["done"], 0)
        self.assertEqual(summary["failed"], 1)
        self.assertFalse(summary["details"][0]["ok"])

    async def test_formal_exam_runs_when_exam_api_disabled(self):
        api = object()
        logger = MagicMock()
        formal_result = {"found": 1, "done": 1, "submitted": 0, "failed": 0, "details": []}
        with (
            patch.object(ai_smart_stage, "enumerate_nodes", AsyncMock()) as enum_nodes,
            patch.object(ai_smart_stage, "ExamRunner") as runner_cls,
            patch.object(ai_smart_stage, "build_page_exam_api", AsyncMock(return_value=api)) as build_api,
            patch.object(ai_smart_stage, "run_formal_exam_tasks", return_value=formal_result) as run_formal,
            patch.object(ai_smart_stage.quiz_page.llm, "conf", return_value={"auto_submit": False}),
        ):
            summary = await Autovisor.run_exam_stage(
                MagicMock(),
                KNOWLEDGE_URL,
                _config(enableExamApi=False, enableFormalExamApi=True),
                logger,
            )
        enum_nodes.assert_not_awaited()
        runner_cls.assert_not_called()
        build_api.assert_awaited_once()
        run_formal.assert_called_once_with(
            api, "100", "200", False, logger, cancel_event=ANY
        )
        self.assertEqual(summary["formal_exams"], formal_result)

    async def test_formal_exam_runs_when_nodes_are_empty(self):
        api = object()
        logger = MagicMock()
        formal_result = {"found": 1, "done": 1, "submitted": 1, "failed": 0, "details": []}
        with (
            patch.object(
                ai_smart_stage,
                "enumerate_nodes",
                AsyncMock(return_value={"courseId": "100", "classId": "200", "nodes": []}),
            ) as enum_nodes,
            patch.object(ai_smart_stage, "ExamRunner") as runner_cls,
            patch.object(ai_smart_stage, "build_page_exam_api", AsyncMock(return_value=api)) as build_api,
            patch.object(ai_smart_stage, "run_formal_exam_tasks", return_value=formal_result) as run_formal,
            patch.object(ai_smart_stage.quiz_page.llm, "conf", return_value={"auto_submit": True}),
        ):
            summary = await Autovisor.run_exam_stage(
                MagicMock(),
                KNOWLEDGE_URL,
                _config(enableExamApi=True, enableFormalExamApi=True),
                logger,
            )
        enum_nodes.assert_awaited_once()
        runner_cls.assert_not_called()
        build_api.assert_awaited_once()
        run_formal.assert_called_once_with(
            api, "100", "200", True, logger, cancel_event=ANY
        )
        self.assertEqual(summary["formal_exams"], formal_result)


class ZhidaoSharedCourseAssessmentTests(unittest.IsolatedAsyncioTestCase):
    def test_resolve_zhidao_course_meta_falls_back_to_school_info(self):
        client = MagicMock()
        with (
            patch(
                "modules.zhidao_homework_api.ZhidaoHomeworkApi.query_course",
                return_value={
                    "code": 0,
                    "data": {
                        "recruitId": 458533,
                        "courseInfo": {"courseId": 1000013343, "name": "大学物理"},
                    },
                },
            ),
            patch(
                "modules.zhidao_exam_api.ZhidaoExamApi.get_login_school_info",
                return_value={"status": "200", "rt": {"schoolId": 1847}},
            ),
        ):
            meta = Autovisor.resolve_zhidao_course_meta(client, "abc")
        self.assertEqual(meta["recruitId"], "458533")
        self.assertEqual(meta["courseId"], "1000013343")
        self.assertEqual(meta["schoolId"], "1847")
        self.assertEqual(meta["courseName"], "大学物理")

    async def test_assessment_stage_runs_pending_homework_vision_fallback_and_skips_unstarted_exam(
        self,
    ):
        logger = MagicMock()
        page = MagicMock()
        page.goto = AsyncMock()
        page.wait_for_timeout = AsyncMock()
        page.context = MagicMock()
        page.context.cookies = AsyncMock(return_value=[])
        client = MagicMock()
        client.session = MagicMock()

        hw_worker = MagicMock()
        hw_worker.scan.side_effect = [
            [
                {
                    "studentExamId": "S1",
                    "examId": "E1",
                    "examName": "第一章单元测试",
                    "courseId": "1000013343",
                    "startTime": "2020-01-01 00:00:00",
                    "endDate": "2099-12-31 23:59:59",
                },
                {
                    "studentExamId": "S2",
                    "examId": "E2",
                    "examName": "第二章图片题作业",
                    "courseId": "1000013343",
                    "startTime": "2020-01-01 00:00:00",
                    "endDate": "2099-12-31 23:59:59",
                },
            ],
            [
                {
                    "studentExamId": "S3",
                    "examId": "E3",
                    "examName": "已提交低分作业",
                    "courseId": "1000013343",
                    "score": 10,
                    "totalScore": "20",
                    "isMarking": 0,
                    "backNum": 3,
                    "startTime": "2020-01-01 00:00:00",
                    "endDate": "2099-12-31 23:59:59",
                },
            ],
        ]
        hw_worker.run.side_effect = [
            {"answered": 10, "submitted": True, "score": 20.0, "needs_vision": False},
            {"answered": 4, "submitted": False, "score": None, "needs_vision": True},
            {"answered": 8, "submitted": True, "score": 20.0, "needs_vision": False},
        ]

        exam_worker = MagicMock()
        exam_worker.scan.return_value = [
            {
                "studentExamId": "EX0",
                "examId": "E_FUTURE",
                "examName": "教程考试",
                "courseId": "1000013343",
                "state": 1,
                "progressType": 2,
                "studentStartTime": "",
                "startTime": "2099-12-01 00:00:00",
                "endDate": "2099-12-04 23:59:59",
            },
            {
                "studentExamId": "EX1",
                "examId": "E_LIVE",
                "examName": "进行中考试",
                "courseId": "1000013343",
                "state": 1,
                "studentStartTime": "2026-11-24 08:00:00",
                "endDate": "2099-12-04 23:59:59",
            },
        ]
        exam_worker.run.return_value = {
            "answered": 5,
            "submitted": True,
            "skipped": False,
            "needs_vision": False,
        }

        vision_handler = AsyncMock(return_value={"ok": 2, "fill": 0, "fail": 0})
        cfg = _config(
            enableHomeworkApi=True,
            enableFormalExamApi=True,
            homeworkThreshold=100,
            homeworkMaxRedo=3,
        )
        with (
            patch.object(zhidao_assessment, "build_page_zhs_client", AsyncMock(return_value=client)),
            patch.object(
                zhidao_assessment,
                "resolve_zhidao_course_meta",
                return_value={
                    "recruitId": "458533",
                    "courseId": "1000013343",
                    "schoolId": "1847",
                    "courseName": "大学物理思维导引（下）",
                },
            ),
            patch("modules.zhidao_homework_worker.ZhidaoHomeworkWorker", return_value=hw_worker),
            patch("modules.zhidao_exam_worker.ZhidaoExamWorker", return_value=exam_worker),
            patch.object(Autovisor.quiz_page.llm, "conf", return_value={"auto_submit": True}),
            patch.object(Autovisor.quiz_page.llm, "enabled", return_value=True),
            patch.object(Autovisor.quiz_page.llm, "vision_enabled", return_value=True),
            patch.object(Autovisor.homework, "auto_answer_homework", vision_handler),
        ):
            summary = await Autovisor.run_zhidao_assessment_stage(
                page,
                CATALOG_URL,
                {"kind": "course", "recruitAndCourseId": "abc"},
                cfg,
                logger,
            )

        self.assertEqual(summary["homework"]["found"], 3)
        self.assertEqual(summary["homework"]["done"], 3)
        self.assertEqual(summary["homework"]["failed"], 0)
        self.assertEqual(hw_worker.run.call_count, 3)
        # 图片题作业应打开直达页并跳过 API 直接走视觉模型（API 已作答纯文本题时透传 api_answered_text=True）
        vision_handler.assert_awaited_once_with(
            page, config=cfg, skip_api=True, api_answered_text=True
        )
        page.goto.assert_awaited_once()
        self.assertIn("/dohomework/458533/S2/E2/1000013343/1847/0", page.goto.await_args.args[0])

        # 未开考的 progressType=2 考试应跳过，只接管进行中的考试
        self.assertEqual(summary["exam"]["found"], 2)
        self.assertEqual(summary["exam"]["skipped"], 1)
        self.assertEqual(summary["exam"]["done"], 1)
        exam_worker.run.assert_called_once()
        self.assertEqual(exam_worker.run.call_args.kwargs["exam_id"], "E_LIVE")
        self.assertEqual(exam_worker.run.call_args.kwargs["recruit_id"], "458533")

    async def test_vision_fallback_reloads_on_same_document_hash_navigation(self):
        logger = MagicMock()
        page = MagicMock()
        page.url = (
            "https://onlineexamh5new.zhihuishu.com/stuExamWeb.html"
            "#/webExamList/dohomework/458533/S1/E1/1000013343/1847/0"
        )
        page.goto = AsyncMock()
        page.reload = AsyncMock()
        page.wait_for_timeout = AsyncMock()
        vision_handler = AsyncMock(return_value={"ok": 10, "fill": 0, "fail": 0})
        cfg = _config()

        target_url = (
            "https://onlineexamh5new.zhihuishu.com/stuExamWeb.html"
            "#/webExamList/dohomework/458533/S2/E2/1000013343/1847/0"
        )
        with (
            patch.object(Autovisor.quiz_page.llm, "vision_enabled", return_value=True),
            patch.object(Autovisor.homework, "auto_answer_homework", vision_handler),
        ):
            res = await Autovisor._run_vision_fallback_on_url(
                page, target_url, cfg, logger, label="第二章单元测试"
            )

        self.assertEqual(res, {"ok": 10, "fill": 0, "fail": 0})
        page.goto.assert_awaited_once_with(
            target_url, wait_until="domcontentloaded", timeout=30000
        )
        page.reload.assert_awaited_once_with(
            wait_until="domcontentloaded", timeout=30000
        )
        vision_handler.assert_awaited_once_with(
            page, config=cfg, skip_api=True, api_answered_text=False
        )

    async def test_assessment_stage_does_not_scan_flag_2_when_auto_submit_false(self):
        logger = MagicMock()
        page = MagicMock()
        client = MagicMock()
        client.session = MagicMock()
        hw_worker = MagicMock()
        hw_worker.scan.return_value = []
        cfg = _config(enableHomeworkApi=True, enableFormalExamApi=False)
        with (
            patch.object(zhidao_assessment, "build_page_zhs_client", AsyncMock(return_value=client)),
            patch.object(
                zhidao_assessment,
                "resolve_zhidao_course_meta",
                return_value={"recruitId": "R1", "courseId": "C1", "schoolId": "S1"},
            ),
            patch("modules.zhidao_homework_worker.ZhidaoHomeworkWorker", return_value=hw_worker),
            patch.object(Autovisor.quiz_page.llm, "conf", return_value={"auto_submit": False}),
            patch.object(Autovisor.quiz_page.llm, "enabled", return_value=True),
        ):
            summary = await Autovisor.run_zhidao_assessment_stage(
                page,
                CATALOG_URL,
                {"kind": "course", "recruitAndCourseId": "abc"},
                cfg,
                logger,
            )
        # auto_submit=False 时不扫描 flag=2，避免重置已提交作业后未重交
        hw_worker.scan.assert_called_once_with(1, recruit_id="R1", course_id="C1")
        self.assertEqual(summary["homework"]["found"], 0)

    async def test_assessment_stage_retries_once_after_captcha(self):
        from modules.zhs_api import CaptchaRequiredError

        logger = MagicMock()
        page = MagicMock()
        page.goto = AsyncMock()
        page.context = MagicMock()
        page.context.cookies = AsyncMock(
            return_value=[
                {
                    "name": "CASLOGC",
                    "value": "v2",
                    "domain": ".zhihuishu.com",
                    "path": "/",
                    "expires": 1893456000,
                    "secure": True,
                    "httpOnly": True,
                }
            ]
        )
        client = MagicMock()
        client.session = MagicMock()

        hw_worker = MagicMock()
        hw_worker.scan.return_value = [
            {
                "studentExamId": "S1",
                "examId": "E1",
                "examName": "第一章单元测试",
                "courseId": "C1",
            }
        ]
        hw_worker.run.side_effect = [
            CaptchaRequiredError("需要滑块"),
            {"answered": 3, "submitted": False, "score": None, "needs_vision": False},
        ]
        settle = AsyncMock(return_value=True)
        cfg = _config(enableHomeworkApi=True, enableFormalExamApi=False)
        with (
            patch.object(zhidao_assessment, "build_page_zhs_client", AsyncMock(return_value=client)),
            patch.object(
                zhidao_assessment,
                "resolve_zhidao_course_meta",
                return_value={"recruitId": "R1", "courseId": "C1", "schoolId": "SCH"},
            ),
            patch("modules.zhidao_homework_worker.ZhidaoHomeworkWorker", return_value=hw_worker),
            patch.object(Autovisor.quiz_page.llm, "conf", return_value={"auto_submit": False}),
            patch.object(Autovisor.quiz_page.llm, "enabled", return_value=True),
            patch.object(Autovisor.homework, "_settle_captcha", settle),
        ):
            summary = await Autovisor.run_zhidao_assessment_stage(
                page,
                CATALOG_URL,
                {"kind": "course", "recruitAndCourseId": "abc"},
                cfg,
                logger,
            )
        settle.assert_awaited_once_with(page, cfg)
        client.session.cookies.set.assert_called_with(
            "CASLOGC",
            "v2",
            secure=True,
            rest={"HttpOnly": None},
            domain=".zhihuishu.com",
            path="/",
            expires=1893456000,
        )
        client.reset_exam_sso.assert_called_once()
        self.assertEqual(summary["homework"]["done"], 1)
        self.assertEqual(hw_worker.run.call_count, 2)

    async def test_assessment_stage_merges_vision_submitted_and_counts_vision_failures(self):
        logger = MagicMock()
        page = MagicMock()
        page.url = CATALOG_URL
        page.goto = AsyncMock()
        page.reload = AsyncMock()
        page.wait_for_timeout = AsyncMock()
        client = MagicMock()
        client.session = MagicMock()

        hw_worker = MagicMock()
        hw_worker.scan.side_effect = [
            [
                {"studentExamId": "S1", "examId": "E1", "examName": "图文提交作业", "courseId": "C1"},
                {"studentExamId": "S2", "examId": "E2", "examName": "全失败图片作业", "courseId": "C1"},
            ],
            [],
        ]
        hw_worker.run.side_effect = [
            {"answered": 1, "submitted": False, "score": None, "needs_vision": True},
            {"answered": 0, "submitted": False, "score": None, "needs_vision": True},
        ]

        exam_worker = MagicMock()
        exam_worker.scan.return_value = [
            {
                "studentExamId": "ES1",
                "examId": "EE1",
                "examName": "图文期末考",
                "courseId": "C1",
                "studentStartTime": "2026-11-24 08:00:00",
            },
            {
                "studentExamId": "ES2",
                "examId": "EE2",
                "examName": "全失败期末考",
                "courseId": "C1",
                "studentStartTime": "2026-11-24 08:00:00",
            },
        ]
        exam_worker.run.side_effect = [
            {"answered": 2, "submitted": False, "skipped": False, "needs_vision": True},
            {"answered": 0, "submitted": False, "skipped": False, "needs_vision": True},
        ]

        vision_returns = [
            {"ok": 1, "fill": 0, "fail": 0, "submitted": True},
            {"ok": 0, "fill": 0, "fail": 2, "submitted": False},
            {"ok": 1, "fill": 0, "fail": 0, "submitted": True},
            {"ok": 0, "fill": 0, "fail": 1, "submitted": False},
        ]
        vision_mock = AsyncMock(side_effect=vision_returns)
        cfg = _config(enableHomeworkApi=True, enableFormalExamApi=True)
        with (
            patch.object(zhidao_assessment, "build_page_zhs_client", AsyncMock(return_value=client)),
            patch.object(
                zhidao_assessment,
                "resolve_zhidao_course_meta",
                return_value={"recruitId": "R1", "courseId": "C1", "schoolId": "SCH"},
            ),
            patch("modules.zhidao_homework_worker.ZhidaoHomeworkWorker", return_value=hw_worker),
            patch("modules.zhidao_exam_worker.ZhidaoExamWorker", return_value=exam_worker),
            patch.object(Autovisor.quiz_page.llm, "conf", return_value={"auto_submit": True}),
            patch.object(Autovisor.quiz_page.llm, "enabled", return_value=True),
            patch.object(Autovisor.quiz_page.llm, "vision_enabled", return_value=True),
            patch.object(Autovisor.homework, "auto_answer_homework", vision_mock),
        ):
            summary = await Autovisor.run_zhidao_assessment_stage(
                page,
                CATALOG_URL,
                {"kind": "course", "recruitAndCourseId": "abc"},
                cfg,
                logger,
            )

        self.assertEqual(summary["homework"]["done"], 1)
        self.assertEqual(summary["homework"]["failed"], 1)
        self.assertEqual(summary["homework"]["skipped"], 0)
        self.assertTrue(summary["homework"]["details"][0]["submitted"])
        self.assertEqual(summary["homework"]["details"][0]["answered"], 2)
        self.assertFalse(summary["homework"]["details"][1]["ok"])
        self.assertEqual(summary["homework"]["details"][1]["reason"], "vision_failed")

        # 正式考试含图片题时 fail-closed: 只保存文本题, 不调用作业视觉流程,
        # 也不把未交卷的考试计为完成; 需人工完成图片题后提交。
        self.assertEqual(summary["exam"]["done"], 0)
        self.assertEqual(summary["exam"]["failed"], 2)
        self.assertEqual(summary["exam"]["skipped"], 0)
        self.assertEqual(
            summary["exam"]["details"][0]["reason"],
            "exam_image_questions_unsupported",
        )
        self.assertEqual(summary["exam"]["details"][0]["answered"], 2)
        self.assertFalse(summary["exam"]["details"][1]["ok"])
        self.assertEqual(
            summary["exam"]["details"][1]["reason"],
            "exam_image_questions_unsupported",
        )
        # 视觉兜底只用于作业; 两场考试均不应触发视觉流程
        self.assertEqual(vision_mock.await_count, 2)

    async def test_main_triggers_zhidao_assessment_after_catalog_completed(self):
        from modules.course_runner import CourseOutcome

        async def _run_main_with(outcome, *, review_mode=False):
            page = MagicMock()
            page.url = CATALOG_URL
            page.goto = AsyncMock()
            page.wait_for_timeout = AsyncMock()
            locator = MagicMock()
            locator.first = locator
            locator.count = AsyncMock(return_value=0)
            page.locator = MagicMock(return_value=locator)

            context = MagicMock()
            context.on = MagicMock()
            context.cookies = AsyncMock(return_value=[])
            session = MagicMock()
            session.page = page
            session.context = context
            session.close = AsyncMock()

            pw_cm = MagicMock()
            pw_cm.__aenter__ = AsyncMock(return_value=MagicMock())
            pw_cm.__aexit__ = AsyncMock(return_value=False)

            async def _idle(*_a, **_kw):
                await asyncio.sleep(60)

            cfg = _config(
                course_urls=[CATALOG_URL],
                enableAutoCaptcha=False,
                attach_existing_chrome=False,
                enableZhidaoQuiz=False,
                enableHideWindow=False,
                enableHomeworkApi=True,
                enableFormalExamApi=True,
                reviewMode=review_mode,
                username="",
                password="",
            )
            assessment = AsyncMock(return_value={})
            notifier = MagicMock()
            notifier.notify_finish = AsyncMock()
            notifier.notify_error = AsyncMock()
            notifier.notify_verify = AsyncMock()
            catalog = SimpleNamespace(name="legacy", course_title="")
            from contextlib import ExitStack

            patches = [
                patch.object(Autovisor, "async_playwright", return_value=pw_cm),
                patch.object(Autovisor, "load_cookies", return_value=[]),
                patch.object(Autovisor, "maybe_qr_login", AsyncMock(return_value=[])),
                patch.object(Autovisor, "create_browser_session", AsyncMock(return_value=session)),
                patch.object(Autovisor, "ensure_login", AsyncMock(return_value=True)),
                patch.object(Autovisor, "persist_login_cookies", AsyncMock()),
                patch.object(Autovisor, "should_hide_window", return_value=False),
                patch.object(Autovisor, "wait_for_verify", side_effect=_idle),
                patch.object(Autovisor, "video_optimize", side_effect=_idle),
                patch.object(Autovisor, "skip_questions", side_effect=_idle),
                patch.object(Autovisor, "play_video", side_effect=_idle),
                patch.object(Autovisor, "dismiss_popups", side_effect=_idle),
                patch.object(Autovisor, "periodic_cookie_sync", side_effect=_idle),
                patch.object(Autovisor, "task_monitor", side_effect=_idle),
                patch.object(Autovisor, "detect_catalog_after_verification", AsyncMock(return_value=catalog)),
                patch.object(Autovisor, "optimize_page", AsyncMock()),
                patch.object(Autovisor, "run_course", AsyncMock(return_value=outcome)),
                patch.object(Autovisor, "run_zhidao_assessment_stage", assessment),
                patch.object(Autovisor.Notifier, "from_config", return_value=notifier),
                patch.object(Autovisor.quiz_page.llm, "enabled", return_value=False),
                patch.object(Autovisor.quiz_page.llm, "vision_enabled", return_value=False),
            ]
            with ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                await Autovisor.main(cfg)
            return assessment

        called = await _run_main_with(CourseOutcome.COMPLETED, review_mode=False)
        called.assert_awaited_once()

        skipped_review = await _run_main_with(CourseOutcome.COMPLETED, review_mode=True)
        skipped_review.assert_not_awaited()

        skipped_limit = await _run_main_with(CourseOutcome.TIME_LIMIT, review_mode=False)
        skipped_limit.assert_not_awaited()

        skipped_fail = await _run_main_with(CourseOutcome.FAILED, review_mode=False)
        skipped_fail.assert_not_awaited()

    async def test_main_quiz_only_mode_skips_playback_and_runs_assessments(self):
        from contextlib import ExitStack

        async def _run_quiz_only(url, *, review_mode=False):
            page = MagicMock()
            page.url = url
            page.goto = AsyncMock()
            page.wait_for_timeout = AsyncMock()
            page.evaluate = AsyncMock(return_value=None)

            context = MagicMock()
            context.on = MagicMock()
            context.cookies = AsyncMock(return_value=[])
            session = MagicMock()
            session.page = page
            session.context = context
            session.close = AsyncMock()

            pw_cm = MagicMock()
            pw_cm.__aenter__ = AsyncMock(return_value=MagicMock())
            pw_cm.__aexit__ = AsyncMock(return_value=False)

            async def _idle(*_a, **_kw):
                await asyncio.sleep(60)

            cfg = _config(
                course_urls=[url],
                enableAutoCaptcha=False,
                attach_existing_chrome=False,
                enableZhidaoQuiz=False,
                enableHideWindow=False,
                enableHomeworkApi=True,
                enableFormalExamApi=True,
                enableExamApi=True,
                enableMastery=True,
                reviewMode=review_mode,
                quizOnlyMode=True,
                username="",
                password="",
            )
            detect_catalog = AsyncMock()
            optimize_page = AsyncMock()
            run_course_mock = AsyncMock()
            run_ai_smart = AsyncMock()
            run_resources = AsyncMock()
            run_exam = AsyncMock(return_value={})
            run_mastery = AsyncMock(return_value={})
            run_assessment = AsyncMock(return_value={})
            run_hike_assessment = AsyncMock(return_value={})
            notifier = MagicMock()
            notifier.notify_finish = AsyncMock()
            notifier.notify_error = AsyncMock()
            notifier.notify_verify = AsyncMock()

            patches = [
                patch.object(Autovisor, "async_playwright", return_value=pw_cm),
                patch.object(Autovisor, "load_cookies", return_value=[]),
                patch.object(Autovisor, "maybe_qr_login", AsyncMock(return_value=[])),
                patch.object(Autovisor, "create_browser_session", AsyncMock(return_value=session)),
                patch.object(Autovisor, "ensure_login", AsyncMock(return_value=True)),
                patch.object(Autovisor, "persist_login_cookies", AsyncMock()),
                patch.object(Autovisor, "should_hide_window", return_value=False),
                patch.object(Autovisor, "wait_for_verify", side_effect=_idle),
                patch.object(Autovisor, "video_optimize", side_effect=_idle),
                patch.object(Autovisor, "skip_questions", side_effect=_idle),
                patch.object(Autovisor, "play_video", side_effect=_idle),
                patch.object(Autovisor, "dismiss_popups", side_effect=_idle),
                patch.object(Autovisor, "periodic_cookie_sync", side_effect=_idle),
                patch.object(Autovisor, "task_monitor", side_effect=_idle),
                patch.object(Autovisor, "detect_catalog_after_verification", detect_catalog),
                patch.object(Autovisor, "optimize_page", optimize_page),
                patch.object(Autovisor, "run_course", run_course_mock),
                patch.object(Autovisor, "run_ai_smart_course", run_ai_smart),
                patch.object(Autovisor, "run_resources_stage", run_resources),
                patch.object(Autovisor, "run_exam_stage", run_exam),
                patch.object(Autovisor, "run_mastery_stage", run_mastery),
                patch.object(Autovisor, "run_zhidao_assessment_stage", run_assessment),
                patch.object(Autovisor, "run_hike_assessment_stage", run_hike_assessment),
                patch.object(Autovisor.Notifier, "from_config", return_value=notifier),
                patch.object(Autovisor.quiz_page.llm, "enabled", return_value=False),
                patch.object(Autovisor.quiz_page.llm, "vision_enabled", return_value=False),
            ]
            with ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                ok = await Autovisor.main(cfg)
            return {
                "ok": ok,
                "detect_catalog": detect_catalog,
                "optimize_page": optimize_page,
                "run_course": run_course_mock,
                "run_ai_smart": run_ai_smart,
                "run_resources": run_resources,
                "run_exam": run_exam,
                "run_mastery": run_mastery,
                "run_assessment": run_assessment,
                "run_hike_assessment": run_hike_assessment,
                "notifier": notifier,
            }

        # 1. 共享课: 跳过目录检测/视频播放, 直接走知到作业与正式考试阶段 (即使 reviewMode 误设为 True 也优先做题)
        res_catalog = await _run_quiz_only(CATALOG_URL, review_mode=True)
        self.assertTrue(res_catalog["ok"])
        res_catalog["detect_catalog"].assert_not_awaited()
        res_catalog["optimize_page"].assert_not_awaited()
        res_catalog["run_course"].assert_not_awaited()
        res_catalog["run_assessment"].assert_awaited_once()
        res_catalog["notifier"].notify_finish.assert_awaited_once()

        # 2. AI 智慧课: 跳过视频与必学资源补齐, 直接走接口/综合考试与掌握度刷题
        res_ai = await _run_quiz_only(KNOWLEDGE_URL)
        self.assertTrue(res_ai["ok"])
        res_ai["run_ai_smart"].assert_not_awaited()
        res_ai["run_resources"].assert_not_awaited()
        res_ai["run_exam"].assert_awaited_once()
        res_ai["run_mastery"].assert_awaited_once()

        # 3. 校内/翻转课 (Hike): 跳过视频与文档阶段, 直接走校内课作业自动扫描与作答
        res_hike = await _run_quiz_only(HIKE_COURSE_URL)
        self.assertTrue(res_hike["ok"])
        res_hike["detect_catalog"].assert_not_awaited()
        res_hike["run_course"].assert_not_awaited()
        res_hike["run_assessment"].assert_not_awaited()
        res_hike["run_hike_assessment"].assert_awaited_once()
        self.assertEqual(
            res_hike["run_hike_assessment"].call_args[0][2]["courseId"],
            "11528980",
        )

    async def test_normal_study_mode_hike_course_runs_docs_and_homework_stage(self):
        from contextlib import ExitStack
        from modules.course_runner import CourseOutcome

        page = MagicMock()
        page.url = HIKE_COURSE_URL
        page.goto = AsyncMock()
        page.wait_for_timeout = AsyncMock()
        page.evaluate = AsyncMock(return_value=None)
        page.is_closed = MagicMock(return_value=False)

        context = MagicMock()
        context.on = MagicMock()
        context.cookies = AsyncMock(return_value=[])
        session = MagicMock()
        session.page = page
        session.context = context
        session.close = AsyncMock()

        pw_cm = MagicMock()
        pw_cm.__aenter__ = AsyncMock(return_value=MagicMock())
        pw_cm.__aexit__ = AsyncMock(return_value=False)

        async def _idle(*_a, **_kw):
            await asyncio.sleep(60)

        cfg = _config(
            course_urls=[HIKE_COURSE_URL],
            enableAutoCaptcha=False,
            attach_existing_chrome=False,
            enableZhidaoQuiz=False,
            enableHideWindow=False,
            enableHomeworkApi=True,
            enableFormalExamApi=True,
            reviewMode=False,
            quizOnlyMode=False,
            username="",
            password="",
        )
        fake_catalog = SimpleNamespace(name="hike", course_title="")
        run_course_mock = AsyncMock(return_value=CourseOutcome.COMPLETED)
        complete_docs = AsyncMock(return_value={"found": 0, "done": 0, "failed": 0})
        run_hike_assessment = AsyncMock(return_value={})
        notifier = MagicMock()
        notifier.notify_finish = AsyncMock()
        notifier.notify_error = AsyncMock()
        notifier.notify_verify = AsyncMock()

        patches = [
            patch.object(Autovisor, "async_playwright", return_value=pw_cm),
            patch.object(Autovisor, "load_cookies", return_value=[]),
            patch.object(Autovisor, "maybe_qr_login", AsyncMock(return_value=[])),
            patch.object(Autovisor, "create_browser_session", AsyncMock(return_value=session)),
            patch.object(Autovisor, "ensure_login", AsyncMock(return_value=True)),
            patch.object(Autovisor, "persist_login_cookies", AsyncMock()),
            patch.object(Autovisor, "should_hide_window", return_value=False),
            patch.object(Autovisor, "is_hike_404_page", AsyncMock(return_value=False)),
            patch.object(Autovisor, "wait_for_verify", side_effect=_idle),
            patch.object(Autovisor, "video_optimize", side_effect=_idle),
            patch.object(Autovisor, "skip_questions", side_effect=_idle),
            patch.object(Autovisor, "play_video", side_effect=_idle),
            patch.object(Autovisor, "dismiss_popups", side_effect=_idle),
            patch.object(Autovisor, "periodic_cookie_sync", side_effect=_idle),
            patch.object(Autovisor, "task_monitor", side_effect=_idle),
            patch.object(
                Autovisor,
                "detect_catalog_after_verification",
                AsyncMock(return_value=fake_catalog),
            ),
            patch.object(Autovisor, "optimize_page", AsyncMock()),
            patch.object(Autovisor, "run_course", run_course_mock),
            patch.object(Autovisor, "complete_hike_document_nodes", complete_docs),
            patch.object(Autovisor, "run_hike_assessment_stage", run_hike_assessment),
            patch.object(Autovisor.Notifier, "from_config", return_value=notifier),
            patch.object(Autovisor.quiz_page.llm, "enabled", return_value=False),
            patch.object(Autovisor.quiz_page.llm, "vision_enabled", return_value=False),
        ]
        with ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            ok = await Autovisor.main(cfg)

        self.assertTrue(ok)
        run_course_mock.assert_awaited_once()
        complete_docs.assert_awaited_once()
        run_hike_assessment.assert_awaited_once()
        self.assertEqual(
            run_hike_assessment.call_args[0][2]["courseId"],
            "11528980",
        )

    async def test_learn_page_route_skips_resources_in_quiz_only_mode(self):
        parsed = {
            "kind": "learnPage",
            "courseId": "101",
            "nodeUid": "202",
            "classId": "303",
        }
        cfg = _config(quizOnlyMode=True, enableExamApi=True, masteryTarget=100)
        page = MagicMock()
        logger = MagicMock()
        complete_mock = AsyncMock()
        api_mock = MagicMock()
        runner_inst = MagicMock()
        runner_inst.run.return_value = {"done": [{"name": "kp"}], "skipped": [], "failed": []}
        runner_cls = MagicMock(return_value=runner_inst)

        with (
            patch.object(ai_smart_stage, "complete_resources_for_node", complete_mock),
            patch.object(ai_smart_stage, "build_page_exam_api", AsyncMock(return_value=api_mock)),
            patch.object(ai_smart_stage, "ExamRunner", runner_cls),
        ):
            summary = await Autovisor.run_learn_page_route(
                page, parsed, cfg, logger, asyncio.Event()
            )
        complete_mock.assert_not_awaited()
        runner_inst.run.assert_called_once()
        self.assertEqual(len(summary["done"]), 1)

    async def test_run_fetch_courses_uses_api_fast_path_and_skips_playwright(self):
        import json
        import os
        import tempfile
        from modules.course_fetcher import ApiCourseFetchResult, FetchedCourse

        with tempfile.TemporaryDirectory() as tmp:
            courses_json = os.path.join(tmp, "data", "courses.json")
            config_ini = os.path.join(tmp, "config.ini")
            with open(config_ini, "w", encoding="utf-8") as f:
                f.write("[course-url]\nURL1 =\n")

            local_cookies = [
                {
                    "name": "CASTGC",
                    "value": "tgt-keep",
                    "domain": ".zhihuishu.com",
                    "path": "/",
                    "expires": 1893456000,
                    "secure": True,
                    "httpOnly": True,
                    "sameSite": "Lax",
                }
            ]
            api_result = ApiCourseFetchResult(
                courses=[
                    FetchedCourse(
                        title="大学物理",
                        url="https://studyvideoh5.zhihuishu.com/stuStudy?recruitAndCourseId=fast123",
                        course_type="智慧共享课",
                        teacher="姜老师",
                        progress="80%",
                    )
                ],
                display_name="测试学生",
                school_name="示范大学",
                session_valid=True,
                sources={"zhidao": 1, "ai": 0, "hike": 0},
                cookies=[
                    {
                        "name": "CASTGC",
                        "value": "tgt-keep",
                        "domain": ".zhihuishu.com",
                        "path": "/",
                        "expires": 1893456000,
                        "secure": True,
                        "httpOnly": True,
                    },
                    {
                        "name": "SESSION",
                        "value": "refreshed-sess",
                        "domain": "onlineservice-api.zhihuishu.com",
                        "path": "/",
                        "secure": True,
                        "httpOnly": True,
                    },
                ],
            )
            saved_cookies_calls = []

            def _record_save_cookies(cookies, _path):
                saved_cookies_calls.append(cookies)

            pw_mock = MagicMock(side_effect=AssertionError("API 快速路径成功时不应启动浏览器"))
            cfg = _config(
                attach_existing_chrome=False,
                proxy="",
                config_path=config_ini,
                qr_login=False,
            )
            with (
                patch.object(Autovisor, "load_cookies", return_value=local_cookies),
                patch.object(Autovisor, "fetch_courses_via_api", return_value=api_result),
                patch.object(Autovisor, "async_playwright", pw_mock),
                patch.object(Autovisor, "save_cookies", side_effect=_record_save_cookies),
                patch.object(Autovisor, "get_runtime_path", return_value=courses_json),
            ):
                rc = await Autovisor.run_fetch_courses(cfg, write_config=True)

            self.assertEqual(rc, 0)
            pw_mock.assert_not_called()
            self.assertTrue(os.path.isfile(courses_json))
            with open(courses_json, encoding="utf-8") as f:
                exported = json.load(f)
            self.assertEqual(len(exported), 1)
            self.assertEqual(exported[0]["title"], "大学物理")

            with open(config_ini, encoding="utf-8") as f:
                ini_text = f.read()
            self.assertIn("recruitAndCourseId=fast123", ini_text)

            self.assertEqual(len(saved_cookies_calls), 1)
            merged_by_name = {c["name"]: c for c in saved_cookies_calls[0]}
            self.assertEqual(merged_by_name["CASTGC"]["sameSite"], "Lax")
            self.assertEqual(merged_by_name["SESSION"]["value"], "refreshed-sess")


if __name__ == "__main__":
    unittest.main()