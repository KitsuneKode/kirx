"""Confirm closing a busy agent (Rex adoption): one line in the pane's title bar, the same key again closes."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_closeguard as G  # noqa: E402


class HeldTests(unittest.TestCase):
    def test_only_a_repeat_of_the_same_key_event_is_held(self):
        from types import ModuleType, SimpleNamespace
        from unittest.mock import patch
        import kittymux_held as H
        seen, kitty = [], ModuleType("kitty")

        def dispatch(mappings, ev):
            seen.append(H.held())
            if ev.action == 3:
                raise RuntimeError("a mapping failed")
            return True
        with patch.dict(sys.modules, {"kitty": kitty, "kitty.fast_data_types": SimpleNamespace(GLFW_REPEAT=2)}):
            run = H.wrap(dispatch)
            for action in (1, 2, 1):
                self.assertTrue(run(None, SimpleNamespace(action=action)))
            with self.assertRaises(RuntimeError):
                run(None, SimpleNamespace(action=3))
        self.assertEqual(seen, [False, True, False, False])
        self.assertFalse(H.held(), "a click after a held key is not held")


class GuardTests(unittest.TestCase):
    def setUp(self):
        G.clear()

    def test_busy_report_between_scans_still_asks(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        import time
        import kittymux_scan as scan
        import kittymux_psp as psp
        w = SimpleNamespace(id=73, as_text=lambda: "", is_focused=True, user_vars={},
                            program_status=SimpleNamespace(as_list=lambda: [{"state": "working", "app": "claude"}]))
        idle = {"state": "idle", "agent": "claude", "ts_scan": time.monotonic()}
        with (patch.object(scan, "agent_of", return_value="claude"),
              patch.object(scan, "_panes", return_value={}), patch.object(psp, "_SEEN", {}),
              patch.object(scan._RT, "book", {}),
              patch.object(scan._RT, "verdicts", {"73": idle}),
              patch.object(scan, "_journal_note"), patch.object(scan, "_checkpoint"),
              patch.object(scan, "_record"), patch.object(scan, "_flush")):
            self.assertEqual(G.window_states([w], closing=True)["73"], ("working", "claude"))

    def test_new_probe_cannot_clear_a_fresh_busy_verdict(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        import time
        import kittymux_scan as scan
        busy = {"state": "working", "agent": "claude", "ts_scan": time.monotonic()}
        with (patch.object(scan, "agent_of", return_value=None),
              patch.object(scan._RT, "verdicts", {"73": busy})):
            self.assertEqual(G.window_states([SimpleNamespace(id=73)], closing=True)["73"], ("working", "claude"))

    def test_drawing_the_bar_never_scans_a_pane(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        import kittymux_pxbar
        import kittymux_scan as scan
        wins = [SimpleNamespace(id=i, overlay_parent=None) for i in (71, 72)]

        def read(_window):
            return [["claude"]]
        with patch.object(scan, "poke") as poke:
            self.assertEqual(len(kittymux_pxbar.stack(wins, wins[0], read)), 1)
            self.assertIs(kittymux_pxbar.rail_lead(wins, read), wins[0])
            self.assertEqual(poke.call_count, 0)
            G.window_states(wins, closing=True)
            self.assertEqual(poke.call_count, 2)

    def test_nothing_busy_closes_at_once(self):
        self.assertEqual(G.busy_windows({"1": "idle", "2": "done", "3": ""}, [1, 2, 3]), [])
        self.assertEqual(G.decide("window", 1, [], now=10.0), "close")

    def test_working_and_needs_you_are_busy(self):
        self.assertEqual(G.busy_windows({"1": "working", "2": "waiting", "3": "limited", "4": "error", "5": "done"}, [1, 2, 3, 4, 5]), [1, 2, 3])

    def test_a_busy_agent_asks_then_the_same_key_again_closes(self):
        self.assertEqual(G.decide("window", 7, [7], now=10.0), "ask")
        self.assertTrue(G.asking(7, now=11.0))
        self.assertFalse(G.asking(8, now=11.0))
        self.assertEqual(G.decide("window", 7, [7], now=12.0), "close")
        self.assertFalse(G.asking(7, now=12.1))

    def test_the_question_lapses(self):
        self.assertEqual(G.decide("window", 7, [7], now=10.0), "ask")
        self.assertFalse(G.asking(7, now=10.0 + G.CONFIRM_S + 0.01))
        self.assertEqual(G.decide("window", 7, [7], now=10.0 + G.CONFIRM_S + 0.01), "ask")   # asks again, never a silent close

    def test_another_target_or_kind_does_not_confirm(self):
        G.decide("window", 7, [7], now=10.0)
        self.assertEqual(G.decide("window", 8, [8], now=10.5), "ask")
        self.assertEqual(G.decide("tab", 8, [8], now=10.6), "ask")
        self.assertEqual(G.decide("tab", 8, [8], now=10.7), "close")

    def test_a_tab_asks_on_every_busy_pane(self):
        G.decide("tab", 3, [7, 9], now=10.0)
        self.assertTrue(G.asking(7, now=10.1) and G.asking(9, now=10.1))

    def test_the_lapse_timer_drops_an_expired_question_and_keeps_a_live_one(self):
        import time
        G.decide("window", 7, [7], now=time.monotonic() - G.CONFIRM_S - 1)
        G.set_text("q")
        G.lapse(1)                                              # no kitty here: the redraw is skipped, never raised
        self.assertEqual(G.text(), "")
        G.decide("window", 8, [8])
        G.lapse(2)
        self.assertTrue(G.asking(8))

    def test_an_idle_kitty_is_woken_to_take_the_question_away(self):
        import time
        from types import ModuleType, SimpleNamespace
        from unittest.mock import patch
        calls = []
        tm = SimpleNamespace(mark_tab_bar_dirty=lambda: calls.append("marked"))
        tab = SimpleNamespace(active_window=None, tab_manager_ref=lambda: tm)
        window = SimpleNamespace(tabref=lambda: tab, update_title_bar=lambda is_active: None)
        fast = SimpleNamespace(get_boss=lambda: SimpleNamespace(window_id_map={7: window}), wakeup_main_loop=lambda: calls.append("woken"))
        G.decide("window", 7, [7], now=time.monotonic() - G.CONFIRM_S - 1)
        with patch.dict(sys.modules, {"kitty": ModuleType("kitty"), "kitty.fast_data_types": fast}):
            G.lapse(1)
        self.assertEqual(calls, ["marked", "woken"])

    def test_the_question_is_one_line_and_names_the_key(self):
        q = G.question("Claude Code", "working", "ctrl+shift+w")
        self.assertEqual(q, "Close Claude Code? It is working · ctrl+shift+w again")
        self.assertNotIn("\n", q)
        t = G.question("Codex", "waiting", "ctrl+shift+q", "tab", others=1)
        self.assertEqual(t, "Close this tab? Codex (+1 more): it needs you · ctrl+shift+q again")
        self.assertIn("this agent", G.question("", "working", "x"))


if __name__ == "__main__":
    unittest.main()
