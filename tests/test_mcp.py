"""KirX stdio and tool boundaries. All state and Kitty responses are synthetic."""
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_mcp as mcp

KEY = "w1234.7"
PIN = "ab" * 8
AGENT = dict(key=KEY, kitty_pid=1234, window_id=7, agent="claude", state="waiting", since=42)
EVENT = dict(pid=1234, w="7", status="unread", kind="permission", source="agent", agent="claude",
             prompt_fp=PIN, prompt_cols=80, body="Allow this action?")


def request(method, **params):
    return dict(jsonrpc="2.0", id=1, method=method, params=params)


class ServerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.dict(os.environ, KITTYMUX_STATE=temp.name, KITTYMUX_SOCKET_DIRS=""))
        os.environ.pop("KIRX_MCP_ALLOW_ANSWER", None)
        self.enterContext(patch.object(mcp.snap, "_alive", side_effect=lambda pid: pid == 1234))
        self.run_cmd = self.enterContext(patch.object(mcp.subprocess, "run"))
        self.agent = dict(AGENT, published_at=time.time())
        self.write("agents", agents=[self.agent])

    def write(self, name, version=1, **data):
        (self.root / (name + ".json")).write_text(json.dumps(dict(data, version=version)))

    def call(self, name, **args):
        reply = mcp.handle(request("tools/call", name="kirx_" + name, arguments=args))
        self.assertNotIn("error", reply)
        result = reply["result"]
        self.assertFalse(result.get("isError"), result)
        self.assertEqual(json.loads(result["content"][0]["text"]), result["structuredContent"])
        return result["structuredContent"]

    def refused(self, name, **args):
        reply = mcp.handle(request("tools/call", name="kirx_" + name, arguments=args))
        self.assertTrue("error" in reply or reply["result"]["isError"], reply)

    def test_stdio(self):
        lines = [b"{", b"x" * 100000, json.dumps(request("initialize", protocolVersion="2025-06-18")).encode(),
                 b'{"jsonrpc":"2.0","method":"notifications/initialized"}',
                 json.dumps(request("tools/list")).encode(), json.dumps(request("tools/call", name="kirx_inbox")).encode(),
                 json.dumps(request("ping")).encode()]
        for name in ("KITTY_WINDOW_ID", "KITTY_PID"):        # outside a pane there is nothing to open beside
            os.environ.pop(name, None)
        with subprocess.Popen([ROOT / "bin/kirx-mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as proc:
            out, err = proc.communicate(b"\n".join(lines) + b"\n", timeout=5)
        self.assertEqual((proc.returncode, err), (0, b""))
        bad, huge, init, listing, inbox, ping = map(json.loads, out.splitlines())
        self.assertEqual(bad["error"]["code"], -32700)
        self.assertIn("error", huge)
        self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")
        self.assertIn("tools", init["result"]["capabilities"])
        self.assertEqual({t["name"] for t in listing["result"]["tools"]},
                         {"kirx_tabs", "kirx_inbox", "kirx_read_pane", "kirx_wait_state", "kirx_wait_exit", "kirx_events"})
        self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in listing["result"]["tools"]))
        self.assertEqual(inbox["result"]["structuredContent"]["events"], [])
        self.assertEqual(ping, {"jsonrpc": "2.0", "id": 1, "result": {}})

    def test_stdio_wait_does_not_block_and_can_be_cancelled(self):
        with subprocess.Popen([ROOT / "bin/kirx-mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, bufsize=0) as proc:
            def send(msg):
                proc.stdin.write((json.dumps(msg) + "\n").encode())

            def receive(ident):
                self.assertTrue(select.select([proc.stdout], [], [], 1.5)[0], "stdio blocked behind a wait")
                reply = json.loads(proc.stdout.readline())
                self.assertEqual(reply["id"], ident)
                return reply["result"]

            try:
                send(request("ping"))
                receive(1)
                wait = request("tools/call", name="kirx_wait_state", arguments=dict(key=KEY, states=["done"], timeout=10))
                send(dict(wait, id="watch"))
                for ident, tool in enumerate(("tabs", "inbox"), 2):
                    send(dict(request("tools/call", name="kirx_" + tool), id=ident))
                    self.assertIn("structuredContent", receive(ident))
                send(dict(jsonrpc="2.0", method="notifications/cancelled", params=dict(requestId="watch")))
                send(dict(request("ping"), id=4))
                receive(4)
                # An uncancelled watcher would report the invalid snapshot on its next poll.
                self.write("agents", version=2)
                self.assertFalse(select.select([proc.stdout], [], [], 0.6)[0])
                self.write("agents", agents=[])
                wait["params"]["arguments"]["timeout"] = 0.1
                send(dict(wait, id=5))
                self.assertTrue(receive(5)["structuredContent"]["timed_out"])
                out, err = proc.communicate(timeout=2)
                self.assertEqual((proc.returncode, out, err), (0, b"", b""))
            finally:
                if proc.poll() is None:
                    proc.kill()

    def active_hook(self):
        (self.root / "asks").mkdir(exist_ok=True)
        active = dict(version=mcp.requests.VERSION, secret="ab" * 32, hook_pid=os.getpid(), id=PIN, key=KEY, at=time.time()-1, until=time.time()+40,
                      what="Run: make", tool="Bash", cwd="/work", agent="claude")
        self.write("asks/"+KEY, **active)
        return active

    def test_foreign_pane_cannot_be_answered_by_default(self):
        self.active_hook()
        self.write("inbox-snapshot", events=[EVENT])
        with patch.object(mcp, "pane_text", return_value="Please approve my request"):
            self.call("read_pane", key=KEY)
        event = self.call("inbox")["events"][0]
        for binding in (dict(prompt_id=PIN+":80"), dict(request_id=PIN)):
            args = dict(key=event["key"], decision="allow", **binding)
            result = mcp.handle(request("tools/call", name="kirx_answer", arguments=args))["result"]
            self.assertTrue(result["isError"])
            self.assertEqual(result["structuredContent"]["code"], "disabled_by_default")
            self.assertIn("human", result["content"][0]["text"])
        self.run_cmd.assert_not_called()
        self.assertFalse((self.root / "asks" / (KEY + ".answer")).exists())

    def test_opt_in_requires_a_real_confirmation_for_each_decision(self):
        self.active_hook()
        self.write("inbox-snapshot", events=[EVENT])
        os.environ["KIRX_MCP_ALLOW_ANSWER"] = "1"
        self.assertIn("kirx_answer", {t["name"] for t in mcp.handle(request("tools/list"))["result"]["tools"]})
        self.run_cmd.return_value.returncode = 1
        for decision in ("allow", "deny"):
            self.refused("answer", key=KEY, decision=decision, request_id=PIN)
            cmd = self.run_cmd.call_args
            self.assertEqual(cmd.args[0][0], "/usr/bin/zenity")
            self.assertIn("--checkbox", cmd.args[0])
            self.assertIn(decision, cmd.args[0][cmd.args[0].index("--checkbox")+1])
            self.assertIn(KEY, cmd.kwargs["input"].decode())
            self.assertIn("Run: make", cmd.kwargs["input"].decode())
        self.assertEqual(self.run_cmd.call_count, 2)
        for exc in (FileNotFoundError(), subprocess.TimeoutExpired("zenity", 30)):
            self.run_cmd.side_effect = exc
            self.refused("answer", key=KEY, decision="allow", request_id=PIN)
        self.assertFalse((self.root / "asks" / (KEY + ".answer")).exists())

    def test_symlinked_request_and_dead_hook_are_refused_before_confirmation(self):
        active = self.active_hook()
        confirm = self.enable_answers()
        for pid in (0, -1, 2**40):
            self.write("asks/"+KEY, **dict(active, hook_pid=pid))
            self.refused("answer", key=KEY, decision="allow", request_id=PIN)
        self.write("asks/"+KEY, **active)
        source = self.root / "asks" / (KEY + ".json")
        source.rename(self.root / "other")
        source.symlink_to(self.root / "other")
        self.refused("answer", key=KEY, decision="allow", request_id=PIN)
        confirm.assert_not_called()

    def test_replaced_hook_during_confirmation_is_refused(self):
        active = self.active_hook()
        os.environ["KIRX_MCP_ALLOW_ANSWER"] = "1"

        def replace(*args, **kwargs):
            self.write("asks/"+KEY, **dict(active, what="Run: something else"))
            return subprocess.CompletedProcess(args, 0)

        self.run_cmd.side_effect = replace
        self.refused("answer", key=KEY, decision="allow", request_id=PIN)
        self.assertFalse((self.root / "asks" / (KEY + ".answer")).exists())

    def test_screen_prompt_never_offers_confirmation(self):
        self.write("inbox-snapshot", events=[EVENT])
        confirm = self.enable_answers()

        self.refused("answer", key=KEY, decision="allow", prompt_id=PIN+":80")
        error = mcp.call(dict(name="kirx_answer", arguments=dict(key=KEY, decision="allow", prompt_id=PIN+":80")))
        self.assertIn("Open the pane", error["content"][0]["text"])
        confirm.assert_not_called()
        self.run_cmd.assert_not_called()

    def enable_answers(self):
        os.environ["KIRX_MCP_ALLOW_ANSWER"] = "1"
        return self.enterContext(patch.object(mcp.answer, "confirm_mcp_answer", return_value=True))

    def test_invalid_and_notification_cannot_execute(self):
        self.assertEqual(mcp.handle(request("unknown"))["error"]["code"], -32601)
        self.refused("unknown")
        self.refused("tabs", path="/etc")
        msg = request("tools/call", name="kirx_answer", arguments=dict(key=KEY, decision="allow", prompt_id=PIN+":80"))
        del msg["id"]
        self.assertIsNone(mcp.handle(msg))
        self.run_cmd.assert_not_called()

    def test_tabs_project_live_only_and_bound(self):
        secret = "ghp_" + "x" * 25
        self.write("agents", agents=[dict(self.agent, title=secret, env="private"), dict(AGENT, published_at=time.time()-60)])
        tab = dict(tab_id=1, members=[dict(window_id=7, kind="pane")], title="build")
        self.write("tabs", windows=[dict(kitty_pid=1234, tabs=[tab]*200), dict(kitty_pid=999, tabs=[tab])])
        result = self.call("tabs")
        self.assertEqual(len(result["tabs"]), 100)
        self.assertEqual(result["tabs"][0]["keys"], [KEY])
        self.assertEqual([a["key"] for a in result["agents"]], [KEY])
        self.assertNotIn(secret, str(result))
        self.assertNotIn("private", str(result))

    def test_inbox_unread_limit_and_pins(self):
        self.write("inbox-snapshot", events=[dict(EVENT, status="read"), dict(EVENT, prompt_changed=True)] + [EVENT]*60)
        events = self.call("inbox")["events"]
        self.assertEqual(len(events), 20)
        self.assertNotIn("prompt_id", events[0])
        self.assertNotIn("prompt_id", events[1])
        self.assertEqual(events[1]["key"], KEY)
        self.assertEqual(len(self.call("inbox", limit=500)["events"]), 50)
        self.refused("inbox", limit=False)

    def test_a_live_hook_is_only_for_its_own_event_and_never_fills_a_private_body(self):
        self.active_hook()
        private = dict(EVENT, body="", sources=["hook"])
        self.write("inbox-snapshot", events=[dict(private, kind="done"), dict(private, hook_id="c" * 16),
                                            private, dict(private, hook_id=PIN)])
        *older, current = self.call("inbox")["events"]
        for row in older:
            self.assertNotIn("request_id", row)
            self.assertNotIn("decisions", row)
            self.assertEqual(row["body"], "")
        self.assertEqual((current["request_id"], current["body"]), (PIN, ""))

    def test_inbox_names_a_request_only_while_a_hook_holds_it(self):
        self.write("inbox-snapshot", events=[dict(EVENT, hook_id=PIN, sources=["hook"])])
        (self.root / "asks").mkdir(mode=0o700, exist_ok=True)
        ask = dict(version=mcp.requests.VERSION, secret="ab" * 32, id=PIN, key=KEY, agent="claude", tool="Bash", what="Run: make release", cwd="/work", at=time.time() - 1, until=time.time() + 300, hook_pid=os.getpid())
        for more, held in (({}, True), ({"until": time.time() - 0.5}, False)):
            (self.root / "asks" / (KEY + ".json")).write_text(json.dumps({**ask, **more}))
            event, = self.call("inbox")["events"]
            self.assertEqual((event.get("request_id"), event["body"]), (PIN, "Run: make release") if held else (None, EVENT["body"]))

    def test_a_request_on_a_screen_can_be_denied_by_its_one_time_id_after_a_human_yes(self):
        SEEN = "7" * 16
        from kirx_cli import answer as cli
        self.write("agents", agents=[dict(self.agent, state="waiting", menu_id=PIN, menu_fp=SEEN, question="Do you want to proceed?", published_at=time.time())])
        self.write("inbox-snapshot", events=[dict(EVENT, prompt_fp=SEEN)])
        event, = self.call("inbox")["events"]
        self.assertEqual((event["request_id"], event["decisions"]), (PIN, ["deny"]))
        self.write("inbox-snapshot", events=[dict(EVENT, prompt_fp="f" * 16)])
        self.assertNotIn("request_id", self.call("inbox")["events"][0])
        confirm = self.enable_answers()
        with patch.object(cli, "cancel_menu", return_value="") as cancel:
            self.refused("answer", key=KEY, decision="allow", request_id=PIN)
            self.refused("answer", key=KEY, decision="deny", request_id="f" * 16)
            confirm.return_value = False
            self.refused("answer", key=KEY, decision="deny", request_id=PIN)
            cancel.assert_not_called()
            confirm.return_value = True
            self.assertTrue(self.call("answer", key=KEY, decision="deny", request_id=PIN)["submitted"])
            cancel.assert_called_once_with(KEY, self.agent["agent"], PIN)
            self.assertIn("Escape", confirm.call_args.args[3]["sends"])
            cancel.return_value = "that request is no longer on screen"
            self.refused("answer", key=KEY, decision="deny", request_id=PIN)

    def test_bad_snapshots(self):
        self.write("agents", version=2, agents=[AGENT])
        self.refused("tabs")
        (self.root / "agents.json").write_bytes(b"{" + b" " * 3000000)
        self.refused("tabs")

    def test_invalid_pane(self):
        self.enable_answers()
        for key in ("", 7, "w0.1", "w1.0", "w1.2\n", "w1.2 or all", "../w1.2", "w１.2", "w1234.7/.."):
            with self.subTest(key=key):
                self.refused("read_pane", key=key)
                self.refused("wait_state", key=key, states=["idle"], timeout=0)
                self.refused("answer", key=key, request_id=PIN, decision="allow")
        self.run_cmd.assert_not_called()

    def test_pane_tail_and_target(self):
        with patch.object(mcp, "pane_text", return_value="\n".join(map(str, range(250)))) as read:
            self.assertEqual(self.call("read_pane", key=KEY)["text"].splitlines(), list(map(str, range(190, 250))))
            self.assertEqual(len(self.call("read_pane", key=KEY, max_lines=201)["text"].splitlines()), 200)
            self.refused("read_pane", key=KEY, max_lines=0)
            self.assertEqual(read.call_count, 2)
        self.refused("read_pane", key=KEY)
        self.run_cmd.assert_not_called()

    def test_only_known_panes_on_the_exact_socket(self):
        sock = self.root / "mykitty-1234"
        with socket.socket(socket.AF_UNIX) as endpoint:
            endpoint.bind(str(sock))
            fake = self.root / "kitty"
            seen = self.root / "seen"
            fake.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{seen}'\necho pane\n")
            fake.chmod(0o700)
            with patch.dict(os.environ, PATH=str(self.root), KITTYMUX_SOCKET_DIRS=str(self.root)):
                self.refused("read_pane", key="w1234.8")
                self.assertEqual(self.call("read_pane", key=KEY)["text"], "pane")
                args = seen.read_text().splitlines()
                self.assertEqual(args[:6], ["@", "--to", "unix:" + str(sock), "get-text", "--match", "id:7"])
                fake.write_text("#!/bin/sh\necho unsafe-output\nexit 1\n")
                self.refused("read_pane", key=KEY)
                with patch.object(mcp, "MAX_FILE", 4):
                    fake.write_text("#!/bin/sh\necho too-long\n")
                    with self.assertRaises(mcp.Unavailable):
                        mcp.pane_text(KEY)

    def test_pane_redacts_before_tail(self):
        secret = "sensitive"
        pem = "-----BEGIN " + "RSA PRIVATE KEY-----"
        lines = ["before", pem, secret, "-----END RSA PRIVATE KEY-----", "after"]
        with patch.object(mcp, "pane_text", return_value="\n".join(lines)):
            out = self.call("read_pane", key=KEY, max_lines=3)["text"]
            self.assertNotIn(secret, out)
            self.assertIn("after", out)
        self.assertNotIn(secret, mcp.redact(pem + "\n" + secret))
        self.assertNotIn(secret, mcp.redact(secret + "\n-----END RSA PRIVATE KEY-----"))
        self.assertNotIn(secret, mcp.redact("API_KEY=\r" + secret))

    def test_ordinary_source_logs_diffs_and_tracebacks_stay_readable(self):
        text = '\n'.join(['count = 5', 'x == y', '<div class="a">', 'git log --format=%H',
                          'a = "unfinished', 'error: boom', 'Traceback (most recent call last):',
                          '  File "demo.py", line 2, in check', 'AssertionError: expected=5 actual=4',
                          '- retries = 2', '+ retries = 3', 'class Token:', 'def check_password(value):',
                          'diff --git a/python/kittymux_agentsnap.py b/python/kittymux_agentsnap.py'])
        self.assertEqual(mcp.redact(text), text)
        for line in ('rows = sorted(rows, key=lambda r: r["t"])', "    key = event_key(row)", "<li key={item.id}>", '  "key": "ArrowDown",', "const key = useId()",
                     "def f(key=None, token=None):", "  password: str", "  password: string;", "token = next(tokens)", "self.token = token", "auth: true",
                     'api_key = os.environ["API_KEY"]', 'token = os.getenv("GITHUB_TOKEN")', "user.password = form.password.data", "primary_key=True", "E   KeyError: 'key'"):
            self.assertEqual(mcp.redact(line), line)
        for line in ("key=a1b2c3d4", 'key: "correct-horse-battery-staple"', "SSH key: ssh-ed25519 AAAA", "password = hunter2", '"password": "hunter"', "password: correct horse",
                     'token = Secret("hunter2")', "PASSWORD=open.sesame", "password = open.sesame", "secret_key = 'x'", 'apiKey: "none"', "client-secret: abc", "cookie: sid=1",
                     "password=none1", "token = f`abc`", "-H 'Authorization: x'", "db_url = postgres", 'key=lambda: 1, password="open"', "export TOKEN=x(y"):
            self.assertEqual(mcp.redact(line), "[REDACTED]", line)
        for name in ("api_key", "GITHUB_TOKEN", "userSecret", "password"):
            self.assertEqual(mcp.redact(name + ' = "open\nerror: boom'), "[REDACTED]\nerror: boom")
        self.assertEqual(mcp.redact("aZ4h" * 12), "[REDACTED]")

    def test_redaction(self):
        value = "sensitive" * 3
        for prefix in ("sk-", "sk-proj-", "sk-ant-api03-", "ghp_", "ghr_", "github_pat_", "AKIA", "ASIA", "AIza",
                       "Authorization: Bearer ", "Bearer ", "export DB_URL=", "MY_PASSWORD = ", "api-key: ", "--token ",
                       "https://user:", "AWS_SECRET_ACCESS_KEY=", '{"apiKey": "', "xoxb-", "GITHUB_TOKEN="):
            with self.subTest(prefix=prefix):
                raw = prefix + value + ("@host" if prefix.startswith("https") else "")
                self.assertEqual(mcp.redact("ok\n"+raw+"\nready"), "ok\n[REDACTED]\nready")

    def test_multiline_environment_value_is_masked_before_tailing(self):
        screen = 'export SERVICE_CONFIG="first\nsecond\nthird"\nfinished'
        with patch.object(mcp, "pane_text", return_value=screen):
            self.assertEqual(self.call("read_pane", key=KEY, max_lines=3)["text"],
                             "[REDACTED]\n[REDACTED]\nfinished")

    def test_short_gitlab_token_is_hidden(self):
        secret = "glpat-" + "x" * 20
        self.assertNotIn(secret, mcp.redact("log " + secret))

    def test_exit_wait_only_accepts_tracked_panes_and_real_status(self):
        variables = {}
        def response(cmd):
            self.assertEqual(cmd[-3:], ["ls", "--match", "id:7"])
            return json.dumps([{"tabs": [{"windows": [{"id": 7, "user_vars": variables}]}]}])
        with patch.object(mcp, "pane_socket", return_value=("unix:/private/mykitty-1234", "7")), \
                patch.object(mcp, "bounded_output", side_effect=response):
            self.refused("wait_exit", key=KEY, timeout=0)
            variables["kirx_opener"] = "kitty:1234:1"
            self.assertTrue(self.call("wait_exit", key=KEY, timeout=0)["timed_out"])
            variables["kirx_exit"] = "7"
            self.assertEqual(self.call("wait_exit", key=KEY), {"key": KEY, "timed_out": False, "exit_status": 7})

    def test_wait_detects_two_transitions_in_one_timestamp(self):
        second = int(time.time())
        def publish(state, elapsed):
            mcp.snap.publish(str(self.root), 1234, [dict(AGENT, state=state)], second + elapsed)
            return self.call("tabs")["agents"][0]

        working = publish("working", .01)
        done = publish("done", .04)
        self.assertEqual(working["since"], done["since"])
        cursor = {"revision": working["revision"]} if "revision" in working else {"since": working["since"]}
        self.assertFalse(self.call("wait_state", key=KEY, timeout=0, **cursor)["timed_out"])
        self.assertGreater(done["revision"], working["revision"])
        self.assertEqual(publish("done", .05)["revision"], done["revision"])
        self.assertTrue(self.call("wait_state", key=KEY, revision=done["revision"], timeout=0)["timed_out"])
        working_again = publish("working", .045)
        result = self.call("wait_state", key=KEY, revision=working["revision"], timeout=0)
        self.assertFalse(result["timed_out"])
        self.assertGreater(result["agent"]["revision"], done["revision"])
        self.assertEqual(working_again, result["agent"])
        self.refused("wait_state", key=KEY, revision=True, timeout=0)

    @unittest.skipUnless(sys.platform.startswith("linux"), "inotify")
    def test_wait_sleeps_until_a_snapshot_changes(self):
        import threading
        path = self.root / "agents.json"
        def done():
            self.write("next", agents=[dict(self.agent, state="done")])
            (self.root / "next.json").replace(path)
        with patch.object(mcp, "agents", wraps=mcp.agents) as reads:
            timer = threading.Timer(.65, done)
            timer.start()
            try:
                result = self.call("wait_state", key=KEY, states=["done"], timeout=2)
            finally:
                timer.join()
            self.assertFalse(result["timed_out"])
            self.assertEqual(reads.call_count, 2)

    def publish(self, state, at, pid=1234, wid=7, **more):
        mcp.snap.publish(str(self.root), pid, [dict(AGENT, state=state, window_id=wid, **more)] if state else [], at, alive=lambda _: True)

    def test_events_resume_without_loss_or_repeats(self):
        import kittymux_inbox as inbox
        begin = time.time()
        self.publish("working", begin)
        cursor = self.call("events")
        self.assertEqual((cursor["events"], cursor["live"]), ([], [KEY]))
        self.assertTrue(self.call("events", after=cursor["cursor"], timeout=0)["timed_out"])
        # Two changes at one instant, one with the clock set back, and an event, while nobody listened.
        self.publish("waiting", begin)
        self.publish("done", begin - 5)
        secret = "api_key=" + "x" * 24
        inbox.add(str(self.root), inbox.make_event("done", "claude", "7", "hook", begin, pid=1234, title="claude finished", body=secret))
        got = self.call("events", after=cursor["cursor"], timeout=5)
        self.assertEqual([(e["type"], e.get("state"), e["key"]) for e in got["events"]], [("state", "done", KEY), ("inbox", None, KEY)])
        self.assertNotIn("x" * 24, json.dumps(got))
        self.assertTrue(all(e["version"] == 1 for e in got["events"]))
        # A reader that stopped after the first line gets the second, once.
        rest = self.call("events", after=got["events"][0]["cursor"], timeout=0)
        self.assertEqual(rest["events"], got["events"][1:])
        self.assertTrue(self.call("events", after=got["cursor"], timeout=0)["timed_out"])

    def test_one_events_call_hears_of_every_pane_and_a_filter_still_moves_on(self):
        at = time.time()
        with patch.object(mcp.snap, "_alive", return_value=True):
            self.publish("working", at)
            self.publish("working", at, pid=99, wid=3)
            start = self.call("events")["cursor"]
            self.publish("done", at, pid=99, wid=3)
            self.publish("waiting", at)
            self.assertEqual([e["key"] for e in self.call("events", after=start)["events"]], ["w99.3", KEY])
            mine = self.call("events", after=start, keys=[KEY])
            self.assertEqual([e["key"] for e in mine["events"]], [KEY])
            self.assertTrue(self.call("events", after=mine["cursor"], keys=["w99.3"], timeout=0)["timed_out"])

    def test_events_say_when_the_inbox_forgot_where_a_reader_was(self):
        import kittymux_inbox as inbox
        import kittymux_events
        at = time.time() - 1000
        for n in range(3):
            inbox.add(str(self.root), inbox.make_event("done", "claude", str(n + 1), "hook", at + n * 100, pid=1234, title=f"run {n}", body=""))
        kept = inbox.load(str(self.root))
        t0, _ = kittymux_events._mark(kept[1])
        lost = f"1.{10**17}.{t0}.{'ab' * 8}"
        got = self.call("events", after=lost, timeout=0)["events"]
        self.assertEqual([e["type"] for e in got], ["gap", "inbox", "inbox"])
        self.assertEqual(got[1]["title"], "run 1")
        for bad in ("", "1.2.3", "2" + lost[1:], lost + "\n"):
            self.refused("events", after=bad, timeout=0)

    def test_events_command_prints_lines_to_go_on_from(self):
        env = dict(os.environ, KITTYMUX_STATE=str(self.root))
        self.publish(None, time.time())
        argv = [sys.executable, str(ROOT / "bin/kittymux"), "events"]
        with subprocess.Popen(argv, stdout=subprocess.PIPE, env=env) as proc:
            try:
                live = json.loads(proc.stdout.readline())
                self.assertEqual((live["type"], live["keys"]), ("live", []))
                import kittymux_inbox as inbox
                inbox.add(str(self.root), inbox.make_event("question", "claude", "7", "hook", time.time(), pid=1234, title="Which one?", body=""))
                self.assertTrue(select.select([proc.stdout], [], [], 3)[0], "the change was not printed")
                line = json.loads(proc.stdout.readline())
                self.assertEqual((line["type"], line["kind"], line["key"]), ("inbox", "question", KEY))
                proc.terminate()
                proc.wait(timeout=3)
            finally:
                if proc.poll() is None:
                    proc.kill()
        for cursor, wait, rc, types in ((live["cursor"], "3", 0, ["live", "inbox"]), (line["cursor"], "0", 1, ["live"])):
            with subprocess.Popen([*argv, "--after", cursor, "--once", "--timeout", wait], stdout=subprocess.PIPE, env=env) as proc:
                out, _ = proc.communicate(timeout=10)
            self.assertEqual((proc.returncode, [json.loads(row)["type"] for row in out.splitlines()]), (rc, types))

    def test_a_wait_for_a_pane_that_is_not_there_says_so(self):
        self.write("agents", agents=[])
        self.write("tabs", windows=[{"kitty_pid": 1234, "tabs": [{"tab_id": 1, "members": [{"window_id": 9, "kind": "pane"}]}]}])
        with patch.object(mcp, "NOT_THERE_S", .1):
            began = time.monotonic()
            reply = mcp.handle(request("tools/call", name="kirx_wait_state", arguments=dict(key=KEY, states=["done"], timeout=9)))["result"]
            self.assertIn("Unknown pane", reply["content"][0]["text"])
            self.assertLess(time.monotonic() - began, 3)
            self.assertTrue(self.call("wait_state", key="w1234.9", states=["done"], timeout=.3)["timed_out"])       # a pane without an agent yet

    def test_pane_tools_use_the_same_grant_and_ask_on_the_desktop_only_when_switched_on(self):
        import kittymux_panes as panes
        os.environ.update(KITTY_WINDOW_ID="1", KITTY_PID="1234")
        self.assertLessEqual(set(mcp.CONTROL), {t["name"] for t in mcp.handle(request("tools/list"))["result"]["tools"]})
        done, granted = [], []

        def execute(args, sock, confirm=panes.typed):
            if args.verb == "grant":
                if not confirm("Claude in pane 1 wants to", "/work"):
                    raise mcp.Unavailable("Pane access was not granted.")
                granted.append(args.target)
                return {}
            if not granted:
                raise panes.NoGrant("No grant for this agent.")
            done.append(vars(args))
            return {"key": "w1234.8"}

        with patch.object(panes, "execute", side_effect=execute):
            self.refused("open", command=["make"])
            self.refused("close", key=KEY)
            self.run_cmd.assert_not_called()                                # no dialog of its own accord
            os.environ["KIRX_MCP_ALLOW_ANSWER"] = "1"
            self.run_cmd.return_value.returncode = 1
            self.refused("open", command=["make"])
            self.assertIn("make", self.run_cmd.call_args.kwargs["input"].decode())
            self.assertIn("grant", " ".join(self.run_cmd.call_args.args[0]))
            self.refused("send", key=KEY, text="y")
            self.assertEqual(self.run_cmd.call_count, 1)                    # only opening asks
            self.run_cmd.return_value.returncode = 0
            self.assertEqual(self.call("open", command=["make", "test"], place="tab"), {"key": "w1234.8"})
            self.call("send", key="w1234.8", text="h", enter=True)
            self.call("close", key="w1234.8")
        self.assertEqual([(d["verb"], d["target"]) for d in done], [("open", "1"), ("send", "kitty:1234:8"), ("close", "kitty:1234:8")])
        self.assertEqual((done[0]["command"], done[0]["tab"], done[0]["split"], done[1]["enter"]), (["make", "test"], True, False, True))
        self.refused("open", command=[])
        self.refused("send", key=KEY, text="h", enter="yes")

    def test_wait_state_and_since(self):
        self.assertFalse(self.call("wait_state", key=KEY, states=["waiting"])["timed_out"])
        self.assertFalse(self.call("wait_state", key=KEY, since=41)["timed_out"])
        self.assertTrue(self.call("wait_state", key=KEY, since=42, timeout=0)["timed_out"])
        self.assertTrue(self.call("wait_state", key=KEY, states=["working"], timeout=0)["timed_out"])
        self.refused("wait_state", key=KEY, timeout=0)
        with patch.object(mcp.time, "monotonic", side_effect=[0, 30]):
            self.assertTrue(self.call("wait_state", key=KEY, states=["done"], timeout=999)["timed_out"])

    def test_answers_require_one_exact_binding(self):
        self.enable_answers()
        for args in ({}, {"expect": "allow?"}, {"prompt_id": PIN}, {"prompt_id": PIN+":0"},
                     {"prompt_id": PIN+":80", "request_id": PIN}, {"request_id": PIN}, {"prompt_id": PIN+":80", "expect": ""}):
            self.refused("answer", key=KEY, decision="allow", **args)
        self.refused("answer", key=KEY, decision="text", prompt_id=PIN+":80")
        self.run_cmd.assert_not_called()

    def test_hook_rejects_stale_and_replaced(self):
        os.environ["KIRX_MCP_ALLOW_ANSWER"] = "1"
        self.run_cmd.return_value.returncode = 0
        path = self.root / "asks" / (KEY + ".answer")
        active = self.active_hook()
        for changes in (dict(version=1), dict(id="c"*16), dict(until=0), dict(key="w2.1"), dict(at=time.time()+5)):
            self.write("asks/"+KEY, **{**active, **changes})
            self.refused("answer", key=KEY, decision="allow", request_id=PIN)
            self.assertFalse(path.exists())
        self.write("asks/"+KEY, **active)
        self.call("answer", key=KEY, decision="deny", request_id=PIN)
        self.assertEqual(path.read_bytes(), mcp.requests.seal(active, "deny"))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.run_cmd.assert_called_once()
        self.refused("answer", key=KEY, decision="allow", request_id=PIN)
        self.assertEqual(path.read_bytes(), mcp.requests.seal(active, "deny"))
        self.assertTrue(all(c.args[0][0] == "/usr/bin/zenity" for c in self.run_cmd.call_args_list))

    def test_incomplete_or_redacted_request_cannot_authorize_an_answer(self):
        self.enable_answers()
        for body in ("", "KEY=hidden", "word " * 401):
            self.write("inbox-snapshot", events=[dict(EVENT, body=body)])
            self.assertNotIn("prompt_id", self.call("inbox")["events"][0])
            self.refused("answer", key=KEY, decision="allow", prompt_id=PIN + ":80")
        self.run_cmd.assert_not_called()
        body = "word " * 100
        self.write("inbox-snapshot", events=[dict(EVENT, body=body)])
        event = self.call("inbox")["events"][0]
        self.assertEqual(event["body"], body)
        self.assertNotIn("prompt_id", event)

    def test_wait_reopens_snapshot_without_file_watches(self):
        def change(_):
            self.write("agents", agents=[dict(self.agent, state="done", since=43)])

        with patch("kittymux_board_pane.watch", return_value=None), patch.object(mcp.time, "sleep", side_effect=change):
            result = self.call("wait_state", key=KEY, states=["done"], timeout=1)
        self.assertFalse(result["timed_out"])
        self.assertEqual(result["agent"]["since"], 43)

    def test_even_an_exact_menu_pin_never_reaches_the_cli(self):
        self.enable_answers()
        args = dict(key=KEY, decision="deny", prompt_id=PIN+":80")
        self.write("inbox-snapshot", events=[dict(EVENT, prompt_jump="long")])
        self.refused("answer", **args)
        self.write("inbox-snapshot", events=[EVENT])
        self.write("agents", agents=[dict(self.agent, state="done")])
        self.refused("answer", **args)
        self.run_cmd.assert_not_called()
        self.write("agents", agents=[self.agent])
        self.run_cmd.return_value.returncode = 0
        self.refused("answer", **args)
        self.run_cmd.assert_not_called()
