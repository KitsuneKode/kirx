"""No live sockets. The display rig covers real kitty placement and output."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shlex
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_panes as panes
import kittymux_skill as skill
import kittymux_mcp as mcp


class PaneTests(unittest.TestCase):
    def test_guide_commands_parse(self):
        self.enterContext(redirect_stdout(io.StringIO()))
        from kirx_cli import dispatch as cli, changes
        verbs = set()
        for line in skill.GUIDE.splitlines():
            if "=$(kirx " in line:
                line = line.split("$(", 1)[1].split(" |", 1)[0]
            if not line.startswith("kirx "):
                continue
            _, verb, *argv = shlex.split(line)
            verbs.add(verb)
            if verb in panes.VERBS:
                with patch.object(panes, "execute", return_value={"id": "kitty:42:7"}) as run:
                    self.assertEqual(cli.main([verb, *argv]), 0)
                    run.assert_called_once()
            else:
                self.assertIn(verb, ("tabs", "inbox", "changes"))
                self.assertIn("kirx " + verb, cli.__doc__)
                if verb == "changes":
                    with patch.object(changes, "_focused_socket", return_value=None), patch.object(changes, "_no_socket", return_value=0):
                        self.assertEqual(cli.main([verb, *argv]), 0)
                else:
                    self.assertEqual(argv, ["--json"])
                    with patch.dict(os.environ, KITTYMUX_STATE="/nonexistent"):
                        self.assertEqual(cli.main([verb, *argv]), 0)
        self.assertTrue(set(panes.VERBS).issubset(verbs))

    def test_focused_pane_never_gets_input_even_with_override(self):
        window = {"id": 7, "is_active": True, "is_focused": True, "foreground_processes": [{"cmdline": ["cat"]}]}
        data = [{"tabs": [{"id": 2, "is_active": True, "windows": [{"id": 1}, window]}]}]
        with patch.dict(os.environ, KITTY_WINDOW_ID="1", KITTY_PID="42", KITTYMUX_SOCKET_DIRS="/run"), \
                patch.object(panes, "resolve", return_value=({"window_id": 7, "tab_id": 2}, window)), \
                patch.object(panes, "control", return_value=json.dumps(data)) as rc, \
                patch.object(mcp, "agents", return_value=[]), patch.object(mcp, "pane_text", return_value=""):
            with self.assertRaises(mcp.Unavailable):
                panes.execute(panes.parse("send", ["7", "hello", "--not-mine"]), "unix:/run/mykitty-42")
            rc.assert_called_once_with("unix:/run/mykitty-42", "ls")

    def test_send_refuses_agent_or_permission_even_with_override(self):
        with patch.object(mcp, "agents", return_value=[]):
            for cmd, text in [("codex", "ready"), ("cat", "Do you want to proceed?\n ❯ 1. Yes\n   2. No")]:
                with self.subTest(cmd=cmd), patch.object(mcp, "pane_text", return_value=text):
                    with self.assertRaises(mcp.Unavailable):
                        panes.check_send(Path("."), "w42.7", {"foreground_processes": [{"cmdline": [cmd]}]})

    def test_no_fallback_or_cross_process_target(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(mcp.Unavailable):
                panes.execute(panes.parse("close", ["7", "--not-mine"]), None)
        doc = {"windows": [{"kitty_pid": 42, "tabs": [{"tab_id": 2, "members": [{"window_id": 7}]}]}]}
        other = {"id": 7, "user_vars": {"kirx_opener": "kitty:42:9"}}
        data = [{"tabs": [{"id": 2, "windows": [{"id": 1}, other]}]}]
        with patch.dict(os.environ, KITTY_WINDOW_ID="1", KITTY_PID="42", KITTYMUX_SOCKET_DIRS="/run"), \
                patch.object(mcp, "document", return_value=doc), \
                patch.object(panes, "control", return_value=json.dumps(data)) as rc:
            sock = "unix:/run/mykitty-42"
            with self.assertRaises(mcp.Unavailable):
                panes.execute(panes.parse("close", ["7", "--not-mine"]), "unix:/other/mykitty-42")
            rc.assert_not_called()
            for argv in (["kitty:43:7", "--not-mine"], ["7"]):
                with self.assertRaises(mcp.Unavailable):
                    panes.execute(panes.parse("close", argv), sock)
            self.assertTrue(all(call.args[1] == "ls" for call in rc.call_args_list))
            panes.execute(panes.parse("close", ["7", "--not-mine"]), sock)
            rc.assert_called_with(sock, "close-window", "--match", "id:7 and not state:focused")
