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
    def test_same_section_message_never_moves_a_row(self):
        import kittymux_groups as groups
        import kittymux_pxbar as px
        def section(state, msg):
            return groups.by_activity([groups.Row(1, "A", "web", state=state, pane=7, meta=msg)])
        old, new = section("working", "Reading"), section("done", "Finished")
        view = {}
        with mock.patch("kittymux_timers.add", return_value=11) as timer, mock.patch.object(px.time, "monotonic") as clock:
            clock.return_value = 1
            self.assertFalse(px._defer(view, old, section("working", "Writing")))
            self.assertTrue(px._defer(view, old, new))
            clock.return_value = 1.3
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


class ActivityOrder(ScanBase):
    @staticmethod
    def sections(*states, active=0, folded=()):
        import kittymux_groups as g
        return g.by_activity([g.Row(i, "Test", "web", state=s, pane=i+10, active=i == active)
                              for i, s in enumerate(states, 1)], folded)

    def test_urgent_even_when_folded_focus_and_removal_never_wait(self):
        import kittymux_pxbar as px
        old = self.sections("working", "done", active=1)
        with mock.patch("kittymux_timers.add", return_value=4):
            for new in (self.sections("waiting", "done", active=1), self.sections("error", "done", active=1),
                        self.sections("working", "idle", active=2), self.sections("working", active=1),
                        self.sections("waiting", "done", active=1, folded={"Needs you"})):
                self.assertFalse(px._defer({}, old, new))

    def test_removing_a_folded_tab_updates_the_count_immediately(self):
        import kittymux_pxbar as px
        with mock.patch("kittymux_timers.add", return_value=4):
            old = self.sections("working", "working", folded={"Working"})
            new = self.sections("working", folded={"Working"})
            self.assertFalse(px._defer({}, old, new))

    def test_first_change_sets_the_only_deadline(self):
        import kittymux_pxbar as px
        old = self.sections("working", "done")
        view = {}
        with mock.patch("kittymux_timers.add", return_value=4), mock.patch.object(px.time, "monotonic") as clock:
            for now, second in ((1, "done"), (1.3, "working"), (1.46, "idle")):
                clock.return_value = now
                self.assertEqual(px._defer(view, old, self.sections("idle", second)), now < 1.45)

    def test_working_step_does_not_shift_siblings(self):
        from tests.test_barpx import B, pal
        if B is None:
            self.skipTest("needs the pixel renderer")
        import kittymux_groups as g
        def height(msg):
            groups = g.by_activity([g.Row(4, "Code", "web", pane=1, state="working", meta=msg)])
            pic = B.render(groups, pal(), width=240, height=300, activity=True)
            return next(h.y1 for h in pic.hits if h.kind == "tab")
        self.assertEqual(height(""), height("Testing"))

    def test_fold_survives_picture_clear(self):
        import kittymux_pxbar as px
        with mock.patch.object(px._S, "view", {5: {}}), mock.patch.object(px._S, "folds", {}, create=True):
            px.toggle_section(5, "Needs you")
            px.clear(5)
            self.assertEqual(px.folds(5), {"Needs you"})


class ActivityTargets(ScanBase):
    def test_cross_and_click_never_retarget_a_sibling_or_a_gone_pane(self):
        from types import SimpleNamespace as NS
        import kittymux_barsize as bs
        import kittymux_pxbar as px
        import kittymux_sidebar as side
        boss, tm = mock.Mock(), mock.Mock(os_window_id=3)
        tab = boss.tab_for_id.return_value
        tab.os_window_id = 3
        pane = NS(id=4, tabref=lambda: tab)
        boss.window_id_map = {4: pane}
        fdt = NS(GLFW_PRESS=1, GLFW_RELEASE=0, get_boss=lambda: boss, get_tab_being_dragged=lambda: (1, False),
                 set_tab_being_dragged=mock.Mock())
        h = NS(kind="tab", tab_id=1, pane=4, request=False, y0=50, y1=100, x0=0, x1=0)
        with mock.patch.dict(sys.modules, {"kitty.fast_data_types": fdt}), mock.patch.object(bs, "_in_divider", return_value=False), \
                mock.patch.object(px, "cross_shown", return_value=True), mock.patch.object(px._S, "windows", {3: dict(right=240, hits=[h])}):
            for x in (225, 34):
                side.click(tm, x, 66, 1)
                h.pane = 5
                side.click(tm, x, 66, 0)
                h.pane = 4
            boss.close_tab.assert_not_called()
            boss.run_kitten_with_metadata.assert_not_called()
            tm.set_active_tab.assert_not_called()
            side.click(tm, 225, 66, 1)
            side.click(tm, 225, 66, 0)
            call = boss.run_kitten_with_metadata.call_args
            self.assertEqual((call.kwargs["window"], call.kwargs["args"]), (pane, ("window", "click ×")))
            side.click(tm, 225, 66, 1)
            boss.window_id_map.clear()
            side.click(tm, 225, 66, 0)
            boss.run_kitten_with_metadata.assert_called_once()
            boss.close_tab.assert_not_called()
