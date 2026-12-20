import asyncio
import unittest
from unittest import mock

from modules import slider


class _Mouse:
    def __init__(self, state):
        self.state = state
        self.x = 0.0
        self.y = 0.0
        self.pressed = False
        self.ups = 0

    async def move(self, x, y):
        self.x = float(x)
        self.y = float(y)
        if self.pressed:
            self.state["piece_x"] = self.state["piece_x0"] + self.state["ratio"] * (
                self.x - self.state["start_x"]
            )

    async def down(self):
        self.pressed = True

    async def up(self):
        self.ups += 1
        self.pressed = False


class _FakeLocator:
    def __init__(self, box_fn):
        self._box_fn = box_fn

    @property
    def first(self):
        return self

    async def count(self):
        return 1

    def nth(self, index):
        return self

    async def is_visible(self):
        return True

    async def bounding_box(self):
        return self._box_fn()


class _FakeDragTarget:
    def __init__(self, ratio=0.939, piece_x0=200.0):
        self.state = {
            "piece_x": piece_x0,
            "piece_x0": piece_x0,
            "ratio": ratio,
            "start_x": 120.0,
        }
        self.mouse = _Mouse(self.state)
        self.piece_available = True

    def locator(self, selector):
        if selector == slider.YIDUN_SLIDER_SELECTOR:
            return _FakeLocator(
                lambda: {"x": 100.0, "y": 200.0, "width": 40.0, "height": 30.0}
            )
        if selector == slider.YIDUN_BLOCK_SELECTOR:
            return _FakeLocator(
                lambda: (
                    {
                        "x": self.state["piece_x"],
                        "y": 100.0,
                        "width": 75.0,
                        "height": 75.0,
                    }
                    if self.piece_available
                    else None
                )
            )
        raise AssertionError(f"unexpected selector: {selector}")


class ClosedLoopDragTests(unittest.TestCase):
    def test_drag_corrects_piece_onto_gap_before_release(self):
        target = _FakeDragTarget(ratio=0.939, piece_x0=200.0)
        target_piece_x = 200.0 + 276.67
        slider_el = target.locator(slider.YIDUN_SLIDER_SELECTOR)
        with mock.patch.object(slider.asyncio, "sleep", new=mock.AsyncMock()):
            asyncio.run(
                slider.drag_slider_to_target(target, slider_el, 305.5, target_piece_x)
            )
        self.assertEqual(target.mouse.ups, 1)
        self.assertFalse(target.mouse.pressed)
        # 无修正时落点约为 486.9(偏 +10.2px), 闭环修正后应收敛到目标附近
        self.assertAlmostEqual(target.state["piece_x"], target_piece_x, delta=0.5)

    def test_drag_releases_even_when_piece_position_unavailable(self):
        target = _FakeDragTarget()
        target.piece_available = False
        slider_el = target.locator(slider.YIDUN_SLIDER_SELECTOR)
        with mock.patch.object(slider.asyncio, "sleep", new=mock.AsyncMock()):
            asyncio.run(
                slider.drag_slider_to_target(target, slider_el, 150.0, 400.0)
            )
        self.assertEqual(target.mouse.ups, 1)
        self.assertFalse(target.mouse.pressed)

    def test_solve_yidun_passes_absolute_target_x(self):
        captured = {}

        async def _fake_move(_target, distance, bias=slider.GAP_BIAS_PX, target_piece_x=None):
            captured["distance"] = distance
            captured["bias"] = bias
            captured["target_piece_x"] = target_piece_x

        with (
            mock.patch.object(slider, "_wait_puzzle_ready", new=mock.AsyncMock()),
            mock.patch.object(
                slider,
                "_measure_yidun_puzzle",
                new=mock.AsyncMock(return_value=(120.0, 30.0, 132.4, True, 0.3)),
            ),
            mock.patch.object(
                slider,
                "_optional_box",
                new=mock.AsyncMock(
                    return_value={"x": 440.0, "y": 200.0, "width": 400.0, "height": 200.0}
                ),
            ),
            mock.patch.object(slider, "move_slider", side_effect=_fake_move),
            mock.patch.object(
                slider, "_wait_verify_result", new=mock.AsyncMock(return_value=True)
            ),
        ):
            ok = asyncio.run(slider.solve_yidun(object(), [None, None], max_attempts=1))
        self.assertTrue(ok)
        self.assertAlmostEqual(captured["target_piece_x"], 560.0, places=2)
        self.assertAlmostEqual(captured["distance"], 132.4, places=2)
        self.assertEqual(captured["bias"], 0.0)


if __name__ == "__main__":
    unittest.main()
