import json
import os
import sys
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_scan as KS  # noqa: E402
import kittymux_read  # noqa: E402
from test_scan import FakeWindow, ScanBase, PERMISSION  # noqa: E402


class ActivityScan(ScanBase):
    def test_explicit_working_message_is_filtered_and_private(self):
        w = FakeWindow(1, "claude", "")
        report = {"state": "working", "msg": "Editing sidebar.py", "t": time.time()}
        w.user_vars = {"kittymux_psp": json.dumps(report)}
        self.add(w)
        KS.scan_all()
        self.assertEqual(KS._RT.verdicts["1"].get("activity"), "Editing sidebar.py")
        for msg, expected in (("Working", None), ("Reading --password value", "Reading …")):
            w.user_vars["kittymux_psp"] = json.dumps(dict(report, msg=msg))
            KS.scan_all()
            self.assertEqual(KS._RT.verdicts["1"].get("activity"), expected)
        with mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY_PRIVATE": "1"}):
            KS.scan_all()
        self.assertNotIn("activity", KS._RT.verdicts["1"])

    def test_read_done_acknowledges_only_the_named_completion_without_focus(self):
        w = FakeWindow(7, "claude", "")
        w.user_vars = {"kittymux_psp": json.dumps({"state": "done", "t": time.monotonic()})}
        self.add(w, FakeWindow(8, "claude", PERMISSION))
        KS.scan_all()
        self.assertEqual(KS._RT.verdicts["7"]["state"], "done")
        with mock.patch.object(KS, "_ack_window") as ack:
            kittymux_read.mark_read([7, 8], done_only=True)
            ack.assert_called_once_with("7")
        KS.scan_all()
        self.assertEqual(KS._RT.verdicts["7"]["state"], "idle")
        self.assertEqual(KS._RT.verdicts["8"]["state"], "waiting")
        self.assertFalse(w.is_focused)


class ReorderTests(ScanBase):
    def test_a_click_extends_the_rest_and_a_message_does_not_move_a_row(self):
        import kittymux_groups as groups
        import kittymux_pxbar as px
        def section(state, msg):
            return groups.by_activity([groups.Row(1, "A", "web", state=state, pane=7, meta=msg)])
        old, new = section("waiting", "May I?"), section("working", "Reading")
        view = {}
        with mock.patch("kittymux_timers.add", return_value=11) as timer, mock.patch.object(px.time, "monotonic") as clock:
            clock.return_value = 1
            self.assertFalse(px._defer(view, old, section("waiting", "Really?")))
            self.assertTrue(px._defer(view, old, new))
            view["rest"] = 2
            clock.return_value = 1.6
            self.assertTrue(px._defer(view, old, new))
            timer.assert_called_once()
            clock.return_value = 2.1
            self.assertFalse(px._defer(view, old, new))


class WaitLabels(ScanBase):
    def test_only_a_known_wait_gets_a_label(self):
        import kittymux_state as st
        self.assertEqual(st.wait_kind({"state": "blocked", "kind": "permission"}, "Ready?"), "permission")
        self.assertEqual(st.wait_kind({"state": "blocked", "kind": "question"}, "Select a region"), "question")
        self.assertEqual(st.wait_kind({"state": "blocked", "kind": "auth"}, "Login?"), "")
        self.assertEqual(st.wait_kind(None, ""), "")
        self.assertEqual(st.wait_kind(None, "Which region?"), "question")
