"""Compact geometry and the preview's event contract without a compositor."""
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_barwidth as width
import kittymux_peek as peek
import kittymux_pxbar as px
import kittymux_timers as timers


class Sizing(unittest.TestCase):
    def test_uses_whole_cells_including_margins_and_rounds_down_at_cap(self):
        for scale in (1, 4 / 3, 1.5, 2):
            for cell in range(5, 21):
                for margin in (0, 4, 8):
                    actual = width.rail_cells(cell, scale, margin) * cell + margin
                    self.assertLessEqual(actual, 56 * scale)
                    self.assertLess(actual - cell, 48 * scale)
                    if actual < 48 * scale:
                        self.assertGreater(actual + cell, 56 * scale)

    def test_rounding_follows_a_font_or_display_change(self):
        self.assertEqual([width.rail_cells(c, s) for c, s in ((8, 1), (11, 1), (11, 4/3), (10, 4/3))],
                         [6, 5, 6, 7])


class Pointer(unittest.TestCase):
    def setUp(self):
        self.state = NS(osw=1, layer=None, timer=None, row=0, pressed=False, ratio=(2, 2), width=96)
        self.fast = NS(remove_timer=Mock(), GLFW_PRESS=1, GLFW_RELEASE=0)
        rows = [NS(kind="tab", tab_id=i + 1, y0=80*i, y1=80*i+80) for i in range(2)]
        self.enterContext(patch.dict(sys.modules, {"kitty.fast_data_types": self.fast}))
        self.enterContext(patch.object(px._S, "windows", {1: dict(right=96, hits=rows, sig=((), None, 96, 360, 2))}))
        self.enterContext(patch.object(peek._RT, "windows", {1: self.state}))
        self.arm = self.enterContext(patch.object(timers, "add", side_effect=[7, 8]))
        self.show = self.enterContext(patch.object(peek, "show"))

    def move(self, x, y):
        peek.event(self.state, "CursorPos", (x, y))

    def test_moving_within_one_row_does_not_restart_dwell(self):
        self.move(22, 15)
        self.move(25, 19)
        self.arm.assert_called_once_with(peek.__name__, "ready", .35, False)
        self.move(25, 45)
        self.fast.remove_timer.assert_called_once_with(7)
        peek.ready(7)
        self.show.assert_not_called()
        peek.ready(8)
        self.show.assert_called_once_with(self.state)
        self.assertIsNone(self.state.timer)

    def test_open_card_changes_rows_without_another_timer(self):
        self.state.layer = layer = Mock()
        self.state.row = 1
        self.move(24, 60)
        layer.finish.assert_called_once()
        self.assertEqual(self.state.row, 2)
        self.show.assert_called_once()
        self.arm.assert_not_called()

    def test_drag_never_opens_a_card_and_leaving_cancels_a_pending_one(self):
        self.move(24, 10)
        self.move(49, 10)
        self.fast.remove_timer.assert_called_once_with(7)
        peek.event(self.state, "MouseButton", (0, 1, 0))
        self.move(24, 60)
        peek.event(self.state, "MouseButton", (0, 0, 0))
        peek.ready(7)
        self.assertEqual(self.arm.call_count, 1)
        self.show.assert_not_called()

    def test_drop_spans_are_absolute_even_on_a_fresh_tab_bar(self):
        bar = NS(is_vertical=True, os_window_id=1, window_geometry=NS(top=9))
        drop = px.make_drop_spans(lambda *args: (0, []))
        self.assertEqual(drop(bar, 10, 95), (95, [(1, 0, 80), (2, 80, 160)]))

    def test_middle_click_and_cross_share_the_guard_and_release_identity(self):
        with patch.object(px, "close_tab") as close, patch.object(px, "cross_shown", return_value=True):
            px.middle_click(None, 1, 40, 12, 1)
            px.middle_click(None, 1, 40, 90, 0)
            close.assert_not_called()
            px.middle_click(None, 1, 40, 12, 1)
            px.middle_click(None, 1, 40, 12, 0)
            close.assert_called_once_with(None, 1)
            for x in range(52, 92):
                for y in range(40):
                    self.assertEqual(px.close_hit(1, x, y), 1)
            for x, y in [(48, 12), (52, 40), (92, 20)]:
                self.assertEqual(px.close_hit(1, x, y), 0)
