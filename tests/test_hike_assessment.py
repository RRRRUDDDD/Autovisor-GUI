import threading
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from requests.cookies import RequestsCookieJar, create_cookie

import Autovisor
from modules.stages import hike_assessment as mod


class _FakeResp:
    def __init__(self, status_code=200, payload=None, headers=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}
        self.text = text

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class HikeHomeworkClassificationTests(unittest.TestCase):
    def test_url_builders(self):
        self.assertEqual(
            mod.build_hike_homework_list_url("11528980"),
            "https://wenda.zhihuishu.com/stu/courseInfo/homeworkExam/?courseId=11528980",
        )
        self.assertEqual(
            mod.build_hike_exercise_url("3931467", "11528980"),
            "https://hiexam.zhihuishu.com/atHomeworkExam/stu/homeworkQ/"
            "exerciseList/3931467/exerciseList/7/6/11528980",
        )
        self.assertEqual(mod.build_hike_homework_list_url(""), "")
        self.assertEqual(mod.build_hike_exercise_url("", "11528980"), "")

    def test_select_pending_hike_homeworks_filters_status_paper_and_deadline(self):
        raw_items = [
            # 1) 待完成在线组卷作业 -> 应作答
            {
                "homeworkId": 3931467,
                "title": "第一章测验",
                "status": 1,
                "paperId": 88001,
                "isEndSubmit": 0,
            },
            # 重复 homeworkId -> 去重
            {
                "homeworkId": "3931467",
                "title": "第一章测验（重复）",
                "status": 1,
                "paperId": 88001,
                "isEndSubmit": 0,
            },
            # 2) 被打回可重做在线组卷作业（即使 isEndSubmit=1，官方前端也显示重新做题）
            {
                "homeworkId": 3931468,
                "title": "第二章测验",
                "status": 2,
                "paperId": 88002,
                "isEndSubmit": 1,
            },
            # 3) 主观/附件作业（paperId=0）-> 跳过并记录 non_paper
            {
                "homeworkId": 3931469,
                "title": "社会实践报告",
                "status": 1,
                "paperId": 0,
                "isEndSubmit": 0,
            },
            # 4) 未做但已截止禁止提交（status=1, isEndSubmit=1）-> 跳过并记录 ended
            {
                "homeworkId": 3931470,
                "title": "过期作业",
                "status": 1,
                "paperId": 88004,
                "isEndSubmit": 1,
            },
            # 5) 已提交/已出分 -> 静默忽略
            {
                "homeworkId": 3931471,
                "title": "已完成作业",
                "status": 5,
                "paperId": 88005,
                "isEndSubmit": 0,
            },
            # 6) 无效记录 -> 忽略
            {"homeworkId": 0, "title": "无效", "status": 1, "paperId": 1},
        ]

        actionable, skipped = mod.select_pending_hike_homeworks(raw_items, "11528980")

        self.assertEqual([x["homeworkId"] for x in actionable], ["3931467", "3931468"])
        self.assertEqual(
            actionable[0]["url"],
            "https://hiexam.zhihuishu.com/atHomeworkExam/stu/homeworkQ/"
            "exerciseList/3931467/exerciseList/7/6/11528980",
        )
        self.assertEqual(
            [(x["homeworkId"], x["reason"]) for x in skipped],
            [("3931469", "non_paper"), ("3931470", "ended")],
        )


class HikeHomeworkApiFetchTests(unittest.TestCase):
    def test_refreshes_sso_on_loginstatus_timeout_and_paginates(self):
        jar = RequestsCookieJar()
        jar.set_cookie(create_cookie("SESSION", "stale", domain="hiexam-server.zhihuishu.com"))

        calls = []
        sso_calls = []

        def fake_get(url, params=None, headers=None, timeout=15):
            calls.append((url, dict(params or {}), dict(headers or {})))
            if len(calls) == 1:
                return _FakeResp(
                    status_code=200,
                    payload=ValueError("not json"),
                    headers={"loginstatus": "timeout"},
                    text="<script>window.top.location.href='http://passport.zhihuishu.com/login'</script>",
                )
            page_idx = params["pageIndex"]
            if page_idx == 1:
                return _FakeResp(
                    200,
                    {
                        "status": "200",
                        "rt": {
                            "rowCount": 3,
                            "list": [
                                {"homeworkId": 101, "title": "作业1", "status": 1, "paperId": 10},
                                {"homeworkId": 102, "title": "作业2", "status": 1, "paperId": 11},
                            ],
                        },
                    },
                )
            return _FakeResp(
                200,
                {
                    "status": "200",
                    "rt": {
                        "rowCount": 3,
                        "list": [
                            {"homeworkId": 103, "title": "作业3", "status": 1, "paperId": 12},
                        ],
                    },
                },
            )

        client = SimpleNamespace(
            session=SimpleNamespace(cookies=jar, get=fake_get),
            lock=threading.RLock(),
            ensure_service_sso=lambda svc: sso_calls.append(svc) or True,
        )

        ok, items = mod.fetch_hike_homeworks_via_api(
            client,
            "11528980",
            uuid="u-123",
            own_client=True,
            page_size=2,
        )

        self.assertTrue(ok)
        self.assertEqual(sso_calls, [mod.HIKE_HOMEWORK_SSO_URL])
        self.assertEqual([x["homeworkId"] for x in items], [101, 102, 103])
        self.assertEqual(calls[0][1]["completeTab"], 2)
        self.assertEqual(calls[0][1]["uuid"], "u-123")
        self.assertEqual(calls[1][1]["pageIndex"], 1)
        self.assertEqual(calls[2][1]["pageIndex"], 2)


class RunHikeAssessmentStageTests(unittest.IsolatedAsyncioTestCase):
    async def test_scans_via_api_and_answers_pending_homeworks_in_order(self):
        page = MagicMock()
        page.url = "https://hike.zhihuishu.com/aidedteaching/sourceLearning/sourceLearning?courseId=11528980&fileId=99"
        visited = []

        async def fake_goto(url, **_kw):
            visited.append(url)
            page.url = url

        page.goto = AsyncMock(side_effect=fake_goto)
        page.wait_for_timeout = AsyncMock()
        context = MagicMock()
        context.cookies = AsyncMock(return_value=[{"name": "CASTGC", "value": "t"}])
        page.context = context

        raw_items = [
            {"homeworkId": 3931467, "title": "第一章作业", "status": 1, "paperId": 501, "isEndSubmit": 0},
            {"homeworkId": 3931468, "title": "主观论文", "status": 1, "paperId": 0, "isEndSubmit": 0},
            {"homeworkId": 3931469, "title": "第二章作业", "status": 2, "paperId": 502, "isEndSubmit": 0},
        ]

        answered_ids = []

        async def fake_answer(_page, config=None, parsed=None):
            answered_ids.append((parsed or {}).get("homeworkId"))
            return {"ok": 5, "fill": 0, "fail": 0, "skipped": 0, "answered": 5, "submitted": True}

        logger = MagicMock()
        cfg = SimpleNamespace(proxy="")

        with (
            patch.object(mod, "_fetch_hike_homeworks_from_cookies", return_value=(True, raw_items)),
            patch.object(Autovisor.homework, "auto_answer_hike_homework", side_effect=fake_answer),
            patch.object(Autovisor.quiz_page.llm, "conf", return_value={"auto_submit": True}),
        ):
            summary = await mod.run_hike_assessment_stage(
                page, page.url, {"courseId": "11528980"}, cfg, logger
            )

        self.assertEqual(summary["course_id"], "11528980")
        self.assertEqual(summary["homework"]["found"], 2)
        self.assertEqual(summary["homework"]["done"], 2)
        self.assertEqual(summary["homework"]["skipped"], 1)
        self.assertEqual(summary["homework"]["failed"], 0)
        self.assertEqual(answered_ids, ["3931467", "3931469"])
        self.assertEqual(
            visited,
            [
                "https://hiexam.zhihuishu.com/atHomeworkExam/stu/homeworkQ/"
                "exerciseList/3931467/exerciseList/7/6/11528980",
                "https://hiexam.zhihuishu.com/atHomeworkExam/stu/homeworkQ/"
                "exerciseList/3931469/exerciseList/7/6/11528980",
            ],
        )

    async def test_falls_back_to_wenda_browser_page_when_api_scan_fails(self):
        page = MagicMock()
        page.url = "https://hike.zhihuishu.com/aidedteaching/sourceLearning/sourceLearning?courseId=11528980&fileId=99"
        visited = []

        async def fake_goto(url, **_kw):
            visited.append(url)
            page.url = url

        page.goto = AsyncMock(side_effect=fake_goto)
        page.wait_for_selector = AsyncMock()
        page.wait_for_timeout = AsyncMock()
        page.evaluate = AsyncMock(
            return_value={
                "ok": True,
                "items": [
                    {"homeworkId": 4093623, "title": "毛概作业一", "status": 1, "paperId": 900, "isEndSubmit": 0},
                ],
            }
        )
        context = MagicMock()
        context.cookies = AsyncMock(return_value=[{"name": "CASTGC", "value": "t"}])
        page.context = context

        answer_mock = AsyncMock(
            return_value={"ok": 3, "fill": 1, "fail": 0, "skipped": 0, "answered": 4, "submitted": False}
        )
        logger = MagicMock()
        cfg = SimpleNamespace(proxy="")

        with (
            patch.object(mod, "_fetch_hike_homeworks_from_cookies", return_value=(False, [])),
            patch.object(Autovisor.homework, "auto_answer_hike_homework", answer_mock),
            patch.object(Autovisor.quiz_page.llm, "conf", return_value={"auto_submit": False}),
        ):
            summary = await mod.run_hike_assessment_stage(
                page, page.url, {"courseId": "11528980"}, cfg, logger
            )

        self.assertEqual(summary["homework"]["found"], 1)
        self.assertEqual(summary["homework"]["done"], 1)
        self.assertEqual(
            visited[0],
            "https://wenda.zhihuishu.com/stu/courseInfo/homeworkExam/?courseId=11528980",
        )
        self.assertEqual(
            visited[1],
            "https://hiexam.zhihuishu.com/atHomeworkExam/stu/homeworkQ/"
            "exerciseList/4093623/exerciseList/7/6/11528980",
        )
        answer_mock.assert_awaited_once()

    async def test_browser_fallback_uses_vue_item_data_when_inpage_fetch_fails(self):
        page = MagicMock()
        page.url = "https://wenda.zhihuishu.com/stu/courseInfo/homeworkExam/?courseId=11528980"
        page.goto = AsyncMock()
        page.wait_for_selector = AsyncMock()
        page.wait_for_timeout = AsyncMock()

        tab_loc = MagicMock()
        tab_loc.count = AsyncMock(return_value=1)
        tab_loc.click = AsyncMock()
        page.locator = MagicMock(return_value=SimpleNamespace(first=tab_loc))
        page.evaluate = AsyncMock(
            side_effect=[
                {"ok": False, "items": []},
                {
                    "items": [
                        {
                            "homeworkId": 778899,
                            "title": "Vue 兜底作业",
                            "status": 1,
                            "paperId": 123,
                            "isEndSubmit": 0,
                        }
                    ],
                    "noData": False,
                    "hasTabs": True,
                },
            ]
        )

        ok, items = await mod._fetch_hike_homeworks_via_browser(
            page, "11528980", logger=MagicMock()
        )
        self.assertTrue(ok)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["homeworkId"], 778899)
        tab_loc.click.assert_awaited_once()

    async def test_respects_cancel_event_between_homeworks(self):
        page = MagicMock()
        page.url = "https://hike.zhihuishu.com/aidedteaching/sourceLearning/sourceLearning?courseId=11528980&fileId=99"
        page.goto = AsyncMock()
        page.wait_for_timeout = AsyncMock()
        page.context = MagicMock(cookies=AsyncMock(return_value=[{"name": "CASTGC", "value": "t"}]))

        cancel_event = threading.Event()
        raw_items = [
            {"homeworkId": 1, "title": "作业1", "status": 1, "paperId": 10, "isEndSubmit": 0},
            {"homeworkId": 2, "title": "作业2", "status": 1, "paperId": 11, "isEndSubmit": 0},
        ]

        async def fake_answer(_page, **_kw):
            cancel_event.set()
            return {"ok": 2, "fill": 0, "fail": 0, "skipped": 0, "answered": 2, "submitted": False}

        cfg = SimpleNamespace(proxy="", _cancel_event=cancel_event)
        with (
            patch.object(mod, "_fetch_hike_homeworks_from_cookies", return_value=(True, raw_items)),
            patch.object(Autovisor.homework, "auto_answer_hike_homework", side_effect=fake_answer),
            patch.object(Autovisor.quiz_page.llm, "conf", return_value={"auto_submit": False}),
        ):
            summary = await mod.run_hike_assessment_stage(
                page, page.url, {"courseId": "11528980"}, cfg, MagicMock()
            )

        self.assertEqual(summary["homework"]["found"], 2)
        self.assertEqual(summary["homework"]["done"], 1)
        self.assertEqual(page.goto.await_count, 1)


class HikeStateReducerTests(unittest.TestCase):
    def test_state_reducer_tracks_hike_homework_events(self):
        from modules.backend.state_reducer import (
            EVT_HIKE_HOMEWORK,
            apply_named_event,
            default_run_state,
        )

        state = default_run_state()
        self.assertTrue(
            apply_named_event(
                state,
                EVT_HIKE_HOMEWORK,
                {"状态": "开始", "名称": "毛概第一章作业", "序号": "1/2"},
            )
        )
        self.assertEqual(state["currentLesson"], "毛概第一章作业")
        self.assertEqual(state["progressDesc"], "校内课作业 1/2")
        self.assertEqual(state["lessonProgress"], 0.0)

        self.assertTrue(
            apply_named_event(
                state,
                EVT_HIKE_HOMEWORK,
                {"状态": "完成", "名称": "毛概第一章作业", "序号": "1/2", "已交卷": True},
            )
        )
        self.assertEqual(state["lessonProgress"], 50.0)
        self.assertTrue(
            any("毛概第一章作业" in item["title"] for item in state["completedLessons"])
        )


if __name__ == "__main__":
    unittest.main()
