import os
import sys
import time
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_focushist as F  # noqa: E402

ALL = lambda wid: True  # noqa: E731


class HistoryTest(unittest.TestCase):
    def walk(self, *ids):
        h = F.History()
        for i in ids:
            h.visit(i)
        return h

    def test_back_and_forward_walk_the_focus_order(self):
        h = self.walk(1, 2, 3)
        self.assertEqual(h.step(-1, ALL), 2)
        h.visit(2)                                  # kitty's focus event for the pane we moved to is not a new visit
        self.assertEqual(h.step(-1, ALL), 1)
        h.visit(1)
        self.assertIsNone(h.step(-1, ALL))          # the start: nothing moves
        self.assertEqual(h.step(1, ALL), 2)
        h.visit(2)
        self.assertEqual(h.step(1, ALL), 3)
        h.visit(3)
        self.assertIsNone(h.step(1, ALL))

    def test_focusing_something_new_while_back_drops_the_forward_part(self):
        h = self.walk(1, 2, 3)
        h.step(-1, ALL)
        h.visit(2)
        h.visit(4)
        self.assertEqual(h.ids, [1, 2, 4])
        self.assertIsNone(h.step(1, ALL))
        self.assertEqual(h.step(-1, ALL), 2)

    def test_a_focus_elsewhere_during_a_walk_is_a_real_visit(self):
        h = self.walk(1, 2, 3)
        h.step(-1, ALL)                             # walking to 2, but focus lands on 5 first (a click)
        h.visit(5)
        self.assertEqual(h.ids, [1, 2, 5])

    def test_a_pane_passed_through_on_a_tab_switch_is_not_kept(self):
        h = F.History()
        h.visit(1, 10.0)
        h.visit(2, 11.0)
        h.visit(3, 12.0)
        h.visit(2, 13.0)                            # kitty shows tab alpha's active pane for an instant…
        h.visit(1, 13.05)                           # …before the pane asked for
        self.assertEqual(h.ids, [1, 2, 3, 1])
        self.assertEqual(h.step(-1, ALL, 14.0), 3)
        h.visit(2, 14.01)                           # walking back across tabs passes through too
        h.visit(3, 14.02)
        self.assertEqual((h.ids, h.current()), ([1, 2, 3, 1], 3))
        self.assertEqual(h.step(1, ALL, 15.0), 1)

    def test_refocusing_the_same_pane_is_not_a_new_entry(self):
        h = self.walk(1, 1, 2, 2)
        self.assertEqual(h.ids, [1, 2])

    def test_dead_panes_are_skipped(self):
        h = self.walk(1, 2, 3)
        self.assertEqual(h.step(-1, lambda w: w != 2), 1)
        self.assertFalse(h.can(-1, ALL))

    def test_forget_keeps_the_cursor_and_merges_neighbours(self):
        h = self.walk(1, 2, 1, 3)
        h.forget(2)                                 # 1, 1 side by side: one entry
        self.assertEqual(h.ids, [1, 3])
        self.assertEqual(h.current(), 3)
        h.forget(3)                                 # the current pane closed: the cursor falls back
        self.assertEqual(h.current(), 1)
        h.forget(1)
        self.assertEqual((h.ids, h.current()), ([], None))

    def test_the_history_is_bounded(self):
        h = F.History(limit=5)
        for i in range(1, 20):
            h.visit(i)
        self.assertEqual(h.ids, [15, 16, 17, 18, 19])
        self.assertEqual(h.current(), 19)

    def test_a_hot_reload_keeps_the_history(self):
        old = types.SimpleNamespace(ids=[4, 5, 6], index=1)
        saved = F._RT.history
        try:
            F._RT.history = old
            h = F.history()
            self.assertIsInstance(h, F.History)
            self.assertEqual((h.ids, h.current()), ([4, 5, 6], 5))
        finally:
            F._RT.history = saved


class ClosedTest(unittest.TestCase):
    def test_newest_closed_pane_comes_back_first(self):
        closed = []
        closed = F.remember_closed(closed, {"cwd": "/a", "tab": 1}, 100.0)
        closed = F.remember_closed(closed, {"cwd": "/b", "tab": 2}, 200.0)
        rec, rest = F.take_closed(closed, 300.0)
        self.assertEqual(rec["cwd"], "/b")
        rec, rest = F.take_closed(rest, 300.0)
        self.assertEqual(rec["cwd"], "/a")
        self.assertEqual(F.take_closed(rest, 300.0), (None, []))

    def test_the_newest_close_comes_back_first_whichever_way_it_was_kept(self):
        from unittest.mock import Mock, patch
        import types
        import kittymux_undo as U
        boss = Mock()
        boss.tab_for_id.return_value = None
        boss.window_id_map = {}
        rec = {"cwd": "/", "tab": None, "near": None, "t": time.time()}
        for age, kept_first in ((-5, False), (5, True)):
            kept = types.SimpleNamespace(number=4, closed=rec["t"] + age)
            with self.subTest(kept_first=kept_first), patch.object(F._RT, "closed", [dict(rec)]), patch.object(U, "newest", return_value=kept), \
                    patch.object(U, "undo", return_value=True) as undo:
                boss.call_remote_control.reset_mock()
                self.assertTrue(F.reopen(boss))
                self.assertEqual((undo.called, boss.call_remote_control.called), (kept_first, not kept_first))

    def test_a_pane_that_ran_on_for_a_while_counts_from_its_close(self):
        out = F.remember_closed([], {"cwd": "/b"}, 20)
        out = F.remember_closed(out, {"cwd": "/a"}, 10)          # closed first, and its time to undo ended just now
        self.assertEqual([c["cwd"] for c in out], ["/a", "/b"])

    def test_a_pane_without_a_folder_is_not_remembered(self):
        self.assertEqual(F.remember_closed([], {"cwd": "", "tab": 1}, 1.0), [])

    def test_old_and_surplus_panes_are_dropped(self):
        closed = [{"cwd": f"/{i}", "t": 0.0} for i in range(3)]
        later = F.CLOSED_MAX_AGE_S + 10
        self.assertEqual(F.take_closed(closed, later), (None, []))
        many = []
        for i in range(F.CLOSED_MAX + 5):
            many = F.remember_closed(many, {"cwd": f"/{i}"}, float(i))
        self.assertEqual(len(many), F.CLOSED_MAX)
        self.assertEqual(many[-1]["cwd"], f"/{F.CLOSED_MAX + 4}")

    def test_launch_plan_goes_back_beside_its_neighbour(self):
        rec = {"cwd": "/home/u/code", "tab": 7, "near": 42}
        self.assertEqual(F.launch_plan(rec, True, True, True),
                         ["launch", "--cwd=/home/u/code", "--match=id:7", "--next-to=id:42", "--location=split"])
        self.assertEqual(F.launch_plan(rec, True, False, True), ["launch", "--cwd=/home/u/code", "--match=id:7"])
        self.assertEqual(F.launch_plan(rec, False, False, True), ["launch", "--cwd=/home/u/code", "--type=tab"])
        self.assertEqual(F.launch_plan(rec, False, False, False), ["launch", "--cwd=/home/u/code", "--type=os-window"])


class FakeWindow:
    def __init__(self, wid, overlay=False):
        self.id = wid
        self.overlay_parent = object() if overlay else None
        self.user_vars = {}
        self.destroyed = False
        self.watchers = types.SimpleNamespace(on_focus_change=[], on_close=[])


class KittySideTest(unittest.TestCase):
    def setUp(self):
        self.saved = (F._RT.history, list(F._RT.closed), dict(F._RT.cwds))
        F._RT.history, F._RT.closed, F._RT.cwds = None, [], {}

    def tearDown(self):
        F._RT.history, F._RT.closed, F._RT.cwds = self.saved

    def test_overlays_are_not_places_you_were(self):
        F.on_focus(None, FakeWindow(1), {"focused": True})
        F.on_focus(None, FakeWindow(9, overlay=True), {"focused": True})
        F.on_focus(None, FakeWindow(2), {"focused": False})
        self.assertEqual(F.history().ids, [1])

    def test_late_focus_callback_cannot_erase_forward_history(self):
        h = F.history()
        for wid in (1, 2, 3, 1):
            h.visit(wid)
        h.step(-1, ALL, 10)
        h.visit(3, 10)
        h.step(-1, ALL, 11)
        # The tab first showed 1, then focused 2. Kitty defers both
        # callbacks and the dwell interval has passed by delivery.
        transient = FakeWindow(1)
        transient.is_focused = False
        from unittest.mock import patch
        with patch.object(F.time, "monotonic", return_value=12):
            F.on_focus(None, transient, {"focused": True})
            F.on_focus(None, FakeWindow(2), {"focused": True})
        self.assertEqual(h.step(1, ALL), 3)

    def test_step_focuses_through_the_boss(self):
        wins = {1: FakeWindow(1), 2: FakeWindow(2)}
        moved = []
        boss = types.SimpleNamespace(window_id_map=wins, set_active_window=lambda wid, **kw: moved.append(wid))
        F.on_focus(boss, wins[1], {"focused": True})
        F.on_focus(boss, wins[2], {"focused": True})
        self.assertTrue(F.step(boss, -1))
        self.assertEqual(moved, [1])
        self.assertFalse(F.step(boss, -1))          # nothing before it: focus does not move
        self.assertEqual(moved, [1])

    def test_cwds_are_capped_when_windows_miss_on_close(self):
        from unittest import mock
        with mock.patch.object(F, "_cwd_of", side_effect=lambda w: f"/tmp/w-{w.id}"):
            for i in range(1, 400):
                F.on_focus(None, FakeWindow(i), {"focused": True})
        self.assertLessEqual(len(F._RT.cwds), 256)
        self.assertIn(399, F._RT.cwds)


if __name__ == "__main__":
    unittest.main()
