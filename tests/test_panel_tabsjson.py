"""The docked panel's multi-kitty view of tabs.json (pure rules)."""
import json
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_paneltabs as PT  # noqa: E402


def member(wid, active=False, kind="pane", kid="", agent=""):
    return {"window_id": wid, "active": active, "kind": kind, "kid": kid, "agent": agent,
            "title": "pane %d" % wid, "id": "kitty:9999:%d" % wid}


def tab(tab_id, pid, wid, title, **kw):
    row = {"tab_id": tab_id, "index": tab_id, "active": kw.pop("active", True), "title": title,
           "cwd": "~/work/calm-otter", "project": "calm-otter", "branch": "main", "hue": "#96cfb8",
           "panes": 1, "agent": "", "agent_window": None, "brand": "", "state": "", "since": None,
           "progress": None, "question": None, "limit_reset": None, "muted": False, "needs_you": False,
           "action": {"op": "jump", "pid": pid, "w": str(wid)},
           "id": "kitty:%d:%d" % (pid, wid), "kid": "", "members": [member(wid, True)]}
    row.update(kw)
    return row


def window(pid, tabs, osw=1, **kw):
    row = {"key": "o%d.%d" % (pid, osw), "kitty_pid": pid, "os_window_id": osw, "wm_class": "kitty",
           "focused": False, "session": "", "title": "kitty", "geometry": None, "palette": {}, "tabs": tabs}
    row.update(kw)
    return row


def doc(*windows):
    return {"version": 1, "t": 100.0, "needs_you": 0, "windows": list(windows)}


class PanelTabsTests(unittest.TestCase):
    def test_two_live_kitties_appear_in_order_with_their_own_targets(self):
        first = tab(1, 4101, 11, "first")
        second = tab(1, 4202, 21, "second", agent="claude", agent_window=21, state="waiting",
                     question="Allow edit?", needs_you=True, progress=0.42, muted=False)
        second["members"] = [member(21, True), member(22, False)]
        second["panes"] = 2
        first_win = window(4101, [first], focused=True, session="work")
        second_win = window(4202, [second], osw=2)
        rows, current = PT.rows_from_document(doc(first_win, second_win), own_pid=4303, alive=lambda pid: True)
        self.assertEqual([(r.kitty_pid, r.title, r.win_id) for r in rows],
                         [(4101, "first", 11), (4202, "second", 21)])
        self.assertEqual(len({r.tab_id for r in rows}), 2)   # both publish tab 1; the panel must not merge them
        self.assertEqual(rows[0].session, "work")
        self.assertEqual(current, "work")
        self.assertTrue(rows[0].current)
        self.assertFalse(rows[1].current)
        self.assertEqual(rows[1].action, {"op": "jump", "pid": 4202, "w": "21"})
        self.assertEqual(rows[1].question, "Allow edit?")
        self.assertTrue(rows[1].needs_you)
        self.assertEqual(rows[1].panes, 2)
        self.assertEqual([p.win_id for p in rows[1].pane_rows], [21, 22])
        self.assertEqual(rows[1].project, "calm-otter")
        self.assertEqual(rows[1].members[0]["window_id"], 21)

    def test_the_panels_own_kitty_and_panel_class_are_excluded(self):
        visible = tab(1, 4101, 11, "visible")
        own = tab(1, 4303, 99, "the panel")
        panel_class = tab(1, 4404, 98, "panel chrome")
        rows, _current = PT.rows_from_document(
            doc(window(4101, [visible]), window(4303, [own]), window(4404, [panel_class], wm_class="kittymux-panel")),
            own_pid=4303, alive=lambda pid: True)
        self.assertEqual([(r.kitty_pid, r.win_id) for r in rows], [(4101, 11)])
        self.assertTrue(PT.excluded_window(window(4303, []), 4303))
        self.assertTrue(PT.excluded_window(window(4404, [], wm_class="kittymux-panel"), 4303))
        self.assertFalse(PT.excluded_window(window(4101, []), 4303))

    def test_a_dead_kittys_stale_rows_disappear(self):
        rows, _current = PT.rows_from_document(
            doc(window(4101, [tab(1, 4101, 11, "live")]), window(4202, [tab(1, 4202, 21, "sigkilled")])),
            own_pid=4303, alive=lambda pid: pid == 4101)
        self.assertEqual([(r.kitty_pid, r.title) for r in rows], [(4101, "live")])
        rows, _current = PT.rows_from_document(doc(window(4202, [tab(1, 4202, 21, "sigkilled")])),
                                               own_pid=4303, alive=lambda pid: False)
        self.assertEqual(rows, [])

    def test_jump_argv_targets_the_rows_own_kitty_not_another_one(self):
        rows, _current = PT.rows_from_document(doc(window(4202, [tab(7, 4202, 77, "other kitty")])),
                                                     own_pid=4303, alive=lambda pid: True)
        row = rows[0]
        argv = PT.jump_argv("/repo/bin/kittymux", row)
        self.assertEqual(argv[:2], ["/repo/bin/kittymux", "act"])
        payload = json.loads(argv[2])
        self.assertEqual(payload, {"op": "jump", "pid": 4202, "w": "77"})
        pane = PT.jump_argv("/repo/bin/kittymux", row, window_id=78)
        self.assertEqual(json.loads(pane[2]), {"op": "jump", "pid": 4202, "w": "78"})

    def test_mute_argv_names_the_rows_kitty_and_agent_window(self):
        rows, _current = PT.rows_from_document(doc(window(4202, [tab(7, 4202, 77, "other", agent="claude", agent_window=78)])),
                                                     own_pid=4303, alive=lambda pid: True)
        row = rows[0]
        self.assertEqual(PT.mute_argv("/repo/bin/kittymux", row, True),
                         ["/repo/bin/kittymux", "mute", "--pid", "4202", "--window", "78"])
        self.assertEqual(PT.mute_argv("/repo/bin/kittymux", row, False),
                         ["/repo/bin/kittymux", "unmute", "--pid", "4202", "--window", "78"])

    def test_a_row_from_an_older_kitty_without_members_keeps_its_jump(self):
        """Codex on the trial branch: during an upgrade, rows written by the previous version (no `members`) vanished."""
        old = tab(3, 4101, 31, "older kitty")
        del old["members"]
        rows, _current = PT.rows_from_document(doc(window(4101, [old])), own_pid=4303, alive=lambda pid: True)
        self.assertEqual([r.title for r in rows], ["older kitty"])

    def test_muting_a_tab_mutes_every_agent_in_it(self):
        two = tab(7, 4202, 77, "two agents", agent="claude", agent_window=77,
                  members=[member(77, True, agent="claude"), member(78, False, agent="codex"), member(79, False)])
        rows, _current = PT.rows_from_document(doc(window(4202, [two])), own_pid=4303, alive=lambda pid: True)
        got = PT.mute_argvs("/k", rows[0], True)
        self.assertEqual([a[-1] for a in got], ["77", "78"])            # both agents, not the plain shell
        self.assertTrue(all(a[1] == "mute" and a[3] == "4202" for a in got))

    def test_an_empty_document_is_a_clean_empty_model_and_junk_is_dropped(self):
        rows, current = PT.rows_from_document(doc(), own_pid=4303, alive=lambda pid: True)
        self.assertEqual((rows, current), ([], ""))
        bad = doc(window(4101, [{"tab_id": 1, "title": "bad action", "action": {"op": "jump", "pid": 4101, "w": "x"},
                                  "members": []}]))
        rows, _current = PT.rows_from_document(bad, own_pid=4303, alive=lambda pid: True)
        self.assertEqual(rows, [])


class ScanPanelExclusionTests(unittest.TestCase):
    def test_the_panel_publishes_neither_agents_nor_tabs(self):
        import kittymux_scan as KS
        import kittymux_agentsnap
        import kittymux_tabsnap

        class Boss:
            all_windows = []
            os_window_map = {1: types.SimpleNamespace(wm_class="kittymux-panel")}

        for env, expect in (({"KITTYMUX_PANEL": "1"}, True), ({}, True), ({"KITTYMUX_PANEL": "0"}, True)):
            with mock.patch.dict(os.environ, env, clear=False), \
                 mock.patch.object(kittymux_agentsnap, "publish") as agents, \
                 mock.patch.object(kittymux_tabsnap, "publish") as tabs:
                KS._publish_agents(Boss())
            if expect:
                agents.assert_not_called()
                tabs.assert_not_called()

    def test_an_ordinary_kitty_still_publishes(self):
        import kittymux_scan as KS
        import kittymux_agentsnap
        import kittymux_tabsnap

        class Boss:
            all_windows = []
            os_window_map = {1: types.SimpleNamespace(wm_class="kitty")}

        with mock.patch.dict(os.environ, {"KITTYMUX_PANEL": "0"}, clear=False), \
             mock.patch.object(kittymux_agentsnap, "publish", return_value=True) as agents, \
             mock.patch.object(kittymux_tabsnap, "publish", return_value=True) as tabs:
            KS._publish_agents(Boss())
        agents.assert_called_once()
        tabs.assert_called_once()


class ActJumpTests(unittest.TestCase):
    def test_act_jump_uses_the_payload_pid_without_resolving_a_target_socket(self):
        import importlib.machinery
        import importlib.util
        path = os.path.join(os.path.dirname(__file__), "..", "bin", "kittymux")
        loader = importlib.machinery.SourceFileLoader("kittymux_cli_paneltabs_test", path)
        spec = importlib.util.spec_from_loader("kittymux_cli_paneltabs_test", loader)
        cli = importlib.util.module_from_spec(spec)
        loader.exec_module(cli)
        payload = json.dumps({"op": "jump", "pid": 4202, "w": "77"})
        with mock.patch.object(cli, "_own_kitty_socket", side_effect=AssertionError("own socket consulted")) as own, \
             mock.patch.object(cli, "_focused_socket", side_effect=AssertionError("target fallback consulted")) as focused, \
             mock.patch.object(cli, "inbox_jump", return_value=0) as jump:
            self.assertEqual(cli.act_cmd([payload]), 0)
        jump.assert_called_once_with({"pid": 4202, "w": "77"})
        own.assert_not_called()
        focused.assert_not_called()


if __name__ == "__main__":
    unittest.main()
