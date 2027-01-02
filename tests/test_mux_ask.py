"""bin/mux-ask and kittymux_requests.run: a permission request held for an answer from outside its pane."""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

import kmx_tmp  # noqa: F401

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "python"))
import kittymux_requests as Q  # noqa: E402


class MuxAskTests(unittest.TestCase):
    """bin/mux-ask: a PermissionRequest hook answered from outside its pane (asks/<pane>.answer, sealed for that one request)."""
    BIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "mux-ask")

    def run_ask(self, payload, env_extra, answer=None, wait="3", agent="claude", looking="9", broken=None):
        """bin/mux-ask, run from a temp bin beside a stub mux-status: it must never reach a real kitty (the real mux-status writes to the terminal or to
        KITTY_LISTEN_ON). `looking`: the window its kitty says you look at (None: it says nothing). `answer`: allow or deny, or what to write for a request."""
        with tempfile.TemporaryDirectory() as root:
            bindir, state = os.path.join(root, "bin"), os.path.join(root, "state")
            os.makedirs(bindir)
            shutil.copy(self.BIN, os.path.join(bindir, "mux-ask"))
            os.mkdir(os.path.join(root, "python"))
            if broken is None:
                shutil.copy(os.path.join(os.path.dirname(self.BIN), "../python/kittymux_requests.py"), os.path.join(root, "python"))
            elif broken:
                with open(os.path.join(root, "python", "kittymux_requests.py"), "w") as f:
                    f.write(broken)
            calls = os.path.join(root, "mux-status.calls")
            stub = os.path.join(bindir, "mux-status")
            with open(stub, "w") as f:
                f.write(f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> {shlex.quote(calls)}\n')
            os.chmod(stub, 0o755)
            env = {k: v for k, v in os.environ.items()
                   if k not in ("KITTY_WINDOW_ID", "KITTY_PID", "KITTY_LISTEN_ON", "KITTYMUX_STATE", "XDG_STATE_HOME")}
            env.update({"KITTYMUX_STATE": state, "MUX_ASK_WAIT": wait, "PATH": bindir + ":/usr/bin:/bin"}, **env_extra)
            asks = os.path.join(state, "asks")
            if looking is not None:
                os.makedirs(asks)
                with open(os.path.join(asks, ".looking-1"), "w") as f:
                    f.write(looking)
            self.asks_root = root

            def answer_it():
                for _ in range(50):
                    reqs = [f for f in os.listdir(asks)] if os.path.isdir(asks) else []
                    reqs = [f for f in reqs if f.endswith(".json")]
                    if reqs:
                        with open(os.path.join(asks, reqs[0])) as f:
                            req = json.load(f)
                        reply = answer(req) if callable(answer) else Q.seal(req, answer)
                        if reply is not None:
                            with open(os.path.join(asks, reqs[0][:-5] + ".answer"), "wb") as f:
                                f.write(reply)
                        return
                    time.sleep(0.05)
            t = threading.Thread(target=answer_it)
            if answer:
                t.start()
            r = subprocess.run([os.path.join(bindir, "mux-ask"), agent], input=json.dumps(payload), capture_output=True,
                               text=True, env=env, timeout=20, start_new_session=True)
            if answer:
                t.join()
            left = sorted(set(os.listdir(asks)) - {".looking-1"}) if os.path.isdir(asks) else []
            self.status_calls = []
            if os.path.exists(calls):
                with open(calls) as handle:
                    self.status_calls = handle.read().splitlines()
            return r, left

    def test_without_someone_to_answer_it_passes_through(self):
        for looking in (None, "7"):                                             # no kitty says where you are; you are in this very pane
            start = time.monotonic()
            r, left = self.run_ask({"tool_name": "Bash", "tool_input": {"command": "ls"}}, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}, wait="4", looking=looking)
            self.assertEqual((r.returncode, r.stdout, left, self.status_calls), (0, "", [], []), looking)
            self.assertLess(time.monotonic() - start, 2)

    def test_it_always_exits_zero_whatever_is_missing_or_broken(self):
        """Devin reads 2 as "deny", and that is what python says when its file is not there."""
        ask, pane = {"tool_name": "exec", "tool_input": {"command": "ls"}}, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}
        for broken in ("", "this is not python", "import not_there", "import sys; sys.exit(2)", "raise KeyboardInterrupt"):
            r, left = self.run_ask(ask, pane, agent="devin", broken=broken)
            self.assertEqual((r.returncode, r.stdout, left), (0, "", []), broken)
        with tempfile.TemporaryDirectory() as d:                                # no python either
            for tool in ("bash", "dirname", "readlink"):
                os.symlink(shutil.which(tool), os.path.join(d, tool))
            r = subprocess.run([self.BIN, "devin"], input="{}", capture_output=True, text=True, env={"PATH": d, "HOME": d}, timeout=5)
            self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_outside_kitty_says_nothing(self):
        r, _ = self.run_ask({"tool_name": "Bash", "tool_input": {"command": "ls"}}, {})
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_allow_and_deny_come_back_as_the_decision(self):
        for choice in ("allow", "deny"):
            r, left = self.run_ask({"tool_name": "Bash", "tool_input": {"command": "rm -rf node_modules"}},
                                   {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}, answer=choice)
            self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["decision"]["behavior"], choice)
            self.assertEqual(left, [])                     # request and answer cleaned up

    def test_a_file_with_the_right_name_or_id_decides_nothing(self):
        """Only what kirX's own submit makes for this record does: the right id is public, and another request's seal is not this one's."""
        for forged in (lambda r: b"allow", lambda r: f"allow {r['id']}\n".encode(), lambda r: Q.seal(dict(r, what="Run: ls -a"), "allow"), lambda r: Q.seal(dict(r, secret="0" * 64), "allow"),
                       lambda r: Q.seal(r, "deny").replace(b"deny", b"allow"), lambda r: Q.seal(r, "allow") + b"x", lambda r: b"x" * 4000):
            r, left = self.run_ask({"tool_name": "Bash", "tool_input": {"command": "ls"}}, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}, answer=forged, wait="1")
            self.assertEqual((r.returncode, r.stdout, left), (0, "", []))

    def test_the_folder_of_requests_is_private_again_before_anything_is_in_it(self):
        seen = {}

        def look(req):
            folder = os.path.join(self.asks_root, "state", "asks")
            seen.update(folder=os.stat(folder).st_mode & 0o777, file=os.stat(os.path.join(folder, req["key"] + ".json")).st_mode & 0o777)
            return Q.seal(req, "deny")
        self.run_ask({"tool_name": "Bash", "tool_input": {"command": "ls"}}, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}, answer=look)
        self.assertEqual(seen, {"folder": 0o700, "file": 0o600})

    def test_it_never_reaches_a_real_kitty_or_the_compositor(self):
        r, _ = self.run_ask({"tool_name": "Bash", "tool_input": {"command": "ls"}}, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"},
                            answer="allow")
        self.assertEqual(self.status_calls, ["--msg Allow Bash? waiting", "working"])      # the stub, not the real mux-status

    def test_the_card_holds_a_request_while_you_are_in_another_pane_and_lets_go_when_you_come_back(self):
        """On every desktop: the kitty itself says which pane has the focus (kittymux_requests.presence)."""
        def look(window):
            path = os.path.join(self.asks_root, "state", "asks", ".looking-1")
            with open(path, "w") as f:
                f.write(window)

        def elsewhere(req):
            look("9")
            return Q.seal(req, "allow")

        def come_back(req):
            look("7")
        ask = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
        pane = {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}
        for looking, reply, decides in (("9", elsewhere, True), ("0", elsewhere, True), ("9", come_back, False), ("7", None, False)):
            start = time.monotonic()
            r, left = self.run_ask(ask, pane, answer=reply, wait="10", looking=looking)
            self.assertEqual("allow" in r.stdout, decides, (looking, reply))
            self.assertEqual(left, [])
            self.assertLess(time.monotonic() - start, 3)

    def test_control_characters_or_odd_ids_are_not_offered(self):
        for payload in ({"tool_name": "Bash", "tool_input": {"command": "echo a\recho b"}},
                        {"tool_name": "Bash", "tool_input": {"command": "echo \x1b[2Jhidden"}},
                        {"tool_name": "Edit", "tool_input": {"file_path": "/tmp/a\nb"}}):
            r, left = self.run_ask(payload, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"})
            self.assertEqual((r.stdout, left), ("", []), payload)
        r, left = self.run_ask({"tool_name": "Bash", "tool_input": {"command": "ls"}}, {"KITTY_WINDOW_ID": "../x", "KITTY_PID": "1"})
        self.assertEqual((r.stdout, left), ("", []))

    def test_a_notebook_edit_names_its_notebook(self):
        seen = {}
        self.run_ask({"tool_name": "NotebookEdit", "tool_input": {"notebook_path": "/tmp/calm-otter.ipynb"}},
                     {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}, answer=lambda req: (seen.update(req), Q.seal(req, "deny"))[1])
        self.assertEqual(seen.get("what"), "NotebookEdit: /tmp/calm-otter.ipynb")

    def test_the_request_names_the_command_and_a_random_id(self):
        seen = {}

        def grab(req):
            seen.update(req)
            return Q.seal(req, "deny")
        self.run_ask({"tool_name": "Bash", "tool_input": {"command": "ls -la"}}, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}, answer=grab)
        self.assertEqual(seen["what"], "Run: ls -la")
        self.assertRegex(seen["id"], r"^[0-9a-f]{16}$")

    def test_replaced_request_rejects_even_an_answer_for_the_original_id(self):
        def replace(req):
            path = os.path.join(self.asks_root, "state", "asks", req["key"] + ".json")
            with open(path, "w") as f:
                json.dump(dict(req, id="b" * 16, what="Run: " + req["id"]), f)
            return Q.seal(req, "allow")
        r, left = self.run_ask({"tool_name": "Bash", "tool_input": {"command": "ls"}},
                               {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}, answer=replace)
        self.assertEqual(r.stdout, "")
        self.assertIn("w1.7.json", left)

    def test_cli_supplies_decision_only_to_the_waiting_hook(self):
        def submit(req):
            args = [os.path.join(ROOT, "bin", "kirx"), "answer", req["key"], "deny", "--request-id", req["id"]]
            state = os.path.join(self.asks_root, "state")
            result = subprocess.run(args, env=dict(os.environ, KITTYMUX_STATE=state, KITTYMUX_SOCKET_DIRS=state),
                                    capture_output=True, timeout=5)
            self.sent.append(result.returncode)
        for agent in ("claude", "codex"):
            self.sent = []
            payload = {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": "make check"}}
            r, left = self.run_ask(payload, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}, answer=submit, agent=agent, wait="6")
            self.assertEqual(self.sent, [0])
            self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["decision"]["behavior"], "deny")
            self.assertEqual(left, [])
            self.assertNotIn("make check", str(self.status_calls))

    def test_devin_permission_hook_returns_top_level_decisions(self):
        payload = {"hook_event_name": "PermissionRequest", "tool_name": "exec", "tool_input": {"command": "make"}}
        for choice, expected in (("allow", "approve"), ("deny", "block")):
            r, left = self.run_ask(payload, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}, answer=choice, agent="devin")
            self.assertEqual(json.loads(r.stdout), {"decision": expected})
            self.assertEqual(left, [])

    def test_argument_boundaries_and_wait_override(self):
        env = {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}
        payload = {"tool_name": "Bash", "tool_input": {"command": ["echo", "a b", "c"]}}
        seen = {}
        self.run_ask(payload, env, answer=lambda req: (seen.update(req), Q.seal(req, "deny"))[1])
        self.assertEqual(seen["what"], "Run: echo 'a b' c")
        for wait in ("0", "591", "not a number"):
            r, left = self.run_ask(payload, env, wait=wait)
            self.assertEqual((r.returncode, r.stdout, left, self.status_calls), (0, "", [], []))

    def test_ambiguous_or_hidden_payload_is_not_offered(self):
        for command in ("ls\n", "ls\x00hidden", "ls\u202ehidden", ["ls", 1], {"x": "ls"}):
            r, left = self.run_ask({"tool_name": "Bash", "tool_input": {"command": command}},
                                   {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}, wait="1")
            self.assertEqual((r.stdout, left, self.status_calls), ("", [], []))

    def test_what_cannot_be_read_whole_is_not_offered(self):
        for cmd in ("echo " + "x" * 300, "echo a\necho b"):
            r, left = self.run_ask({"tool_name": "Bash", "tool_input": {"command": cmd}}, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"})
            self.assertEqual((r.stdout, left), ("", []))

    def test_no_answer_falls_back_to_the_agents_prompt(self):
        r, left = self.run_ask({"tool_name": "Edit", "tool_input": {"file_path": "/tmp/x"}}, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}, wait="1")
        self.assertEqual((r.returncode, r.stdout, left), (0, "", []))


if __name__ == "__main__":
    unittest.main()
