import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from playwright.async_api import TimeoutError

from modules.course_runner import (
    CourseOutcome,
    _read_video_snapshot,
    _wait_for_video_transition,
    run_course,
)
from modules.lesson_navigation import AI_STUDY_CATALOG, LEGACY_CATALOG


class CourseRunnerTests(unittest.IsolatedAsyncioTestCase):
    async def test_waits_for_restored_catalog_and_skips_late_completed_lesson(self):
        ready = False
        pending_done = False
        page = Mock()
        page.is_closed = Mock(return_value=False)

        async def wait_for_selector(selector, **kwargs):
            nonlocal ready
            if selector == LEGACY_CATALOG.active:
                ready = True

        page.wait_for_selector = AsyncMock(side_effect=wait_for_selector)
        page.wait_for_timeout = AsyncMock()
        finished = Mock(key="finished", click=AsyncMock())
        pending = Mock(key="pending", click=AsyncMock())

        async def filtered(*args, **kwargs):
            self.assertTrue(ready, "Filtering must wait for restored progress")
            # A lesson can become complete after the initial catalog scan.
            return [finished, pending]

        async def progress(lesson, catalog):
            if lesson is finished or pending_done:
                return 100
            return 50

        async def learn(*args, **kwargs):
            nonlocal pending_done
            pending_done = True
            return (0, True, False)

        with (
            patch("modules.course_runner.get_filtered_class", side_effect=filtered),
            patch("modules.course_runner.lesson_progress", side_effect=progress),
            patch(
                "modules.course_runner.lesson_key",
                AsyncMock(side_effect=lambda lesson, _: lesson.key),
            ),
            patch(
                "modules.course_runner.active_lesson",
                AsyncMock(return_value=None),
            ),
            patch(
                "modules.course_runner.get_lesson_name",
                AsyncMock(return_value="Pending"),
            ),
            patch(
                "modules.course_runner.wait_for_lesson_active",
                AsyncMock(return_value=True),
            ),
            patch(
                "modules.course_runner.learn_lesson",
                AsyncMock(side_effect=learn),
            ) as learn_mock,
        ):
            result = await run_course(
                page, LEGACY_CATALOG, Mock(limitMaxTime=0), Mock(), asyncio.Event()
            )

        self.assertIs(result, CourseOutcome.COMPLETED)
        finished.click.assert_not_awaited()
        pending.click.assert_awaited_once()
        learn_mock.assert_awaited_once()

    async def test_unrestored_catalog_does_not_start_switching_lessons(self):
        page = Mock()
        page.is_closed = Mock(return_value=False)
        page.wait_for_selector = AsyncMock(
            side_effect=[None, TimeoutError("Catalog did not restore selection")]
        )
        with patch("modules.course_runner.get_filtered_class", AsyncMock()) as filtered:
            result = await run_course(
                page, LEGACY_CATALOG, Mock(limitMaxTime=0), Mock(), asyncio.Event()
            )

        self.assertIs(result, CourseOutcome.FAILED)
        filtered.assert_not_awaited()

    async def test_completed_course_is_skipped_when_review_mode_is_off(self):
        page = Mock()
        page.is_closed = Mock(return_value=False)
        page.wait_for_selector = AsyncMock()
        page.wait_for_timeout = AsyncMock()
        lesson = Mock(key="completed", click=AsyncMock())
        with (
            patch(
                "modules.course_runner.get_filtered_class",
                AsyncMock(side_effect=[[], [lesson]]),
            ),
            patch("modules.course_runner.review_lesson", AsyncMock()) as review,
            patch("modules.course_runner.learn_lesson", AsyncMock()) as learn,
        ):
            result = await run_course(
                page,
                LEGACY_CATALOG,
                Mock(limitMaxTime=0, reviewMode=False),
                Mock(),
                asyncio.Event(),
            )

        self.assertIs(result, CourseOutcome.COMPLETED)
        lesson.click.assert_not_awaited()
        review.assert_not_awaited()
        learn.assert_not_awaited()

    async def test_review_mode_still_plays_completed_lessons(self):
        page = Mock()
        page.is_closed = Mock(return_value=False)
        page.wait_for_selector = AsyncMock()
        page.wait_for_timeout = AsyncMock()
        lesson = Mock(key="completed", click=AsyncMock())
        with (
            patch(
                "modules.course_runner.get_filtered_class",
                AsyncMock(side_effect=[[lesson], [lesson], [lesson]]),
            ),
            patch("modules.course_runner.lesson_progress", AsyncMock(return_value=100)),
            patch(
                "modules.course_runner.lesson_key",
                AsyncMock(side_effect=lambda row, _: row.key),
            ),
            patch(
                "modules.course_runner.active_lesson",
                AsyncMock(return_value=None),
            ),
            patch(
                "modules.course_runner.get_lesson_name",
                AsyncMock(return_value="Completed"),
            ),
            patch(
                "modules.course_runner.wait_for_lesson_active",
                AsyncMock(return_value=True),
            ),
            patch(
                "modules.course_runner.review_lesson",
                AsyncMock(return_value=(0, True, False)),
            ) as review,
        ):
            result = await run_course(
                page,
                LEGACY_CATALOG,
                Mock(limitMaxTime=0, reviewMode=True),
                Mock(),
                asyncio.Event(),
            )

        self.assertIs(result, CourseOutcome.COMPLETED)
        lesson.click.assert_awaited_once()
        review.assert_awaited_once()

    async def test_review_mode_loops_until_time_limit_is_reached(self):
        page = Mock()
        page.is_closed = Mock(return_value=False)
        page.wait_for_selector = AsyncMock()
        page.wait_for_timeout = AsyncMock()
        lesson = Mock(key="completed", click=AsyncMock())
        review_calls = 0

        async def fake_review(*args, **kwargs):
            nonlocal review_calls
            review_calls += 1
            if review_calls == 1:
                return (0, True, False)
            return (0, False, True)

        with (
            patch(
                "modules.course_runner.get_filtered_class",
                AsyncMock(return_value=[lesson]),
            ),
            patch("modules.course_runner.lesson_progress", AsyncMock(return_value=100)),
            patch(
                "modules.course_runner.lesson_key",
                AsyncMock(side_effect=lambda row, _: row.key),
            ),
            patch(
                "modules.course_runner.active_lesson",
                AsyncMock(return_value=None),
            ),
            patch(
                "modules.course_runner.get_lesson_name",
                AsyncMock(return_value="Completed"),
            ),
            patch(
                "modules.course_runner.wait_for_lesson_active",
                AsyncMock(return_value=True),
            ),
            patch(
                "modules.course_runner.elapsed_minutes",
                return_value=5.0,
            ),
            patch(
                "modules.course_runner.review_lesson",
                AsyncMock(side_effect=fake_review),
            ) as review,
        ):
            result = await run_course(
                page,
                LEGACY_CATALOG,
                Mock(limitMaxTime=30, reviewMode=True),
                Mock(),
                asyncio.Event(),
            )

        self.assertIs(result, CourseOutcome.TIME_LIMIT)
        self.assertEqual(review.await_count, 2)

    async def test_task_monitor_skips_cancelled_tasks_without_raising(self):
        from modules.tasks import task_monitor

        async def _sleeper():
            await asyncio.sleep(60)

        t = asyncio.create_task(_sleeper())
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        # 取消后的任务已完成且 cancelled()==True，task_monitor 不应抛出 CancelledError
        await task_monitor([t])

    async def test_batch_catalog_status_single_evaluate_all(self):
        from modules.lesson_navigation import WISDOM_CATALOG, batch_catalog_status

        locator = Mock()
        locator.evaluate_all = AsyncMock(
            return_value=[
                {"key": '[0,"id-1","第一节"]', "finished": True, "rawProgress": 100},
                {"key": '[1,"id-2","第二节"]', "finished": False, "rawProgress": "42%"},
            ]
        )
        page = Mock()
        page.locator = Mock(return_value=locator)
        statuses = await batch_catalog_status(page, WISDOM_CATALOG)
        self.assertEqual(
            statuses,
            [('[0,"id-1","第一节"]', 100), ('[1,"id-2","第二节"]', 42)],
        )
        locator.evaluate_all.assert_awaited_once()

    async def test_video_transition_waits_until_src_or_duration_changes(self):
        page = Mock()
        page.is_closed = Mock(return_value=False)
        snapshots = [
            ("https://v/old.mp4", 100.0),
            ("https://v/old.mp4", 100.0),
            ("https://v/new.mp4", 100.0),
        ]
        with (
            patch(
                "modules.course_runner._read_video_snapshot",
                AsyncMock(side_effect=snapshots),
            ) as read_snap,
            patch("modules.course_runner.asyncio.sleep", AsyncMock()),
        ):
            await _wait_for_video_transition(page, ("https://v/old.mp4", 100.0), timeout_s=3.0)
        self.assertEqual(read_snap.await_count, 3)

    async def test_video_transition_handles_duration_change_and_timeout_gracefully(self):
        page = Mock()
        page.is_closed = Mock(return_value=False)
        # duration 变化应立即返回
        with (
            patch(
                "modules.course_runner._read_video_snapshot",
                AsyncMock(side_effect=[("https://v/same.mp4", 100.0), ("https://v/same.mp4", 120.0)]),
            ) as read_snap,
            patch("modules.course_runner.asyncio.sleep", AsyncMock()),
        ):
            await _wait_for_video_transition(page, ("https://v/same.mp4", 100.0), timeout_s=3.0)
        self.assertEqual(read_snap.await_count, 2)

        # 超时时平滑结束不报错
        clock = {"now": 0.0}

        def read_clock():
            return clock["now"]

        async def advance(_s):
            clock["now"] += 1.0

        with (
            patch(
                "modules.course_runner._read_video_snapshot",
                AsyncMock(return_value=("https://v/same.mp4", 100.0)),
            ),
            patch("modules.course_runner.time.monotonic", side_effect=read_clock),
            patch("modules.course_runner.asyncio.sleep", side_effect=advance),
        ):
            await _wait_for_video_transition(page, ("https://v/same.mp4", 100.0), timeout_s=1.5)

    async def test_read_video_snapshot_handles_non_finite_duration(self):
        page = Mock()
        page.evaluate = AsyncMock(return_value={"src": "https://v/1.mp4", "duration": float("nan")})
        snap = await _read_video_snapshot(page)
        self.assertEqual(snap, ("https://v/1.mp4", 0.0))

    async def test_active_lesson_skips_video_snapshot_and_transition_wait(self):
        page = Mock()
        page.is_closed = Mock(return_value=False)
        page.wait_for_selector = AsyncMock()
        page.wait_for_timeout = AsyncMock()
        lesson = Mock(key="active_one", click=AsyncMock())
        done = False

        async def progress(_row, _cat):
            return 100 if done else 50

        async def learn(*_args, **_kwargs):
            nonlocal done
            done = True
            return (0, True, False)

        with (
            patch("modules.course_runner.get_filtered_class", AsyncMock(return_value=[lesson])),
            patch("modules.course_runner.lesson_progress", side_effect=progress),
            patch("modules.course_runner.lesson_key", AsyncMock(return_value="active_one")),
            patch("modules.course_runner.active_lesson", AsyncMock(return_value=lesson)),
            patch("modules.course_runner.lesson_is_active", AsyncMock(return_value=True)),
            patch(
                "modules.course_runner._read_video_snapshot",
                AsyncMock(return_value=("old.mp4", 100.0)),
            ) as snap_mock,
            patch("modules.course_runner._wait_for_video_transition", AsyncMock()) as wait_trans,
            patch("modules.course_runner.get_lesson_name", AsyncMock(return_value="Active")),
            patch("modules.course_runner.wait_for_lesson_active", AsyncMock(return_value=True)),
            patch("modules.course_runner.learn_lesson", AsyncMock(side_effect=learn)),
        ):
            result = await run_course(
                page, LEGACY_CATALOG, Mock(limitMaxTime=0), Mock(), asyncio.Event()
            )

        self.assertIs(result, CourseOutcome.COMPLETED)
        snap_mock.assert_not_awaited()
        wait_trans.assert_awaited_once_with(page, None)

    async def test_ai_study_catalog_dispatches_to_run_ai_study_lesson_and_dismisses_popups(self):
        page = Mock()
        page.is_closed = Mock(return_value=False)
        page.wait_for_selector = AsyncMock()
        page.wait_for_timeout = AsyncMock()
        lesson = Mock(key="kp1", click=AsyncMock())
        done = False
        gate = asyncio.Event()

        async def progress(_row, _cat):
            return 100 if done else 0

        async def fake_ai_study(pg, st, pb, les, cat, cfg, log, playback_ev, learning=True):
            nonlocal done
            # playback_enabled 应由 run_ai_study_lesson 内部管理，入口处未预先 set
            self.assertFalse(playback_ev.is_set())
            self.assertTrue(learning)
            done = True
            return (0.0, True, False)

        with (
            patch("modules.course_runner.get_filtered_class", AsyncMock(return_value=[lesson])),
            patch("modules.course_runner.lesson_progress", side_effect=progress),
            patch("modules.course_runner.lesson_key", AsyncMock(return_value="kp1")),
            patch("modules.course_runner.active_lesson", AsyncMock(return_value=None)),
            patch("modules.course_runner.lesson_is_active", AsyncMock(return_value=False)),
            patch("modules.course_runner._read_video_snapshot", AsyncMock(return_value=None)),
            patch("modules.course_runner.dismiss_course_popups", AsyncMock(return_value=[])),
            patch("modules.course_runner.dismiss_ai_study_popups", AsyncMock(return_value=False)) as dismiss_ai,
            patch("modules.course_runner.get_lesson_name", AsyncMock(return_value="知识点1")),
            patch("modules.course_runner.wait_for_lesson_active", AsyncMock(return_value=True)),
            patch("modules.course_runner.run_ai_study_lesson", AsyncMock(side_effect=fake_ai_study)) as ai_mock,
            patch("modules.course_runner.learn_lesson", AsyncMock()) as learn_mock,
        ):
            result = await run_course(
                page, AI_STUDY_CATALOG, Mock(limitMaxTime=0, reviewMode=False), Mock(), gate
            )

        self.assertIs(result, CourseOutcome.COMPLETED)
        dismiss_ai.assert_awaited()
        ai_mock.assert_awaited_once()
        learn_mock.assert_not_awaited()
