"""Rex view lifecycle. All identifiers and controls are synthetic."""
import importlib
import json
import threading
import os
from pathlib import Path
import runpy
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_rexclient as RC
import kittymux_focushist as FH
import kittymux_palette as P


class CloseTests(unittest.TestCase):
    def setUp(self):
        handler = SimpleNamespace(result_handler=lambda **kw: lambda f: f)
        with patch.dict(sys.modules, {"kittens.tui.handler": handler}):
            self.kit = runpy.run_path(str(ROOT / "python/close-kit.py"))
        self.win = SimpleNamespace(id=1, at_prompt=True, user_vars={RC.VAR_SESSION: "session:a", RC.VAR_BLOCK: "block:b"})
        self.boss = Mock(window_id_map={1: self.win})
        self.win.tabref = lambda: None

    def test_confirm_key_detaches_without_question_even_when_busy(self):
        with patch("kittymux_closeguard.window_states", return_value={"1": ("working", "codex")}), \
                patch("threading.Thread") as worker:
            self.kit["handle_result"](["kit", "window", "ctrl+alt+q", "confirm"], "", 1, self.boss)
        self.boss.mark_window_for_close.assert_called_once_with(self.win)
        self.boss.confirm.assert_not_called()
        worker.assert_not_called()

    def test_mixed_tab_only_offers_prompt_shells_to_worker(self):
        local = SimpleNamespace(id=2, user_vars={})
        busy = SimpleNamespace(id=3, at_prompt=False, user_vars={RC.VAR_SESSION: "session:a", RC.VAR_BLOCK: "block:c"})
        tab = [local, self.win, busy]
        with patch("threading.Thread", side_effect=lambda **kw: SimpleNamespace(start=kw["target"])), \
                patch("kittymux_undo._keep", return_value=False), \
                patch.object(RC, "connect_client", return_value=(Mock(), "test")), \
                patch.object(RC, "close_idle_shell", return_value=False) as close:
            self.kit["_close"](self.boss, "tab", local, tab, answered=True)
        self.boss.close_tab_no_confirm.assert_called_once_with(tab)
        self.assertEqual([c.args[1:] for c in close.call_args_list], [("session:a", "block:b")])

    def test_a_pane_of_another_machine_is_never_ended_and_undo_has_it(self):
        import kittymux_undo
        self.win.user_vars[RC.VAR_SERVER] = "ssh://studio"
        for what, tab, taken in (("window", None, "close_pane"), ("tab", [self.win], "close_tab")):
            with patch("threading.Thread") as worker, patch.object(kittymux_undo, taken) as close:
                self.kit["_close"](self.boss, what, self.win, tab, answered=True)
            worker.assert_not_called()
            close.assert_called_once()

    def test_server_requires_positive_idle_evidence(self):
        child = {"name": "zsh", "pid": 10}
        ctrl = Mock()
        ctrl.undoable.return_value = {"undoable_for_secs": 60}
        for fg, records, local, expected in [
                ({}, [], True, False), ({"pid": 11}, [], True, False),
                (child, [{"status": "blocked"}], True, False), (child, None, True, False),
                (child, [], False, False), (child, [], True, True)]:
            ctrl.reset_mock()
            ctrl.call.side_effect = [{}, {"records": records}, {"child": child, "foreground": fg}, {}]
            with patch.object(RC, "_idle_local_shell", return_value=local):
                self.assertEqual(RC.close_idle_shell(ctrl, "session:a", "block:b"), expected)
            self.assertEqual(any(c.args[0] == "block.close" for c in ctrl.call.call_args_list), expected)

    def test_end_shell_is_only_offered_for_an_attachment(self):
        self.assertNotIn("End shell", [i["title"] for i in P.build([], [])])
        self.assertIn("End shell", [i["title"] for i in P.build([], [], attached=True)])
        self.assertIsNone(P.validate_action({"op": "rex-end"}))


class FolderTests(unittest.TestCase):
    def test_attach_before_pwd_and_propagate_rejection(self):
        ctrl = Mock(shared=False)
        ctrl.call.side_effect = [{}, RC.RA.ProtocolError("denied")]
        with self.assertRaisesRegex(RC.RA.ProtocolError, "denied"):
            RC.query_block_pwd(ctrl, "session:a", "block:b")
        self.assertEqual([c.args[0] for c in ctrl.call.call_args_list],
                         ["session.attach", RC.RA.TERMINAL_CREATOR + ".pwd"])

    def test_without_osc7_use_server_process_cwd_or_fail(self):
        ctrl = Mock(shared=False)
        ctrl.call.side_effect = [{}, {}, {"foreground": {"cwd": "/demo/project"}}, {}, {}, {}]
        self.assertEqual(RC.query_block_pwd(ctrl, "session:a", "block:b"), "/demo/project")
        with self.assertRaisesRegex(RC.RA.ProtocolError, "folder"):
            RC.query_block_pwd(ctrl, "session:a", "block:b")


class SplitTests(unittest.TestCase):
    def test_local_split_remains_native_and_tagged_split_targets_original_pane(self):
        for name, keys in [("keys", ("ctrl+shift+enter", "ctrl+alt+enter")), ("leader", ("backslash", "minus"))]:
            lines = (ROOT / f"kittymux-{name}.conf.tpl").read_text().splitlines()
            for key, location, direction in zip(keys, ("vsplit", "hsplit"), ("horizontal", "vertical")):
                self.assertTrue(any(key in line and f"launch --location={location} --cwd=current" in line for line in lines))
                self.assertTrue(any(key in line and "--when-focus-on var:" in line and
                                    f"rex split --from-pane @active-kitty-window-id --dir {direction}" in line for line in lines))

    def test_fresh_key_for_each_intent_and_no_retry_on_lost_reply(self):
        ctrl = Mock(shared=False)
        ctrl.call.side_effect = [{}, {"block_ids": ["block:a"]}, {}, TimeoutError()]
        RC.create_split(ctrl, "session:a", "block:b")
        with self.assertRaises(TimeoutError):
            RC.create_split(ctrl, "session:a", "block:b")
        keys = [c.args[1]["idempotency_key"] for c in ctrl.call.call_args_list if c.args[0] == "session.new_split"]
        self.assertEqual(len(set(keys)), 2)

    def test_new_tab_never_falls_through_to_local_on_uncertain_result(self):
        import kittymux_workflows as W
        ctx = SimpleNamespace(window_id=7, window={"user_vars": {RC.VAR_SESSION: "session:a", RC.VAR_SERVER: "/demo/socket"}})
        ctrl = Mock(shared=False)
        ctrl.call.side_effect = [{}, TimeoutError()]
        with patch.object(RC, "connect_client", return_value=(ctrl, "/demo/socket")), patch.object(RC, "_kitty_rc"):
            self.assertEqual(W._maybe_rex_newtab(ctx, "sock", "/demo"), 1)


class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.view = json.loads((ROOT / "tests/fixtures/rex-session-view.json").read_text())
        self.sid = self.view["session_id"]
        self.window = self.view["windows"][0]
        self.wid = self.window["window_id"]
        self.first, self.last = [b["block_id"] for b in self.window["layers"][0]["blocks"]]
        self.server = "/demo/socket"
        self.state = tempfile.TemporaryDirectory()
        self.addCleanup(self.state.cleanup)

    def test_focus_coalesces_across_reload_and_worker_exits(self):
        started, release = threading.Event(), threading.Event()
        calls = []
        def write(*args, **kwargs):
            calls.append((threading.current_thread(), args[3]))
            started.set()
            release.wait(2)

        uv = {RC.VAR_SERVER: self.server, RC.VAR_SESSION: self.sid, RC.VAR_WINDOW: self.wid}
        win = SimpleNamespace(id=1, user_vars=uv)
        with patch.object(RC, "remember_pane", side_effect=write):
            try:
                uv[RC.VAR_BLOCK] = self.first
                FH.on_focus(None, win, {"focused": True})
                self.assertTrue(started.wait(2))
                worker = calls[0][0]
                self.assertIsNot(worker, threading.current_thread())
                with patch.object(sys, "path", [str(ROOT / "python"), *sys.path]):
                    importlib.reload(FH)
                for bid in (self.first, self.last):
                    uv[RC.VAR_BLOCK] = bid
                    FH.on_focus(None, win, {"focused": True})
            finally:
                release.set()
            worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(calls, [(worker, self.first), (worker, self.last)])

    def test_restore_focus_events_cannot_overtake_failed_restore(self):
        import time
        args = (self.server, self.sid, self.wid)
        RC.remember_pane(*args, self.last, self.state.name)
        path = RC._bookmark_path(self.server, self.state.name)
        ctrl = Mock()
        ctrl.call.side_effect = [{"sessions": [{"session_id": self.sid}]}, {"view": self.view}]
        def launch(*a, **kw):
            self.event = time.time_ns()
            RC.remember_pane(*args, self.first, self.state.name, focused_ns=self.event)
            self.assertEqual(json.loads(path.read_text())["block_id"], self.last)
            return None
        with patch.object(RC, "connect_client", return_value=(ctrl, self.server)), \
                patch.object(RC, "_kitty_ls", return_value=[]), patch.object(RC, "launch_attached_pane", launch):
            RC.restore_workspaces("sock", "cli", self.server, state_dir=self.state.name)
        RC.remember_pane(*args, self.first, self.state.name, focused_ns=self.event)
        self.assertEqual(json.loads(path.read_text())["block_id"], self.last)

    def test_older_focus_cannot_overwrite_newer_standalone_open(self):
        args = (self.server, self.sid, self.wid)
        RC.remember_pane(*args, self.last, self.state.name)
        RC.remember_pane(*args, self.first, self.state.name, focused_ns=1)
        path = RC._bookmark_path(self.server, self.state.name)
        self.assertEqual(json.loads(path.read_text())["block_id"], self.last)

    def test_failed_dump_leaves_no_temp_file(self):
        with patch.object(json, "dump", side_effect=OSError):
            RC.remember_pane(self.server, self.sid, self.wid, self.first, self.state.name)
        self.assertEqual(list(Path(self.state.name).iterdir()), [])

    def test_restore_only_records_requested_focus(self):
        for launch, focus in ((1, 0), (0, 1), (0, 0)):
            with self.subTest(launch=launch, focus=focus):
                RC.remember_pane(self.server, self.sid, self.wid, self.last, self.state.name)
                ctrl = Mock()
                ctrl.call.side_effect = [{"sessions": [{"session_id": self.sid}]}, {"view": self.view}]
                with patch.object(RC, "connect_client", return_value=(ctrl, self.server)), \
                        patch.object(RC, "_kitty_ls", return_value=[]), patch.object(RC, "remember_pane") as save, \
                        patch.object(RC, "_kitty_rc", side_effect=[(0, "8"), (launch, "9"), (focus, "")]) as rc:
                    RC.restore_workspaces("sock", "cli", self.server, state_dir=self.state.name)
                if launch or focus:
                    save.assert_not_called()
                else:
                    save.assert_called_once_with(self.server, self.sid, self.wid, self.last, self.state.name)
                for call in rc.call_args_list[:2]:
                    self.assertIn("--keep-focus", call.args)
                if launch:
                    self.assertEqual(rc.call_count, 2)

    def test_normal_workspace_without_explicit_focus_still_records_launch(self):
        with patch.object(RC, "_kitty_ls", return_value=[]), patch.object(RC, "remember_pane") as save, \
                patch.object(RC, "_kitty_rc", side_effect=[(0, "8"), (0, "9")]) as rc:
            RC.open_workspace_in_kitty("sock", "cli", self.server, self.view)
        self.assertNotIn("--keep-focus", rc.call_args.args)
        self.assertEqual(save.call_args.args[3], self.last)

    def test_a_kept_pane_that_a_window_shows_is_not_opened_a_second_time(self):
        import kittymux_kept as K
        ident = self.first.removeprefix("block:")
        view = {"id": ident, "pid": 2, "start": 3, "shown": True, "alive": True}
        with patch.object(RC, "_kitty_ls", return_value=[]), patch.object(RC, "remember_pane"), patch.object(K, "shown", return_value={ident}), \
                patch.object(K, "of_block", lambda b: view if b == self.first else None), patch.object(RC, "_kitty_rc", return_value=(0, "9")) as rc:
            got = RC.open_workspace_in_kitty("sock", "cli", self.server, self.view)
            self.assertEqual((got["opened"], got["failed"]), ([9], []))
            self.assertIsNone(RC.launch_attached_pane("sock", "cli", self.server, self.sid, self.wid, self.first))
        self.assertNotIn(self.first, str(rc.call_args_list))

    def test_standalone_open_still_records_pane(self):
        with patch.object(RC, "_kitty_rc", return_value=(0, "8")), patch.object(RC, "remember_pane") as save:
            RC.launch_attached_pane("sock", "cli", self.server, self.sid, self.wid, self.first)
            save.assert_called_once_with(self.server, self.sid, self.wid, self.first)

    def test_exact_private_bookmark_beats_server_order_and_focus(self):
        RC.remember_pane(self.server, self.sid, self.wid, self.last, self.state.name)
        path, = Path(self.state.name).iterdir()
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(set(json.loads(path.read_text()).values()), {self.sid, self.wid, self.last})
        self.view["active_window_id"] = self.wid
        self.window["focused_block_id"] = self.first
        ctrl = Mock()
        ctrl.call.side_effect = [{"sessions": [{"session_id": "session:other"}, {"session_id": self.sid}]},
                                 {"view": self.view}]
        with patch.object(RC, "connect_client", return_value=(ctrl, self.server)), \
                patch.object(RC, "_kitty_ls", return_value=[]), patch.object(RC, "_kitty_rc", return_value=(0, "")), \
                patch.object(RC, "launch_attached_pane", side_effect=[8, 9]):
            result = RC.restore_workspaces("sock", "cli", self.server, state_dir=self.state.name)
        self.assertEqual(ctrl.call.call_args.args[1]["session_id"], self.sid)
        self.assertEqual(result["restored"][0]["focused"], 9)

    def test_missing_pane_does_not_launch_a_neighbour(self):
        RC.remember_pane(self.server, self.sid, self.wid, self.last, self.state.name)
        self.window["layers"][0]["blocks"].pop()
        ctrl = Mock()
        ctrl.call.side_effect = [{"sessions": [{"session_id": self.sid}]}, {"view": self.view}]
        with patch.object(RC, "connect_client", return_value=(ctrl, self.server)), \
                patch.object(RC, "open_workspace_in_kitty") as launch:
            result = RC.restore_workspaces("sock", "cli", self.server, state_dir=self.state.name)
        launch.assert_not_called()
        self.assertIn("palette", result["skipped"])


class RunningTests(unittest.TestCase):
    def test_invalid_server_rejected_before_socket_lookup(self):
        from kirx_cli import dispatch, rex
        with patch.object(rex, "_own_kitty_socket", return_value=None) as lookup:
            for args in (["-S", "--unknown", "--json"], ["-S", "--json", "server"]):
                self.assertEqual(dispatch.main(["rex", "running", *args]), 2)
            lookup.assert_not_called()

    def test_hidden_only_on_this_server_waiting_first_no_arguments(self):
        view = json.loads((ROOT / "tests/fixtures/rex-session-view.json").read_text())
        sid, win = view["session_id"], view["windows"][0]
        blocks = win["layers"][0]["blocks"]
        a, b = [item["block_id"] for item in blocks]
        visible = "block:0a1b2c3d-0000-4000-8000-000000000006"
        blocks.append(dict(blocks[0], block_id=visible))
        for block in blocks:
            block["window_id"] = win["window_id"]
        ls = [{"tabs": [{"windows": [{"id": 1, "user_vars": {RC.VAR_BLOCK: visible, RC.VAR_SESSION: sid,
                                                              RC.VAR_SERVER: "unix:///demo/socket"}},
                                       {"id": 2, "user_vars": {RC.VAR_BLOCK: a, RC.VAR_SESSION: sid,
                                                              RC.VAR_SERVER: "/other"}}]}]}]
        ctrl = Mock()
        def call(method, args):
            if method == "session.list":
                return {"sessions": [{"session_id": sid, "label": "calm-otter"}]}
            if method == "session.attach":
                return {"view": view}
            if method == "session.list_blocks":
                return {"blocks": blocks}
            self.assertNotEqual(args["block_id"], visible)
            if method.endswith(".program_status"):
                return {"records": [{"state": "blocked"}] if args["block_id"] == b else []}
            return {"foreground": {"name": "python", "cwd": "/demo/project", "argv0": "private argument"}}
        ctrl.call.side_effect = call
        with patch.object(RC.RA, "RexControl", return_value=ctrl):
            rows = RC.running("/demo/socket", ls)
        self.assertEqual([row["block_id"] for row in rows], [b, a])
        self.assertEqual(rows[0]["state"], "waiting")
        self.assertNotIn("private argument", json.dumps(rows))
        item = P.running_items(rows)[0]
        self.assertEqual(P.validate_action(item["action"])["block_id"], b)
        self.assertIsNone(P.validate_action(dict(item["action"], block_id="--help")))


class ConnectionTests(unittest.TestCase):
    def test_workspace_connections_never_replace_an_undo_identity(self):
        with tempfile.TemporaryDirectory() as state, patch.object(RC.RA, "RexControl", return_value=Mock(token="temporary")):
            RC.connect_client("/demo/socket", state_dir=state)
            self.assertEqual(list(Path(state).iterdir()), [])

    def test_unplaced_terminal_can_be_opened_but_cannot_overwrite_a_bookmark(self):
        view = json.loads((ROOT / "tests/fixtures/rex-session-view.json").read_text())
        sid = view["session_id"]
        bid = view["windows"][0]["layers"][0]["blocks"][0]["block_id"]
        action = dict(op="rex-block", session_id=sid, window_id="", block_id=bid)
        self.assertEqual(P.validate_action(action), action)
        self.assertFalse(RC.kittymux_rex.valid_target(sid, "", bid))


class RestoreGuardFolderTests(unittest.TestCase):
    def test_first_restore_makes_the_state_folder(self):
        with tempfile.TemporaryDirectory() as home:
            state = Path(home) / "none/state"
            with RC._restore_guard("unix:///x", str(state)):
                self.assertEqual(state.stat().st_mode & 0o777, 0o700)

