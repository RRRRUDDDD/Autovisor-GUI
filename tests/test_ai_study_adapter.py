import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from modules.ai_study_adapter import (
    RESOURCE_FINISH_SELECTOR,
    RESOURCE_ITEM_SELECTOR,
    RESOURCE_NAME_SELECTOR,
    RESOURCE_TAB_SELECTOR,
    RESOURCE_VIDEO_SELECTOR,
    _learn_ai_study_video,
    dismiss_ai_study_popups,
    run_ai_study_lesson,
)
from modules.lesson_navigation import AI_STUDY_CATALOG, LessonChanged
from modules.quiz_dom import TargetClosedError
from modules.tasks import _skip_questions_loop
from modules.url_router import KIND_COURSE, parse_url
from modules.video_state import COURSE_VIDEO_SELECTOR


class FakeLocator:
    def __init__(
        self,
        *,
        text: str = "",
        cls: str = "",
        data_id: str | None = None,
        children: dict[str, list["FakeLocator"]] | None = None,
        on_click=None,
    ):
        self.text = text
        self.cls = cls
        self.data_id = data_id
        self.children = children or {}
        self.on_click = on_click
        self.clicked = 0
        self.visible = True

    async def is_visible(self) -> bool:
        return self.visible

    @property
    def first(self):
        return self

    async def count(self) -> int:
        return 1

    async def all(self):
        return [self]

    async def text_content(self):
        return self.text

    async def get_attribute(self, name: str):
        if name == "class":
            return self.cls
        if name == "data":
            return self.data_id
        return None

    async def evaluate(self, script: str, arg=None, timeout=None):
        if isinstance(arg, dict) and "className" in arg:
            return arg["className"] in self.cls.split()
        if isinstance(arg, dict) and "item" in arg and "title" in arg:
            return f'[0,"{self.data_id or ""}","{self.text}"]'
        return None

    async def click(self, timeout=None, force=False):
        self.clicked += 1
        if self.on_click:
            self.on_click(self)

    def locator(self, selector: str):
        matched = self.children.get(selector, [])
        return FakeLocatorList(matched)


class FakeLocatorList:
    def __init__(self, items: list[FakeLocator]):
        self.items = items

    @property
    def first(self):
        return self.items[0] if self.items else EmptyLocator()

    async def count(self) -> int:
        return len(self.items)

    async def all(self):
        return list(self.items)

    async def evaluate_all(self, _script: str, arg=None):
        if isinstance(arg, dict) and "className" in arg:
            cls_name = arg["className"]
            for idx, item in enumerate(self.items):
                if cls_name in item.cls.split():
                    return idx
        return -1

    def nth(self, index: int):
        return self.items[index]


class EmptyLocator:
    async def count(self) -> int:
        return 0

    async def text_content(self):
        return None

    async def get_attribute(self, name: str):
        return None


def make_card(
    name: str,
    *,
    is_video: bool,
    done: bool = False,
    auto_done_on_click: bool = False,
    data_id: str | None = None,
):
    children = {
        RESOURCE_NAME_SELECTOR: [FakeLocator(text=name)],
        RESOURCE_VIDEO_SELECTOR: [FakeLocator()] if is_video else [],
        RESOURCE_FINISH_SELECTOR: [FakeLocator(text="已完成")] if done else [],
        "[data]": [FakeLocator(data_id=data_id)] if data_id else [],
    }

    def handle_click(card: FakeLocator):
        if "active" not in card.cls.split():
            card.cls = f"{card.cls} active".strip()
        if auto_done_on_click and not card.children[RESOURCE_FINISH_SELECTOR]:
            card.children[RESOURCE_FINISH_SELECTOR] = [FakeLocator(text="已完成")]

    return FakeLocator(cls="resources-item", children=children, on_click=handle_click)


class FakePage:
    def __init__(self, cards: list[FakeLocator], tabs: list[FakeLocator] | None = None):
        self.cards = cards
        self.tabs = tabs or [FakeLocator(text="必学资源", cls="tab-item active")]
        self.video_src = None
        self.paused_calls = 0
        self.on_pause_callback = None
        self.evaluated_selectors = []
        self.wait_for_selector = AsyncMock()
        self.wait_for_timeout = AsyncMock()
        self.wait_for_load_state = AsyncMock()

    def is_closed(self) -> bool:
        return False

    def locator(self, selector: str):
        if selector == RESOURCE_ITEM_SELECTOR:
            return FakeLocatorList(self.cards)
        if selector.startswith(f"{RESOURCE_ITEM_SELECTOR}:has([data="):
            for c in self.cards:
                data_nodes = c.children.get("[data]", [])
                if data_nodes and f'"{data_nodes[0].data_id}"' in selector:
                    return FakeLocatorList([c])
            return FakeLocatorList([])
        if selector == RESOURCE_TAB_SELECTOR:
            return FakeLocatorList(self.tabs)
        return FakeLocatorList([])

    async def evaluate(self, script: str, arg=None):
        if isinstance(arg, str):
            self.evaluated_selectors.append(arg)
        elif isinstance(arg, list) and arg and isinstance(arg[0], str):
            self.evaluated_selectors.append(arg[0])
        if "v.pause()" in script:
            self.paused_calls += 1
            if self.on_pause_callback:
                self.on_pause_callback()
            return None
        if "v.ended || v.paused" in script:
            return False
        if "currentSrc" in script and "ended" in script:
            return {"src": self.video_src or "vid-new.mp4", "t": 0, "ended": False}
        return self.video_src


class AiStudyAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def test_skips_completed_ppt_and_plays_multiple_videos_in_order(self):
        ppt = make_card("第3章.pptx", is_video=False, done=True, data_id="100")
        vid1 = make_card("3.3-1.mp4", is_video=True, done=False, data_id="101")
        vid2 = make_card("3.3-2.mp4", is_video=True, done=False, data_id="102")
        page = FakePage([ppt, vid1, vid2])
        lesson = FakeLocator(cls="clearfix video activeNode")
        config = SimpleNamespace(limitMaxTime=0)
        logger = Mock()
        playback_enabled = asyncio.Event()

        played = []

        async def fake_learn(pg, start_time, paused_before, card, les, cat, cfg, log, pb):
            self.assertTrue(pb.is_set())
            played.append(card.children[RESOURCE_NAME_SELECTOR][0].text)
            card.children[RESOURCE_FINISH_SELECTOR] = [FakeLocator(text="已完成")]
            pg.video_src = f"https://video/{len(played)}.mp4"
            return 0.0, True, False

        with (
            patch("modules.ai_study_adapter._learn_ai_study_video", side_effect=fake_learn),
            patch("modules.ai_study_adapter.lesson_progress", AsyncMock(return_value=33)),
            patch(
                "modules.ai_study_adapter.wait_for_lesson_completion",
                AsyncMock(return_value=True),
            ),
        ):
            paused, completed, reached_limit = await run_ai_study_lesson(
                page,
                time.time(),
                0.0,
                lesson,
                AI_STUDY_CATALOG,
                config,
                logger,
                playback_enabled,
                learning=True,
            )

        self.assertEqual(paused, 0.0)
        self.assertTrue(completed)
        self.assertFalse(reached_limit)
        self.assertEqual(ppt.clicked, 0)
        self.assertEqual(played, ["3.3-1.mp4", "3.3-2.mp4"])
        self.assertFalse(playback_enabled.is_set())
        # 视频 DOM 查询使用 COURSE_VIDEO_SELECTOR
        self.assertIn(COURSE_VIDEO_SELECTOR, page.evaluated_selectors)

    async def test_clicks_unfinished_ppt_then_plays_video(self):
        ppt = make_card(
            "第2章.pptx", is_video=False, done=False, auto_done_on_click=True, data_id="200"
        )
        vid = make_card("2.7.mp4", is_video=True, done=False, data_id="201")
        page = FakePage([ppt, vid])
        lesson = FakeLocator(cls="clearfix video activeNode")
        config = SimpleNamespace(limitMaxTime=0)
        logger = Mock()
        playback_enabled = asyncio.Event()

        async def fake_learn(pg, start_time, paused_before, card, les, cat, cfg, log, pb):
            card.children[RESOURCE_FINISH_SELECTOR] = [FakeLocator(text="已完成")]
            return 1.5, True, False

        with (
            patch("modules.ai_study_adapter._learn_ai_study_video", side_effect=fake_learn),
            patch("modules.ai_study_adapter.lesson_progress", AsyncMock(return_value=50)),
            patch(
                "modules.ai_study_adapter.has_visible_verification",
                AsyncMock(return_value=False),
            ),
            patch(
                "modules.ai_study_adapter.wait_for_lesson_completion",
                AsyncMock(return_value=True),
            ),
        ):
            paused, completed, reached_limit = await run_ai_study_lesson(
                page,
                time.time(),
                0.0,
                lesson,
                AI_STUDY_CATALOG,
                config,
                logger,
                playback_enabled,
                learning=True,
            )

        self.assertEqual(ppt.clicked, 1)
        self.assertEqual(vid.clicked, 1)
        self.assertEqual(paused, 1.5)
        self.assertTrue(completed)
        self.assertFalse(reached_limit)

    async def test_video_end_triggers_pause_flush_and_confirms_completion(self):
        vid = make_card("2.6.mp4", is_video=True, done=False, data_id="301")
        page = FakePage([vid])

        def mark_done_on_pause():
            vid.children[RESOURCE_FINISH_SELECTOR] = [FakeLocator(text="已完成")]

        page.on_pause_callback = mark_done_on_pause
        lesson = FakeLocator(cls="clearfix video activeNode")
        config = SimpleNamespace(limitMaxTime=0)
        logger = Mock()
        playback_enabled = asyncio.Event()
        playback_enabled.set()

        async def fake_video_attr(_page, attr):
            return 100.0 if attr == "duration" else 99.5

        with (
            patch(
                "modules.ai_study_adapter._wait_for_duration",
                AsyncMock(return_value=(100.0, 0.0)),
            ),
            patch(
                "modules.ai_study_adapter.has_visible_verification",
                AsyncMock(return_value=False),
            ),
            patch(
                "modules.ai_study_adapter.has_visible_element",
                AsyncMock(return_value=False),
            ),
            patch(
                "modules.ai_study_adapter.FusionAdapter.skip_blocking_quizzes",
                AsyncMock(return_value=False),
            ) as skip_quiz_mock,
            patch("modules.ai_study_adapter.lesson_progress", AsyncMock(return_value=50)),
            patch("modules.ai_study_adapter.get_video_attr", side_effect=fake_video_attr),
            patch("modules.course_playback.get_video_attr", side_effect=fake_video_attr),
            patch("modules.ai_study_adapter.show_course_progress"),
            patch("modules.ai_study_adapter.asyncio.sleep", AsyncMock()),
        ):
            _, completed, reached_limit = await _learn_ai_study_video(
                page,
                time.time(),
                0.0,
                vid,
                lesson,
                AI_STUDY_CATALOG,
                config,
                logger,
                playback_enabled,
            )

        self.assertTrue(completed)
        self.assertFalse(reached_limit)
        self.assertGreaterEqual(page.paused_calls, 1)
        self.assertFalse(playback_enabled.is_set())
        skip_quiz_mock.assert_awaited_with(page, config=config)
        self.assertTrue(
            all(sel == COURSE_VIDEO_SELECTOR for sel in page.evaluated_selectors)
        )

    async def test_missing_video_recovers_by_returning_to_lesson_and_confirming(self):
        vid = make_card("2.6.mp4", is_video=True, done=False, data_id="401")
        page = FakePage([vid])
        # Simulate page having navigated away from lesson (lost activeNode)
        lesson = FakeLocator(cls="clearfix video")

        def restore_lesson(les: FakeLocator):
            les.cls = "clearfix video activeNode"
            vid.children[RESOURCE_FINISH_SELECTOR] = [FakeLocator(text="已完成")]

        lesson.on_click = restore_lesson
        config = SimpleNamespace(limitMaxTime=0)
        logger = Mock()
        playback_enabled = asyncio.Event()
        playback_enabled.set()

        with (
            patch("modules.ai_study_adapter.MISSING_VIDEO_RECOVERY_SECONDS", 0.0),
            patch(
                "modules.ai_study_adapter._wait_for_duration",
                AsyncMock(return_value=(757.0, 0.0)),
            ),
            patch(
                "modules.ai_study_adapter.has_visible_verification",
                AsyncMock(return_value=False),
            ),
            patch(
                "modules.ai_study_adapter.has_visible_element",
                AsyncMock(return_value=False),
            ),
            patch(
                "modules.ai_study_adapter.FusionAdapter.skip_blocking_quizzes",
                AsyncMock(return_value=False),
            ),
            patch("modules.ai_study_adapter.lesson_progress", AsyncMock(return_value=50)),
            patch("modules.ai_study_adapter.get_video_attr", AsyncMock(return_value=None)),
            patch("modules.course_playback.get_video_attr", AsyncMock(return_value=None)),
            patch("modules.ai_study_adapter.asyncio.sleep", AsyncMock()),
        ):
            _, completed, reached_limit = await _learn_ai_study_video(
                page,
                time.time(),
                0.0,
                vid,
                lesson,
                AI_STUDY_CATALOG,
                config,
                logger,
                playback_enabled,
            )

        self.assertTrue(completed)
        self.assertFalse(reached_limit)
        self.assertEqual(lesson.clicked, 1)

    async def test_video_opening_at_end_replays_from_start_and_confirms_on_flush(self):
        vid = make_card("3.4.mp4", is_video=True, done=False, data_id="601")
        page = FakePage([vid])
        seeks = []
        times = iter([1045.5, 65.0])

        orig_eval = page.evaluate

        async def eval_with_seek(script: str, arg=None):
            if "video.currentTime = time" in script:
                seeks.append(arg)
                return None
            return await orig_eval(script, arg)

        page.evaluate = eval_with_seek
        lesson = FakeLocator(cls="clearfix video activeNode")
        config = SimpleNamespace(limitMaxTime=0)
        logger = Mock()
        playback_enabled = asyncio.Event()
        playback_enabled.set()

        async def fake_flush_briefly(pg, card, les, cat, pb):
            card.children[RESOURCE_FINISH_SELECTOR] = [FakeLocator(text="已完成")]
            return True

        async def fake_video_attr(_page, attr):
            if attr == "duration":
                return 1045.5
            return next(times)

        with (
            patch("modules.ai_study_adapter.REPLAY_FLUSH_INTERVAL_SECONDS", 0.0),
            patch(
                "modules.ai_study_adapter._wait_for_duration",
                AsyncMock(return_value=(1045.5, 0.0)),
            ),
            patch(
                "modules.ai_study_adapter._flush_end_report_and_wait",
                AsyncMock(return_value=False),
            ),
            patch(
                "modules.ai_study_adapter._flush_progress_briefly",
                side_effect=fake_flush_briefly,
            ),
            patch(
                "modules.ai_study_adapter.has_visible_verification",
                AsyncMock(return_value=False),
            ),
            patch(
                "modules.ai_study_adapter.has_visible_element",
                AsyncMock(return_value=False),
            ),
            patch(
                "modules.ai_study_adapter.FusionAdapter.skip_blocking_quizzes",
                AsyncMock(return_value=False),
            ),
            patch("modules.ai_study_adapter.lesson_progress", AsyncMock(return_value=50)),
            patch("modules.ai_study_adapter.get_video_attr", side_effect=fake_video_attr),
            patch("modules.course_playback.get_video_attr", side_effect=fake_video_attr),
            patch("modules.ai_study_adapter.show_course_progress"),
            patch("modules.ai_study_adapter.asyncio.sleep", AsyncMock()),
        ):
            _, completed, reached_limit = await _learn_ai_study_video(
                page,
                time.time(),
                0.0,
                vid,
                lesson,
                AI_STUDY_CATALOG,
                config,
                logger,
                playback_enabled,
            )

        self.assertTrue(completed)
        self.assertFalse(reached_limit)
        self.assertEqual(seeks, [[COURSE_VIDEO_SELECTOR, 0.0]])

    async def test_dismiss_ai_study_popups_prefers_close_btn_and_skips_unsafe_primary(self):
        wxts_wrapper = None

        def hide_wrapper(_):
            wxts_wrapper.visible = False

        close_btn = FakeLocator(cls="el-dialog__headerbtn", on_click=hide_wrapper)
        unsafe_primary = FakeLocator(text="查看异常", cls="btn primary")
        wxts_wrapper = FakeLocator(
            cls="el-dialog__wrapper wxtsPop",
            children={
                ".el-dialog__headerbtn": [close_btn],
                ".btn.primary": [unsafe_primary],
            },
        )
        unsafe_only_btn = FakeLocator(text="查看异常", cls="btn primary")
        unsafe_wrapper = FakeLocator(
            cls="el-dialog__wrapper courseRemind",
            children={
                ".el-dialog__headerbtn": [],
                ".btn.primary": [unsafe_only_btn],
            },
        )

        class PopupPage(FakePage):
            def locator(self, selector: str):
                if selector == ".el-dialog__wrapper.wxtsPop":
                    return FakeLocatorList([wxts_wrapper])
                if selector == ".el-dialog__wrapper.courseRemind":
                    return FakeLocatorList([unsafe_wrapper])
                return super().locator(selector)

        page = PopupPage([])
        logger = Mock()
        dismissed = await dismiss_ai_study_popups(page, logger)

        self.assertTrue(dismissed)
        self.assertEqual(close_btn.clicked, 1)
        self.assertEqual(unsafe_primary.clicked, 0)
        self.assertEqual(unsafe_only_btn.clicked, 0)

    async def test_dismiss_ai_study_popups_handles_refresh_popup(self):
        refresh_btn = FakeLocator(text="点击刷新", cls="btn primary")
        wxts_wrapper = FakeLocator(
            text="因网络连接问题，导致学习进度提交失败，请刷新页面后再学习。点击刷新",
            cls="el-dialog__wrapper wxtsPop",
            children={
                ".el-dialog__headerbtn": [],
                ".btn.primary": [refresh_btn],
            },
        )

        class RefreshPopupPage(FakePage):
            def locator(self, selector: str):
                if selector == ".el-dialog__wrapper.wxtsPop":
                    return FakeLocatorList([wxts_wrapper])
                return super().locator(selector)

        page = RefreshPopupPage([])
        logger = Mock()
        dismissed = await dismiss_ai_study_popups(page, logger)

        self.assertTrue(dismissed)
        self.assertEqual(refresh_btn.clicked, 1)
        page.wait_for_selector.assert_awaited()

    async def test_returns_time_limit_when_reached_during_video(self):
        vid1 = make_card("1.mp4", is_video=True, done=False, data_id="501")
        vid2 = make_card("2.mp4", is_video=True, done=False, data_id="502")
        page = FakePage([vid1, vid2])
        lesson = FakeLocator(cls="clearfix video activeNode")
        config = SimpleNamespace(limitMaxTime=30)
        logger = Mock()
        playback_enabled = asyncio.Event()

        with (
            patch(
                "modules.ai_study_adapter._learn_ai_study_video",
                AsyncMock(return_value=(2.0, False, True)),
            ),
            patch("modules.ai_study_adapter.lesson_progress", AsyncMock(return_value=0)),
        ):
            paused, completed, reached_limit = await run_ai_study_lesson(
                page,
                time.time(),
                0.0,
                lesson,
                AI_STUDY_CATALOG,
                config,
                logger,
                playback_enabled,
                learning=True,
            )

        self.assertEqual(paused, 2.0)
        self.assertFalse(completed)
        self.assertTrue(reached_limit)
        self.assertEqual(vid2.clicked, 0)

    async def test_manual_lesson_switch_raises_lesson_changed_with_paused_time(self):
        vid = make_card("1.mp4", is_video=True, done=False, data_id="701")
        page = FakePage([vid])
        lesson = FakeLocator(cls="clearfix video", data_id="kp-1", text="知识点1")
        config = SimpleNamespace(limitMaxTime=0)
        logger = Mock()
        playback_enabled = asyncio.Event()
        playback_enabled.set()

        with (
            patch(
                "modules.ai_study_adapter._wait_for_duration",
                AsyncMock(return_value=(300.0, 5.5)),
            ),
            patch(
                "modules.ai_study_adapter.has_visible_verification",
                AsyncMock(return_value=False),
            ),
            patch(
                "modules.ai_study_adapter.has_visible_element",
                AsyncMock(return_value=False),
            ),
            patch(
                "modules.ai_study_adapter.FusionAdapter.skip_blocking_quizzes",
                AsyncMock(return_value=False),
            ),
            patch("modules.ai_study_adapter.lesson_progress", AsyncMock(return_value=20)),
            patch(
                "modules.ai_study_adapter.ensure_lesson_unchanged",
                AsyncMock(side_effect=LessonChanged),
            ),
        ):
            with self.assertRaises(LessonChanged) as ctx:
                await _learn_ai_study_video(
                    page,
                    time.time(),
                    0.0,
                    vid,
                    lesson,
                    AI_STUDY_CATALOG,
                    config,
                    logger,
                    playback_enabled,
                )
        self.assertEqual(ctx.exception.paused_time, 5.5)

    async def test_duration_sync_prevents_false_end_on_transition_tick(self):
        vid = make_card("2.mp4", is_video=True, done=False, data_id="801")
        page = FakePage([vid])

        def mark_done_on_pause():
            vid.children[RESOURCE_FINISH_SELECTOR] = [FakeLocator(text="已完成")]

        page.on_pause_callback = mark_done_on_pause
        lesson = FakeLocator(cls="clearfix video activeNode")
        config = SimpleNamespace(limitMaxTime=0)
        logger = Mock()
        playback_enabled = asyncio.Event()
        playback_enabled.set()

        # 首轮 duration 从旧视频 1055.4s 更新为新视频 960.2s，currentTime 仍停留在旧值 1055.0s -> 不应误判结束
        # 次轮 duration 稳定 960.2s，currentTime=960.0s -> 触发 pause 上报完成
        durations = iter([960.2, 960.2])
        times = iter([1055.0, 960.0])

        async def fake_video_attr(_page, attr):
            return next(durations) if attr == "duration" else next(times)

        with (
            patch(
                "modules.ai_study_adapter._wait_for_duration",
                AsyncMock(return_value=(1055.4, 0.0)),
            ),
            patch(
                "modules.ai_study_adapter.has_visible_verification",
                AsyncMock(return_value=False),
            ),
            patch(
                "modules.ai_study_adapter.has_visible_element",
                AsyncMock(return_value=False),
            ),
            patch(
                "modules.ai_study_adapter.FusionAdapter.skip_blocking_quizzes",
                AsyncMock(return_value=False),
            ),
            patch("modules.ai_study_adapter.lesson_progress", AsyncMock(return_value=50)),
            patch("modules.ai_study_adapter.get_video_attr", side_effect=fake_video_attr),
            patch("modules.course_playback.get_video_attr", side_effect=fake_video_attr),
            patch("modules.ai_study_adapter.show_course_progress"),
            patch("modules.ai_study_adapter.asyncio.sleep", AsyncMock()),
        ):
            _, completed, reached_limit = await _learn_ai_study_video(
                page,
                time.time(),
                0.0,
                vid,
                lesson,
                AI_STUDY_CATALOG,
                config,
                logger,
                playback_enabled,
            )

        self.assertTrue(completed)
        self.assertFalse(reached_limit)
        self.assertEqual(page.paused_calls, 1)

    async def test_skip_questions_loop_handles_ai_study_quizzes_and_topic_popup(self):
        page = Mock()
        page.url = "https://fusioncourseh5.zhihuishu.com/stuStudy/aiStudy?recruitAndCourseId=abc"
        page.wait_for_load_state = AsyncMock()
        page.query_selector_all = AsyncMock(return_value=[Mock(), Mock()])

        event_loop = asyncio.Event()
        playback_enabled = asyncio.Event()
        playback_enabled.set()
        config = SimpleNamespace(enableZhidaoQuiz=False)

        # 第一轮命中 AI 随堂练习，第二轮命中 .topic-title 弹题，第三轮关闭退出
        skip_calls = {"n": 0}

        async def fake_skip_blocking(_pg, config=None):
            skip_calls["n"] += 1
            if skip_calls["n"] == 1:
                return True
            if skip_calls["n"] == 2:
                return False
            raise TargetClosedError("done")

        with (
            patch("modules.tasks.asyncio.sleep", AsyncMock()),
            patch(
                "modules.tasks.FusionAdapter.skip_blocking_quizzes",
                side_effect=fake_skip_blocking,
            ) as skip_blocking_mock,
            patch(
                "modules.tasks.has_visible_element",
                AsyncMock(side_effect=[True, False]),
            ),
            patch(
                "modules.tasks.click_intercepted_answers",
                AsyncMock(return_value=True),
            ) as intercept_mock,
        ):
            await _skip_questions_loop(
                page, event_loop, playback_enabled, config=config, interceptor=Mock()
            )

        self.assertEqual(skip_blocking_mock.await_count, 3)
        intercept_mock.assert_awaited_once()
        self.assertTrue(event_loop.is_set())

    def test_url_router_recognizes_ai_study_course_url_for_assessment_stage(self):
        parsed = parse_url(
            "https://fusioncourseh5.zhihuishu.com/stuStudy/aiStudy?recruitAndCourseId=abc123"
        )
        self.assertEqual(parsed, {"kind": KIND_COURSE, "recruitAndCourseId": "abc123"})


if __name__ == "__main__":
    unittest.main()
