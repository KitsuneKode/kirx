"""No live sockets. The display rig covers real kitty placement and output."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_panes as panes
import kittymux_events as events
import kittymux_skill as skill
import kittymux_mcp as mcp


class PaneTests(unittest.TestCase):
    def test_the_grant_question_keeps_its_words_whole_in_a_narrow_pane(self):
        import kittymux_requests
        from kirx_cli import answer
        words, folder = panes.request({"cwd": "/work/app"}, 7, "claude")
        with patch.object(kittymux_requests, "nobody", return_value=""), patch("shutil.get_terminal_size", return_value=os.terminal_size((38, 20))), \
                patch.object(answer, "ask", return_value=True) as ask:
            self.assertTrue(panes.typed(words, folder))
        *lines, last = ask.call_args.args[0].split("\n")
        self.assertEqual((" ".join(lines), last), (words, "Folder: /work/app"))
        self.assertLessEqual(max(map(len, lines)), 38)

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
                self.assertIn(verb, ("tabs", "inbox", "changes", "events"))
                self.assertIn("kirx " + verb, cli.__doc__)
                if verb == "events":
                    argv = [a.replace("$cursor", "1.0.0." + "0" * 16).replace("$KITTY_PID.${review##*:}", "42.7") for a in argv]
                    with patch.object(events, "wait", return_value=([], [{"cursor": "x"}], "x")) as run:
                        self.assertEqual(cli.main([verb, *argv]), 0)
                        run.assert_called_once()
                elif verb == "changes":
                    with patch.object(changes, "_focused_socket", return_value=None), patch.object(changes, "_no_socket", return_value=0):
                        self.assertEqual(cli.main([verb, *argv]), 0)
                else:
                    self.assertEqual(argv, ["--json"])
                    with patch.dict(os.environ, KITTYMUX_STATE="/nonexistent"):
                        self.assertEqual(cli.main([verb, *argv]), 0)
        self.assertTrue(set(panes.VERBS).issubset(verbs))

    def state(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.dict(os.environ, KITTYMUX_STATE=temp.name))
        self.enterContext(patch.object(mcp.snap, "_alive", side_effect=lambda pid: pid == os.getpid()))
        return Path(temp.name)

    def tree(self, *programs):
        """Real processes, each started by the one before it: what a pane looks like in /proc. The last one only waits."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        names = [os.path.join(folder.name, name) for name in programs]
        for name in names:
            Path(name).write_text("import os, subprocess, sys, time\nprint(os.getpid(), flush=True)\n"
                                  "rest = os.environ['REST'].split(':')[1:]\nos.environ['REST'] = ':'.join(rest)\n"
                                  "subprocess.run([sys.executable, rest[0]]) if rest else time.sleep(60)\n")
        proc = subprocess.Popen([sys.executable, names[0]], stdout=subprocess.PIPE, text=True, start_new_session=True,
                                env=dict(os.environ, REST=":".join(names)))
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait)
        self.addCleanup(lambda: proc.poll() is None and os.killpg(proc.pid, signal.SIGKILL))
        return [int(proc.stdout.readline()) for _ in names]

    def front(self, *pids):
        return [{"pid": pid, "cmdline": panes._argv(pid)} for pid in pids]

    def test_open_requires_a_revocable_grant_for_this_pane(self):
        state = self.state()
        doc = {"windows": [{"kitty_pid": os.getpid(), "tabs": [{"tab_id": 2, "members": [{"window_id": 1}]}]}]}
        data = [{"tabs": [{"id": 2, "windows": [{"id": 1, "pid": os.getpid()}]}]}]
        with patch.dict(os.environ, KITTY_WINDOW_ID="1", KITTY_PID=str(os.getpid()), KITTYMUX_SOCKET_DIRS="/run"), patch.object(mcp, "document", return_value=doc), \
                patch.object(panes, "control", side_effect=lambda sock, verb, *args: json.dumps(data) if verb == "ls" else "7") as rc:
            sock = "unix:/run/mykitty-" + str(os.getpid())
            def run(verb, *args):
                return panes.execute(panes.parse(verb, list(args)), sock)
            with self.assertRaises(mcp.Unavailable):
                run("open", "--", "cat")
            for why in ("not a person", "an agent started this"):
                with patch("kittymux_requests.nobody", return_value=why), patch("kirx_cli.answer.ask") as asked:
                    with self.assertRaises(mcp.Unavailable):
                        run("grant")
                    asked.assert_not_called()
            with patch("kittymux_requests.nobody", return_value=""), patch("kirx_cli.answer.ask", return_value=True) as asked:
                run("grant")
                self.assertIn("pane 1", asked.call_args.args[0])
                self.assertEqual(run("open", "--", "cat")["window_id"], 7)
                token = json.loads((state / f"pane-access/w{os.getpid()}.1.json").read_text())["grant"]
                mine = {"id": 9, "cmdline": [str(panes.RUNNER), f"kitty:{os.getpid()}:1", token], "user_vars": {"kirx_opener": f"kitty:{os.getpid()}:1"}}
                data[0]["tabs"][0]["windows"] += [dict(mine, id=n) for n in range(20, 20 + panes.MAX_COMPANIONS)]
                with self.assertRaisesRegex(mcp.Unavailable, "already open"):
                    run("open", "--", "cat")
                del data[0]["tabs"][0]["windows"][1:]
            with patch("kittymux_requests.nobody", return_value="not a person"):      # taking it back needs nobody's proof
                run("revoke")
            with self.assertRaises(mcp.Unavailable):
                run("open", "--", "cat")
            self.assertEqual(sum(c.args[1] == "launch" for c in rc.call_args_list), 1)

    def test_a_grant_ends_with_its_agent_and_is_not_for_the_next_one_in_that_shell(self):
        state = self.state()
        shell, agent, tool = self.tree("shell", "claude", "tool")
        window = {"id": 5, "pid": shell, "cwd": "/work\x1b[2Jx", "foreground_processes": self.front(agent, tool)}
        asked = []
        panes.grant(state, os.getpid(), 5, window, lambda *words: asked.append(words) or True)
        self.assertIn("Claude in pane 5", asked[0][0])
        self.assertTrue(asked[0][1].isprintable())
        self.assertEqual(panes.grants(state), {f"w{os.getpid()}.5": "claude"})
        self.assertTrue(panes.access(state, os.getpid(), 5, window, tool))
        with self.assertRaises(mcp.Unavailable):                        # the shell around it was not asked about
            panes.access(state, os.getpid(), 5, window, shell)
        _, _, other = self.tree("shell", "claude", "tool")
        with self.assertRaisesRegex(mcp.Unavailable, "does not run in the pane"):
            panes.access(state, os.getpid(), 5, window, other)          # it only says KITTY_WINDOW_ID=5
        os.kill(agent, signal.SIGKILL)
        for _ in range(100):
            if not panes.grants(state):
                break
            time.sleep(.02)
        self.assertEqual(panes.grants(state), {})
        self.assertFalse(list((state / "pane-access").iterdir()))

    def test_a_shells_grant_is_not_an_agents_that_starts_there_later(self):
        state = self.state()
        shell, agent, tool = self.tree("shell", "codex", "tool")
        window = {"id": 5, "pid": shell, "foreground_processes": self.front(shell)}
        panes.grant(state, os.getpid(), 5, window, lambda *_: True)
        self.assertTrue(panes.access(state, os.getpid(), 5, window, shell))
        with self.assertRaisesRegex(mcp.Unavailable, "No grant for this agent"):
            panes.access(state, os.getpid(), 5, window, tool)

    def test_an_agent_that_changes_during_the_question_is_not_granted(self):
        state = self.state()
        shell, agent, tool = self.tree("shell", "claude", "tool")
        window = {"id": 5, "pid": shell, "foreground_processes": self.front(agent)}

        def yes(*_):
            os.kill(agent, signal.SIGKILL)
            time.sleep(.2)
            return True
        with self.assertRaises(mcp.Unavailable):
            panes.grant(state, os.getpid(), 5, window, yes)
        self.assertEqual(panes.grants(state), {})

    def test_a_command_told_to_start_an_agent_is_not_that_agent(self):
        self.assertIsNone(panes._agent(["python3", "/x/bin/kirx", "open", "--", "claude"]))
        self.assertEqual(panes._agent(["node", "/x/claude"]), "claude")

    def test_every_grant_can_be_seen_and_taken_back_from_any_terminal(self):
        state = self.state()
        shell, agent = self.tree("shell", "claude")
        panes.grant(state, os.getpid(), 5, {"id": 5, "pid": shell, "foreground_processes": self.front(agent)}, lambda *_: True)
        for verb, flag, left in (("grant", "--list", 1), ("revoke", "--all", 0)):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(panes.command(verb, [flag, "--json"], None), 0)
            self.assertEqual(json.loads(out.getvalue())["grants" if left else "revoked"], [{"key": f"w{os.getpid()}.5", "agent": "claude"}])
            self.assertEqual(len(panes.grants(state)), left)

    def test_focused_owned_pane_never_gets_input(self):
        window = {"id": 7, "cmdline": [str(panes.RUNNER), "kitty:42:1", "approved"],
                  "user_vars": {"kirx_opener": "kitty:42:1"}, "is_active": True, "is_focused": True, "foreground_processes": [{"cmdline": ["cat"]}]}
        data = [{"tabs": [{"id": 2, "is_active": True, "windows": [{"id": 1}, window]}]}]
        with patch.dict(os.environ, KITTY_WINDOW_ID="1", KITTY_PID="42", KITTYMUX_SOCKET_DIRS="/run"), \
                patch.object(panes, "resolve", return_value=({"window_id": 7, "tab_id": 2}, window)), \
                patch.object(panes, "control", return_value=json.dumps(data)) as rc, \
                patch.object(panes, "access", return_value="approved"), patch.object(mcp, "agents", return_value=[]), patch.object(mcp, "pane_text", return_value=""):
            with self.assertRaises(mcp.Unavailable):
                panes.execute(panes.parse("send", ["7", "hello"]), "unix:/run/mykitty-42")
            rc.assert_called_once_with("unix:/run/mykitty-42", "ls")

    def test_send_refuses_agent_or_permission_even_with_override(self):
        with patch.object(mcp, "agents", return_value=[]):
            for cmd, text in [("codex", "ready"), ("cat", "Do you want to proceed?\n ❯ 1. Yes\n   2. No")]:
                with self.subTest(cmd=cmd), patch.object(mcp, "pane_text", return_value=text):
                    with self.assertRaises(mcp.Unavailable):
                        panes.check_send(Path("."), "w42.7", {"foreground_processes": [{"cmdline": [cmd]}]}, "1")

    def test_no_fallback_or_cross_process_target(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(mcp.Unavailable):
                panes.execute(panes.parse("close", ["7"]), None)
        doc = {"windows": [{"kitty_pid": 42, "tabs": [{"tab_id": 2, "members": [{"window_id": 7}]}]}]}
        other = {"id": 7, "user_vars": {"kirx_opener": "kitty:42:9"}}
        data = [{"tabs": [{"id": 2, "windows": [{"id": 1}, other]}]}]
        with patch.dict(os.environ, KITTY_WINDOW_ID="1", KITTY_PID="42", KITTYMUX_SOCKET_DIRS="/run"), \
                patch.object(mcp, "document", return_value=doc), \
                patch.object(panes, "control", return_value=json.dumps(data)) as rc:
            sock = "unix:/run/mykitty-42"
            with self.assertRaises(mcp.Unavailable):
                panes.execute(panes.parse("close", ["7"]), "unix:/other/mykitty-42")
            rc.assert_not_called()
            for argv in (["kitty:43:7"], ["7"]):
                with self.assertRaises(mcp.Unavailable):
                    panes.execute(panes.parse("close", argv), sock)
            self.assertTrue(all(call.args[1] == "ls" for call in rc.call_args_list))
            with patch.object(panes, "access", return_value="approved"), self.assertRaises(mcp.Unavailable):
                panes.execute(panes.parse("close", ["7"]), sock)
            self.assertTrue(all(call.args[1] == "ls" for call in rc.call_args_list))
