"""Rex view lifecycle. All identifiers and controls are synthetic."""
import json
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
                patch.object(RC, "connect_client", return_value=(Mock(), "test")), \
                patch.object(RC, "close_idle_shell", return_value=False) as close:
            self.kit["_close"](self.boss, "tab", local, tab, answered=True)
        self.boss.close_tab_no_confirm.assert_called_once_with(tab)
        self.assertEqual([c.args[1:] for c in close.call_args_list], [("session:a", "block:b")])

    def test_server_requires_positive_idle_evidence(self):
        child = {"name": "zsh", "pid": 10}
        ctrl = Mock()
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
        ctrl = Mock()
        ctrl.call.side_effect = [{}, RC.RA.ProtocolError("denied")]
        with self.assertRaisesRegex(RC.RA.ProtocolError, "denied"):
            RC.query_block_pwd(ctrl, "session:a", "block:b")
        self.assertEqual([c.args[0] for c in ctrl.call.call_args_list],
                         ["session.attach", RC.RA.TERMINAL_CREATOR + ".pwd"])

    def test_without_osc7_use_server_process_cwd_or_fail(self):
        ctrl = Mock()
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
        ctrl = Mock()
        ctrl.call.side_effect = [{}, {"block_ids": ["block:a"]}, {}, TimeoutError()]
        RC.create_split(ctrl, "session:a", "block:b")
        with self.assertRaises(TimeoutError):
            RC.create_split(ctrl, "session:a", "block:b")
        keys = [c.args[1]["idempotency_key"] for c in ctrl.call.call_args_list if c.args[0] == "session.new_split"]
        self.assertEqual(len(set(keys)), 2)

    def test_new_tab_never_falls_through_to_local_on_uncertain_result(self):
        import kittymux_workflows as W
        ctx = SimpleNamespace(window_id=7, window={"user_vars": {RC.VAR_SESSION: "session:a", RC.VAR_SERVER: "/demo/socket"}})
        ctrl = Mock()
        ctrl.call.side_effect = [{}, TimeoutError()]
        with patch.object(RC, "connect_client", return_value=(ctrl, "/demo/socket")), patch.object(RC, "_kitty_rc"):
            self.assertEqual(W._maybe_rex_newtab(ctx, "sock", "/demo"), 1)
