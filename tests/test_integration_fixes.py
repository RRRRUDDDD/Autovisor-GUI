import asyncio
import http.client
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import Autovisor
import backend_server
from modules import (
    ai_smart,
    ai_smart_mastery,
    auth_flow,
    configs,
    login,
    notifier,
    slider,
    utils,
    window_control,
    window_hotkey,
    zhs_api,
)
from modules.backend import state_reducer
from modules.browser import BrowserSession, PlaywrightKeeper
from modules.quiz_dom import TargetClosedError
from modules.stages import ai_smart_stage, zhidao_assessment as za
from tests.test_window_control import _FakePage, _FakeWin32Backend


class _FakeLog:
    def __init__(self):
        self.infos = []
        self.warns = []
        self.errors = []
        self.events = []

    def info(self, msg, **_kw):
        self.infos.append(msg)

    def warn(self, msg, **_kw):
        self.warns.append(msg)

    def error(self, msg, **_kw):
        self.errors.append(msg)

    def debug(self, *_a, **_kw):
        pass

    def section(self, *_a, **_kw):
        pass

    def event(self, name, **fields):
        self.events.append((name, fields))

    def log_exception(self, msg, exc, **_kw):
        self.errors.append(f"{msg}: {exc}")

    def summarize_exception(self, exc):
        return f"{type(exc).__name__}: {exc}"


class QmsgNotifierFixesTests(unittest.TestCase):
    def test_sanitize_preserves_chinese_after_url_and_sanitizes_two_label_domain(self):
        raw = "请访问 https://login.zhihuishu.com/login?x=1&y=2，然后手动登录 zhihuishu.com 或 192.168.1.10。"
        cleaned = notifier.Qmsg._sanitize_message(raw)
        self.assertIn("网页(login·zhihuishu·com)", cleaned)
        self.assertIn("，然后手动登录 ", cleaned)
        self.assertIn("zhihuishu·com", cleaned)
        self.assertIn("[IP已省略]", cleaned)
        self.assertNotIn("https://", cleaned)
        self.assertNotIn("?x=1", cleaned)

    def test_status_url_supports_group_and_jgroup_endpoints(self):
        for path in (
            "/send/abc123",
            "/jsend/abc123",
            "/group/abc123",
            "/jgroup/abc123",
            "/v3/jgroup/abc123",
        ):
            svc = notifier.Qmsg()
            svc.url = f"https://qmsg.zendee.cn{path}"
            self.assertEqual(
                svc._status_url(), "https://qmsg.zendee.cn/v3/msg/status/abc123"
            )

    def test_poll_delivery_status_ignores_bool_and_handles_string_and_success_false(self):
        svc = notifier.Qmsg()
        svc.url = "https://qmsg.zendee.cn/send/key1"
        responses = [
            mock.Mock(json=lambda: {"success": True, "data": True}),
            mock.Mock(json=lambda: {"success": True, "data": "2"}),
        ]
        for r in responses:
            r.raise_for_status = lambda: None
        with (
            mock.patch.object(notifier.time, "sleep"),
            mock.patch.object(notifier.requests, "get", side_effect=responses),
        ):
            self.assertEqual(svc._poll_delivery_status(100), 2)

        fail_resp = mock.Mock(json=lambda: {"success": False, "data": 1})
        fail_resp.raise_for_status = lambda: None
        with (
            mock.patch.object(notifier.time, "sleep"),
            mock.patch.object(notifier.requests, "get", return_value=fail_resp),
        ):
            self.assertEqual(svc._poll_delivery_status(101), -1)

    def test_status_2_fallback_does_not_resend_rejected_clean_message_on_retry(self):
        log = _FakeLog()
        svc = notifier.Qmsg(logger=log)
        svc.config_set({"provider": "Qmsg", "url": "https://qmsg.zendee.cn/send/key1"})
        svc.init_notification()
        sent_msgs = []
        ids = iter([10, 20, 30])

        def _fake_post(_url, **kwargs):
            sent_msgs.append(kwargs["params"]["msg"])
            resp = mock.Mock()
            resp.raise_for_status = lambda: None
            current_id = next(ids)
            resp.json = lambda msg_id=current_id: {"success": True, "data": msg_id}
            return resp

        poll_results = {10: 2, 20: -1, 30: 1}
        with (
            mock.patch.object(notifier.time, "sleep"),
            mock.patch.object(notifier.requests, "post", side_effect=_fake_post),
            mock.patch.object(
                svc,
                "_poll_delivery_status",
                side_effect=lambda mid: poll_results[mid],
            ),
        ):
            ok = svc.send("原始消息 https://a.com", attempts=2)

        self.assertTrue(ok)
        # 第一次发原消息(id=10, status=2)，降级发 fallback(id=20, status=-1)，
        # 第二次尝试只重试 fallback(id=30, status=1)，不得重发已拦截的 clean 消息
        self.assertEqual(len(sent_msgs), 3)
        self.assertEqual(sent_msgs[1], notifier.Qmsg._FALLBACK_MESSAGE)
        self.assertEqual(sent_msgs[2], notifier.Qmsg._FALLBACK_MESSAGE)
        # 异步投递确认前不得出现矛盾的成功日志
        self.assertEqual(
            sum(1 for msg in log.infos if "Qmsg酱通知发送成功" in msg), 1
        )


class InteractiveCaptchaGuardAndLoginFixesTests(unittest.IsolatedAsyncioTestCase):
    async def test_interactive_guard_does_not_raise_captcha_blocked(self):
        log = _FakeLog()

        class _Page:
            url = "https://login.zhihuishu.com/"

        first = asyncio.create_task(asyncio.sleep(0, result=False))
        await first
        with (
            mock.patch.object(auth_flow, "_get_logger", return_value=log),
            mock.patch.object(
                auth_flow, "captcha_visible", new=mock.AsyncMock(return_value=True)
            ),
            mock.patch.object(
                auth_flow,
                "_detect_unsupported_captcha",
                new=mock.AsyncMock(return_value="易盾「短信验证」"),
            ),
        ):
            await auth_flow._guard_login_captcha(
                _Page(),
                None,
                first_task=first,
                config=SimpleNamespace(username="u", password="p"),
                poll_seconds=0.01,
                fail_fast=False,
            )
        self.assertTrue(any(name == "人工介入" for name, _ in log.events))

    async def test_guard_cancels_inner_captcha_round_on_cancel(self):
        cancelled = False

        async def _slow_round(_page, _modules):
            nonlocal cancelled
            try:
                await asyncio.sleep(60)
                return True
            except asyncio.CancelledError:
                cancelled = True
                raise

        class _Page:
            url = "https://login.zhihuishu.com/"

        with (
            mock.patch.object(auth_flow, "_get_logger", return_value=_FakeLog()),
            mock.patch.object(
                auth_flow, "captcha_visible", new=mock.AsyncMock(return_value=True)
            ),
            mock.patch.object(
                auth_flow,
                "_detect_unsupported_captcha",
                new=mock.AsyncMock(return_value=None),
            ),
            mock.patch.object(auth_flow, "_run_captcha_round", side_effect=_slow_round),
        ):
            guard = asyncio.create_task(
                auth_flow._guard_login_captcha(
                    _Page(), None, max_rounds=3, poll_seconds=0.01
                )
            )
            await asyncio.sleep(0.05)
            guard.cancel()
            await asyncio.gather(guard, return_exceptions=True)

        self.assertTrue(cancelled)

    async def test_perform_password_login_reraises_target_closed_error(self):
        submit = mock.MagicMock()
        submit.click = mock.AsyncMock(side_effect=TargetClosedError("Target closed"))
        field = mock.MagicMock()
        field.fill = mock.AsyncMock()
        page = mock.MagicMock()
        page.url = "https://login.zhihuishu.com/"
        page.wait_for_timeout = mock.AsyncMock()
        page.is_closed = mock.Mock(return_value=True)

        with (
            mock.patch.object(login, "wait_for_login_page_settled", new=mock.AsyncMock()),
            mock.patch.object(login, "_open_password_tab", new=mock.AsyncMock()),
            mock.patch.object(login, "accept_login_terms", new=mock.AsyncMock(return_value=True)),
            mock.patch.object(
                login, "_wait_login_field", new=mock.AsyncMock(side_effect=[field, field, submit])
            ),
        ):
            with self.assertRaises(TargetClosedError):
                await login.perform_password_login(page, "u", "p")

    def test_login_timeout_rejects_nan_and_inf(self):
        self.assertIsNone(
            auth_flow._resolve_login_timeout_ms(
                SimpleNamespace(login_timeout_seconds=float("nan"))
            )
        )
        self.assertIsNone(
            auth_flow._resolve_login_timeout_ms(
                SimpleNamespace(login_timeout_seconds=float("inf"))
            )
        )
        cfg = configs.Config.__new__(configs.Config)
        cfg._override_limit_speed = None
        cfg._override_limit_max_time = None
        cfg.login_timeout_seconds = None
        for bad in (float("nan"), float("inf"), -1.0):
            with self.assertRaises(configs.ConfigError):
                cfg.apply_cli_overrides(SimpleNamespace(login_timeout=bad))


class SliderFixesTests(unittest.IsolatedAsyncioTestCase):
    async def test_drag_slider_releases_mouse_on_exception(self):
        class _BrokenMouse:
            def __init__(self):
                self.up_calls = 0

            async def move(self, _x, _y):
                if self.up_calls == 0:
                    raise RuntimeError("boom mid-drag")

            async def down(self):
                return None

            async def up(self):
                self.up_calls += 1

        mouse = _BrokenMouse()
        # Allow approach moves, fail during drag
        move_count = 0

        async def _move(_x, _y):
            nonlocal move_count
            move_count += 1
            if move_count >= 3:
                raise RuntimeError("boom mid-drag")

        mouse.move = _move
        target = SimpleNamespace(mouse=mouse)
        slider_el = SimpleNamespace(
            bounding_box=mock.AsyncMock(
                return_value={"x": 100.0, "y": 200.0, "width": 40.0, "height": 30.0}
            )
        )
        with (
            mock.patch.object(slider, "_jigsaw_left", new=mock.AsyncMock(return_value=200.0)),
            mock.patch.object(slider.asyncio, "sleep", new=mock.AsyncMock()),
            self.assertRaises(RuntimeError),
        ):
            await slider.drag_slider_to_target(target, slider_el, 100.0, 300.0)
        self.assertEqual(mouse.up_calls, 1)

    async def test_wait_verify_result_settle_near_deadline_and_zero_settle(self):
        # settle_ms=0 should return True immediately on first hidden check
        sleep_mock = mock.AsyncMock()
        with (
            mock.patch.object(slider, "_root_error_state", new=mock.AsyncMock(return_value=False)),
            mock.patch.object(slider, "_puzzle_visible", new=mock.AsyncMock(return_value=False)),
            mock.patch.object(slider.asyncio, "sleep", new=sleep_mock),
        ):
            ok = await slider._wait_verify_result(object(), timeout_ms=1000, settle_ms=0)
        self.assertTrue(ok)
        sleep_mock.assert_not_awaited()

        # Vanished just before deadline: should allow settle window to complete
        now = [0.0]

        def _mono():
            return now[0]

        async def _fake_sleep(dt):
            now[0] += dt

        async def _visible(_t):
            # Visible until t=0.85s, then vanishes (timeout=1.0s, settle=0.4s)
            return now[0] < 0.85

        with (
            mock.patch.object(slider.time, "monotonic", side_effect=_mono),
            mock.patch.object(slider.asyncio, "sleep", side_effect=_fake_sleep),
            mock.patch.object(slider, "_root_error_state", new=mock.AsyncMock(return_value=False)),
            mock.patch.object(slider, "_visible_tip", new=mock.AsyncMock(return_value="")),
            mock.patch.object(slider, "_puzzle_visible", side_effect=_visible),
        ):
            ok = await slider._wait_verify_result(object(), timeout_ms=1000, settle_ms=400)
        self.assertTrue(ok)


class CasEmptyCookieFilterTests(unittest.TestCase):
    def test_filters_empty_and_literal_quote_cas_cookies(self):
        raw = [
            {"name": "CASTGC", "value": "", "domain": "passport.zhihuishu.com", "path": "/cas/"},
            {"name": "CASTGC", "value": '""', "domain": "passport.zhihuishu.com", "path": "/cas/"},
            {"name": "CASTGC", "value": "''", "domain": ".zhihuishu.com", "path": "/cas/"},
            {"name": "CASPRIVACY", "value": "null", "domain": ".zhihuishu.com", "path": "/"},
            {"name": "CASTGC", "value": "TGT-VALID-123", "domain": ".zhihuishu.com", "path": "/"},
            {"name": "OTHER", "value": "", "domain": ".zhihuishu.com", "path": "/"},
        ]
        filtered = utils.filter_zhihuishu_cookies(raw)
        self.assertEqual([(c["name"], c["value"]) for c in filtered], [
            ("CASTGC", "TGT-VALID-123"),
            ("OTHER", ""),
        ])
        normalized = utils.normalize_zhihuishu_cookies(raw)
        self.assertEqual([(c["name"], c["value"]) for c in normalized], [
            ("CASTGC", "TGT-VALID-123"),
            ("OTHER", ""),
        ])

    def test_set_cookie_dict_drops_empty_cas_cookies(self):
        import requests

        jar = requests.cookies.RequestsCookieJar()
        zhs_api.set_cookie_dict(
            jar,
            {"name": "CASTGC", "value": "TGT-GOOD", "domain": ".zhihuishu.com", "path": "/"},
        )
        zhs_api.set_cookie_dict(
            jar,
            {"name": "CASTGC", "value": '""', "domain": "passport.zhihuishu.com", "path": "/cas/"},
        )
        zhs_api.set_cookie_dict(
            jar,
            {"name": "CASPRIVACY", "value": "", "domain": ".zhihuishu.com", "path": "/"},
        )
        items = [(c.name, c.value, c.path) for c in jar]
        self.assertEqual(items, [("CASTGC", "TGT-GOOD", "/")])


class WindowApiAndHotkeyTests(unittest.IsolatedAsyncioTestCase):
    def test_window_snapshot_unsupported_when_no_backend(self):
        page = _FakePage("课程")
        window_control.set_active_page(page, loop=object())
        try:
            with mock.patch.object(window_control, "_get_backend", return_value=None):
                snap = window_control.window_snapshot()
            self.assertFalse(snap["supported"])
            self.assertFalse(snap["available"])
            self.assertFalse(snap["hidden"])
            self.assertFalse(snap["foreground"])
        finally:
            window_control.clear_active_page(page)

    def test_http_api_window_validation_and_contract(self):
        token = "test-win-token"
        with tempfile.TemporaryDirectory() as tmp:
            mgr = backend_server.TaskManager(tmp)
            srv = backend_server.BackendHTTPServer(
                ("127.0.0.1", 0),
                backend_server.BackendRequestHandler,
                manager=mgr,
                token=token,
                app_version="test",
            )
            port = srv.server_address[1]
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            try:
                def _req(body):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request(
                        "POST",
                        "/api/window",
                        body=json.dumps(body),
                        headers={
                            "Content-Type": "application/json",
                            "X-Autovisor-Token": token,
                        },
                    )
                    resp = conn.getresponse()
                    data = json.loads(resp.read().decode("utf-8"))
                    conn.close()
                    return resp.status, data

                # 1. Invalid action rejected upfront with 400
                status, data = _req({"action": "bogus"})
                self.assertEqual(status, 400)
                self.assertFalse(data["ok"])
                self.assertIn("error", data)
                self.assertIn("supported", data)

                # 2. Unsupported platform returns 409 with supported=False & clear error
                with mock.patch.object(window_control, "_get_backend", return_value=None):
                    status, data = _req({"action": "hide"})
                self.assertEqual(status, 409)
                self.assertFalse(data["ok"])
                self.assertFalse(data["supported"])
                self.assertFalse(data["available"])
                self.assertIn("error", data)

                # 3. Valid hide/show toggle returns ok + full snapshot
                backend = _FakeWin32Backend()
                backend.get_foreground_hwnd = lambda: backend.hwnd
                backend.get_root_window = lambda h: h
                page = _FakePage("测试窗口")
                page.on_title_set = lambda title: setattr(backend, "window_title", title)
                window_control.set_active_page(page, loop=mgr._loop)
                try:
                    with mock.patch.object(window_control, "_get_backend", return_value=backend):
                        status, data = _req({"action": "hide"})
                        self.assertEqual(status, 200)
                        self.assertTrue(data["ok"])
                        self.assertTrue(data["supported"])
                        self.assertTrue(data["available"])
                        self.assertTrue(data["hidden"])
                        self.assertIn("foreground", data)

                        status, data = _req({"action": "toggle"})
                        self.assertEqual(status, 200)
                        self.assertTrue(data["ok"])
                        self.assertFalse(data["hidden"])
                finally:
                    window_control.clear_active_page(page)
            finally:
                srv.shutdown()
                srv.server_close()
                mgr.shutdown()

    async def test_auto_hide_watch_skips_attached_chrome_and_exits_on_target_closed(self):
        log = _FakeLog()
        cfg = SimpleNamespace(autoHideOnBlurSeconds=1, attach_existing_chrome=True)
        # Should return immediately without sleeping
        await asyncio.wait_for(
            window_control.auto_hide_watch(_FakePage(), cfg, log, poll_seconds=60),
            timeout=0.5,
        )

        # TargetClosedError should exit cleanly
        cfg2 = SimpleNamespace(autoHideOnBlurSeconds=1, attach_existing_chrome=False)
        with (
            mock.patch.object(window_control.sys, "platform", "win32"),
            mock.patch.object(window_control, "_get_backend", return_value=_FakeWin32Backend()),
            mock.patch.object(
                window_control,
                "get_browser_window",
                new=mock.AsyncMock(side_effect=TargetClosedError("closed")),
            ),
        ):
            await asyncio.wait_for(
                window_control.auto_hide_watch(_FakePage(), cfg2, log, poll_seconds=0.01),
                timeout=1.0,
            )

    def test_window_hotkey_peeks_message_queue_and_unregisters_cleanly(self):
        if sys.platform != "win32":
            self.skipTest("Win32 only")
        events = []
        quit_ev = threading.Event()

        class _FakeUser32:
            def __init__(self):
                self.RegisterHotKey = mock.Mock(return_value=1)
                self.UnregisterHotKey = mock.Mock(return_value=1)
                self.PeekMessageW = mock.Mock(side_effect=lambda *a: events.append("peek") or 0)
                self.PostThreadMessageW = mock.Mock(
                    side_effect=lambda tid, msg, wparam, lparam: (
                        events.append("post"),
                        quit_ev.set(),
                        1,
                    )[2]
                )

                def _get_msg(*_a):
                    events.append("get")
                    quit_ev.wait(timeout=2.0)
                    return 0

                self.GetMessageW = mock.Mock(side_effect=_get_msg)

        fake_u32 = _FakeUser32()
        with mock.patch.object(window_hotkey, "_create_user32_dll", return_value=fake_u32):
            hk = window_hotkey.WindowHotkey(object(), None, log=_FakeLog())
            self.assertTrue(hk.register())
            hk.unregister()

        self.assertIn("peek", events)
        self.assertIn("post", events)
        self.assertEqual(events[0], "peek")
        fake_u32.UnregisterHotKey.assert_called_once()


class MasteryMultiPassAndConfigTests(unittest.IsolatedAsyncioTestCase):
    async def test_multipass_mastery_dedups_recovered_and_tracks_errored_nodes(self):
        nodes = [
            {"nodeUid": "u1", "name": "恢复节点", "freeExam": 0},
            {"nodeUid": "u2", "name": "持续异常节点", "freeExam": 0},
        ]
        # Pass 1: u1 reads 50 -> run_mastery returns 60 (fail); u2 raises
        # Pass 2: u1 reads 100 (recovered!); u2 raises again
        read_seq = {
            "u1": [50.0, 100.0],
            "u2": [RuntimeError("net1"), RuntimeError("net2")],
        }

        async def _read(_page, url):
            uid = "u1" if "u1" in url else "u2"
            nxt = read_seq[uid].pop(0)
            if isinstance(nxt, Exception):
                raise nxt
            return nxt

        async def _run_mastery(*_a, **_kw):
            return {"mastery": 60.0, "attempts": 1}

        log = _FakeLog()
        with (
            mock.patch.object(ai_smart_mastery, "read_node_mastery", side_effect=_read),
            mock.patch.object(ai_smart_mastery, "run_mastery", side_effect=_run_mastery),
        ):
            summary = await ai_smart_mastery.run_course_mastery(
                object(),
                nodes,
                "c1",
                "cl1",
                cache=object(),
                logger=log,
                target=100,
                passes=2,
            )

        # u1 should appear ONLY in done (not duplicated in skipped+failed)
        self.assertEqual(len(summary["done"]), 1)
        self.assertEqual(summary["done"][0]["nodeUid"], "u1")
        self.assertEqual(summary["skipped"], [])
        # u2 should appear in failed with after=None
        self.assertEqual(len(summary["failed"]), 1)
        self.assertEqual(summary["failed"][0]["nodeUid"], "u2")
        self.assertIsNone(summary["failed"][0]["after"])

        done, total, free = ai_smart_stage._mastery_counts(summary, 100)
        self.assertEqual((done, total, free), (1, 2, 0))
        # processed in events must never exceed total_nodes
        for name, fields in log.events:
            if name == "掌握度进度":
                self.assertLessEqual(fields["已处理"], fields["总数"])

    def test_record_course_mastery_atomic_and_corrupt_json_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            target_file = data_dir / "course_mastery.json"
            target_file.write_text('["not-a-dict"]', encoding="utf-8")
            summary = {
                "done": [{"name": "A", "after": 100}],
                "failed": [],
                "skipped": [],
            }
            with mock.patch.object(
                ai_smart_stage,
                "get_runtime_path",
                return_value=str(target_file),
            ):
                ai_smart_stage._record_course_mastery(
                    "https://ai-smart-course-student-pro.zhihuishu.com/course/1",
                    summary,
                    100,
                    _FakeLog(),
                )
            data = json.loads(target_file.read_text(encoding="utf-8"))
            self.assertIsInstance(data, dict)
            self.assertIn(
                "https://ai-smart-course-student-pro.zhihuishu.com/course/1",
                data["courses"],
            )

    def test_config_defaults_and_state_reducer_clamp(self):
        self.assertIn("fullResourceRecheck = True", configs.CONFIG_TEMPLATE)
        self.assertIn("autoHideOnBlurSeconds = 0", configs.CONFIG_TEMPLATE)
        state = state_reducer.default_run_state()
        self.assertIs(state["criticalFailure"], False)
        self.assertEqual(state["criticalFailureReason"], "")
        state_reducer.apply_named_event(
            state, "掌握度进度", {"总数": 5, "已达标": 8}
        )
        self.assertEqual(state["masteryDone"], 5)
        self.assertEqual(state["progressDesc"], "掌握度达标 5/5")

    def test_last_run_summary_is_scoped_by_course_url(self):
        ai_smart._record_run_summary(
            {"A"}, set(), set(), course_url="https://example.test/course/1"
        )
        self.assertEqual(
            ai_smart.get_last_run_summary("https://example.test/course/1")[0], {"A"}
        )
        self.assertEqual(
            ai_smart.get_last_run_summary("https://example.test/course/2")[0], set()
        )


class PlaywrightKeeperAndExamCookieSyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_playwright_keeper_retention_and_close(self):
        exit_calls = []

        class _FakeManager:
            async def __aenter__(self):
                return "pw-obj"

            async def __aexit__(self, *_a):
                exit_calls.append(1)
                return False

        keeper = PlaywrightKeeper(lambda: _FakeManager())
        async with keeper as pw:
            self.assertEqual(pw, "pw-obj")
            keeper.keep_alive = True
        self.assertEqual(exit_calls, [])

        session = mock.MagicMock(spec=BrowserSession)
        session.close = mock.AsyncMock()
        Autovisor._retained_browser = (keeper, session)
        await Autovisor.close_retained_browser()
        session.close.assert_awaited_once()
        self.assertEqual(exit_calls, [1])
        self.assertIsNone(Autovisor._retained_browser)

    async def test_cookie_synced_after_exam_manual_verification(self):
        logger = _FakeLog()
        page = mock.MagicMock()
        page.context = mock.MagicMock()
        page.context.cookies = mock.AsyncMock(
            return_value=[{"name": "CASTGC", "value": "TGT-FRESH", "domain": ".zhihuishu.com"}]
        )
        client = mock.MagicMock()
        client.session = mock.MagicMock()
        exam_worker = mock.MagicMock()
        exam_worker.scan.return_value = [
            {
                "studentExamId": "S1",
                "examId": "E1",
                "examName": "期末考试",
                "courseId": "C1",
                "state": 2,
                "studentStartTime": "2026-01-01 00:00:00",
                "startTime": "2020-01-01 00:00:00",
                "endDate": "2099-12-31 23:59:59",
            }
        ]
        exam_worker.run.return_value = {
            "answered": 2,
            "submitted": True,
            "auto_submit": True,
            "needs_vision": False,
        }
        cfg = SimpleNamespace(
            enableHomeworkApi=False,
            enableFormalExamApi=True,
            enableAutoCaptcha=False,
            proxy="",
            reviewMode=False,
            homeworkThreshold=100,
            homeworkMaxRedo=3,
        )
        sync_mock = mock.MagicMock()
        with (
            mock.patch.object(
                za, "build_page_zhs_client", mock.AsyncMock(return_value=client)
            ),
            mock.patch.object(
                za,
                "resolve_zhidao_course_meta",
                return_value={
                    "recruitId": "R1",
                    "courseId": "C1",
                    "schoolId": "SCH1",
                    "courseName": "测试课程",
                },
            ),
            mock.patch(
                "modules.zhidao_exam_worker.ZhidaoExamWorker",
                return_value=exam_worker,
            ),
            mock.patch.object(
                Autovisor.quiz_page.llm, "conf", return_value={"auto_submit": True}
            ),
            mock.patch.object(Autovisor.quiz_page.llm, "enabled", return_value=True),
            mock.patch.object(
                za,
                "_wait_for_exam_manual_verification",
                new=mock.AsyncMock(return_value=True),
            ),
            mock.patch.object(za, "sync_zhs_client_cookies", sync_mock),
        ):
            summary = await Autovisor.run_zhidao_assessment_stage(
                page,
                "https://studyvideoh5.zhihuishu.com/stuStudy?recruitAndCourseId=abc",
                {"kind": "course", "recruitAndCourseId": "abc"},
                cfg,
                logger,
            )
        self.assertEqual(summary["exam"]["done"], 1)
        sync_mock.assert_called_once()

    def test_cli_suppresses_shutdown_on_exam_critical_failure(self):
        fake_log = _FakeLog()
        fake_log.console_debug = False
        fake_log.configure_from_config = lambda _cfg: None
        fake_log.context = lambda **_kw: None
        fake_log.save = lambda *_a, **_kw: None

        fake_cfg = SimpleNamespace(
            proxy="",
            course_urls=["https://studyvideoh5.zhihuishu.com/stuStudy?recruitAndCourseId=abc"],
            qr_login=True,
            shutdownOnComplete=True,
            login_timeout_seconds=120.0,
            apply_cli_overrides=lambda _args: None,
        )
        fake_notifier = SimpleNamespace(
            enabled=False,
            configured_channels=lambda: [],
            close=lambda: None,
        )
        fake_args = SimpleNamespace(
            debug=False,
            config="config.ini",
            course=None,
            fetch_courses=False,
            test_notify=False,
            import_cookies=None,
            clear_cache=False,
            write_config=False,
            check_browser=False,
            check_course=None,
        )

        async def _fake_main(cfg):
            cfg._critical_failure = True
            return True

        schedule_mock = mock.Mock()
        with (
            mock.patch.object(Autovisor, "logger", fake_log),
            mock.patch.object(Autovisor, "parse_args", return_value=fake_args),
            mock.patch.object(Autovisor, "print_banner"),
            mock.patch.object(Autovisor, "Logger", return_value=fake_log),
            mock.patch.object(Autovisor, "log_runtime_environment"),
            mock.patch.object(Autovisor, "log_runtime_config"),
            mock.patch.object(Autovisor.installer, "validate_python_version"),
            mock.patch.object(Autovisor, "ensure_config_files", return_value=[]),
            mock.patch.object(Autovisor, "Config", return_value=fake_cfg),
            mock.patch.object(Autovisor.Notifier, "from_config", return_value=fake_notifier),
            mock.patch.object(Autovisor.updater, "check_for_update"),
            mock.patch.object(Autovisor.quiz_page.llm, "reset_cache"),
            mock.patch.object(Autovisor.quiz_page.llm, "set_proxy"),
            mock.patch.object(Autovisor, "main", side_effect=_fake_main),
            mock.patch("modules.shutdown.ShutdownManager.schedule", schedule_mock),
        ):
            rc = Autovisor.cli()

        self.assertEqual(rc, 0)
        schedule_mock.assert_not_called()
        self.assertTrue(
            any("正式考试关键失败" in msg and "自动关机" in msg for msg in fake_log.warns)
        )


if __name__ == "__main__":
    unittest.main()
