import kmx_tmp  # noqa: F401  (temp dirs made here are removed at exit)
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "python"))
from kirx_cli import answer, explain, fanout, history, inbox, notify, sessions, sockets  # noqa: E402


class ExplainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = explain

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"KITTYMUX_STATE": self.tmp.name})
        self.env.start()
        self.patches = [mock.patch.object(self.m, "_focused_socket", lambda: "unix:/tmp/mykitty-4321"),
                        mock.patch.object(self.m, "_run", lambda *a, **k: (1, ""))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.env.stop()
        self.tmp.cleanup()

    def write(self, name, text):
        with open(os.path.join(self.tmp.name, name), "w") as f:
            f.write(text)

    def test_describe_event(self):
        d = self.m.describe_event
        self.assertIn("working → done", d({"kind": "state", "frm": "working", "to": "done", "why": "its Stop hook fired"}))
        self.assertIn("its Stop hook fired", d({"kind": "state", "frm": "working", "to": "done", "why": "its Stop hook fired"}))
        self.assertIn("suppressed: worked only 8 s", d({"kind": "notify", "state": "done", "worked": 8, "outcome": "suppressed: worked only 8 s"}))
        self.assertIn("(worked 31 s)", d({"kind": "notify", "state": "done", "worked": 31, "outcome": "sent"}))
        self.assertTrue(d({"kind": "mystery"}))

    def test_read_events_filters_skips_bad_lines_and_keeps_the_newest(self):
        lines = [json.dumps({"t": i, "kind": "state", "w": str(i % 2), "to": "idle", "why": "x"}) for i in range(10)]
        self.write("decisions-1.jsonl", "\n".join(lines[:5] + ["{not json", ""] + lines[5:]) + "\n")
        path = os.path.join(self.tmp.name, "decisions-1.jsonl")
        self.assertEqual([e["t"] for e in self.m.read_events(path, 3)], [7, 8, 9])
        self.assertEqual([e["t"] for e in self.m.read_events(path, 50, "1")], [1, 3, 5, 7, 9])
        self.assertEqual(self.m.read_events(os.path.join(self.tmp.name, "nope.jsonl")), [])

    def test_explain_prints_current_reasons_and_recent_decisions(self):
        self.write("scan-4321.json", json.dumps({"7": {"state": "waiting", "agent": "claude", "why": "the screen shows a permission/question prompt"}}))
        self.write("decisions-4321.jsonl", json.dumps({"t": 1790000000, "kind": "notify", "w": "7", "agent": "claude", "state": "waiting",
                                                       "outcome": "sent"}) + "\n")
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(self.m.explain([]), 0)
        out = buf.getvalue()
        self.assertIn("kitty 4321", out)
        self.assertIn("the screen shows a permission/question prompt", out)
        self.assertIn("notify waiting", out)
        self.assertIn("sent", out)

    def test_explain_never_prints_the_activity(self):
        # the activity is text from the agent's screen (a command line): explain's output may be pasted, and it is no reason
        self.write("scan-4321.json", json.dumps({"7": {"state": "working", "agent": "claude", "why": "busy", "activity": "Bash: calm-otter"}}))
        import io
        from contextlib import redirect_stdout
        for args in ([], ["--json"]):
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(self.m.explain(args), 0)
            self.assertNotIn("calm-otter", buf.getvalue(), args)

    def test_explain_json_and_argument_errors(self):
        self.write("scan-4321.json", json.dumps({"7": {"state": "idle", "agent": "codex", "why": "quiet"}}))
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(self.m.explain(["--json", "--window", "7"]), 0)
        self.assertEqual(json.loads(buf.getvalue())[0]["now"]["7"]["why"], "quiet")
        with mock.patch("sys.stderr"):
            self.assertEqual(self.m.explain(["--window", "x"]), 2)
            self.assertEqual(self.m.explain(["--last", "many"]), 2)
            self.assertEqual(self.m.explain(["--bogus"]), 2)


class InboxCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = inbox
        cls.I = cls.m.kittymux_inbox

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"KITTYMUX_STATE": self.tmp.name})
        self.env.start()
        self.now = 10_000.0

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def add(self, kind, w=1, t=None, **kw):
        ev = self.I.make_event(kind, kw.pop("agent", "claude"), w, kw.pop("source", "agent"), t if t is not None else self.now, pid=4321, tab="my tab", **kw)
        self.I.add(self.tmp.name, ev)
        return ev

    def out(self, argv):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = self.m.inbox(argv)
        return rc, buf.getvalue()

    def test_list_shows_unread_newest_first_and_all_shows_everything(self):
        a = self.add("permission", w=1, t=100.0, body="Claude needs your permission to use Bash")
        self.add("done", w=2, t=200.0)
        self.I.ack(self.tmp.name, 300.0, ids=[a["id"]])
        rc, text = self.out([])
        self.assertEqual(rc, 0)
        self.assertEqual(len(text.strip().splitlines()), 1)
        self.assertIn("done", text)
        rc, text = self.out(["--all"])
        lines = text.strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("done", lines[0])                                     # newest first
        self.assertIn("needs your permission", lines[1])

    def test_watch_forgets_ids_after_compaction(self):
        # Reusing a discarded ID proves it was forgotten. Retained IDs print only once.
        logs = iter([[{"id": i}] for i in (0, 1, 1, 2, 1)])
        clock = iter(range(1, 6))
        def load(_):
            try:
                return next(logs)
            except StopIteration:
                raise KeyboardInterrupt
        with mock.patch.object(self.I, "load", load), mock.patch.object(self.m.time, "sleep"), \
                mock.patch.object(self.m.os, "stat", side_effect=lambda _: mock.Mock(st_mtime=next(clock))):
            rc, text = self.out(["watch"])
        self.assertEqual(rc, 0)
        self.assertEqual([json.loads(line)["id"] for line in text.splitlines()], [1, 2, 1])

    def test_empty_inbox_says_so(self):
        self.assertIn("inbox is empty", self.out([])[1])

    def test_limit_line_shows_the_countdown_and_a_screen_only_finish_says_so(self):
        reset = self.now + 2 * 3600 + 30 * 60
        line = self.m.format_event(self.add("limit", reset_at=reset, body="usage limit reached"), self.now)
        self.assertIn("resets in 2h 30m", line)
        line = self.m.format_event(self.add("done", w=3, source="screen", confidence="low"), self.now)
        self.assertIn("judged from the screen", line)
        for kind, mark in (("permission", "●"), ("error", "!"), ("done", "✓")):
            self.assertTrue(self.m.format_event(self.add(kind, w=4), self.now).startswith(mark), kind)
        self.assertTrue(self.m.format_event({"kind": "info"}, 0.0))          # a bare event still formats

    def test_ack_clear_and_usage_errors(self):
        e = self.add("question", w=5)
        self.assertEqual(self.out(["ack", e["id"]])[0], 0)
        self.assertEqual(self.I.load(self.tmp.name)[0]["status"], "read")
        self.add("permission", w=6, t=self.now + 500)
        self.assertEqual(self.out(["clear"])[0], 0)
        self.assertEqual({x["status"] for x in self.I.load(self.tmp.name)}, {"read", "dismissed"})
        with mock.patch("sys.stderr"):
            self.assertEqual(self.m.inbox(["ack"]), 2)
            self.assertEqual(self.m.inbox(["bogus"]), 2)
            self.assertEqual(self.m.inbox(["--limit", "x"]), 2)

    def test_json_limit_keeps_counts_and_reads_once(self):
        self.add("done", w=1)
        newest = self.add("permission", w=2, t=self.now + 1)
        with mock.patch.object(self.I, "load", wraps=self.I.load) as load:
            rc, out = self.out(["--json", "--limit", "1"])
        self.assertEqual(rc, 0)
        snap = json.loads(out)
        self.assertEqual([e["id"] for e in snap["events"]], [newest["id"]])
        self.assertEqual((snap["unread"], snap["needs_you"]), (2, 1))
        load.assert_called_once()

    def test_json_is_the_documented_snapshot(self):
        self.add("limit", reset_at=self.now + 60)
        rc, text = self.out(["--json"])
        snap = json.loads(text)
        self.assertEqual((snap["version"], snap["unread"], snap["events"][0]["kind"]), (1, 1, "limit"))

    def test_jump_focuses_the_window_acks_it_and_prefers_needs_you(self):
        self.add("done", w=2, t=self.now + 50)
        self.add("permission", w=1, t=self.now)                              # older, but it needs you
        calls = []
        with mock.patch.object(self.m, "_inbox_socket", lambda pid: "unix:/tmp/mykitty-4321"), \
                mock.patch.object(sockets, "_run", lambda cmd, t=3.0: (calls.append(cmd) or (0, ""))), mock.patch.object(shutil, "which", lambda n: None):
            self.assertEqual(self.m.inbox(["jump"]), 0)
        self.assertIn(["scroll-window", "--match", "id:1", "end"], [c[4:] for c in calls])
        self.assertEqual(calls[0][-2:], ["--match", "id:1"])                  # window 1: the one that needs you
        self.assertEqual([e["status"] for e in self.I.load(self.tmp.name)], ["unread", "read"])

    def test_jump_fails_cleanly_when_the_kitty_or_window_is_gone(self):
        self.add("permission", w=1)
        with mock.patch("sys.stderr"), mock.patch.object(self.m, "_inbox_socket", lambda pid: None):
            self.assertEqual(self.m.inbox(["jump"]), 1)
        with mock.patch("sys.stderr"), mock.patch.object(self.m, "_inbox_socket", lambda pid: "unix:/x"), mock.patch.object(sockets, "_run", lambda *a, **k: (1, "")):
            self.assertEqual(self.m.inbox(["jump"]), 1)
        self.assertEqual(self.I.load(self.tmp.name)[0]["status"], "unread")   # a failed jump acknowledges nothing


class SessionsCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = sessions

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"KITTYMUX_STATE": self.tmp.name, "XDG_CONFIG_HOME": os.path.join(self.tmp.name, "xdg")})
        self.env.start()
        self.sdir = os.path.join(self.tmp.name, "sessions")

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def run_cli(self, fn, argv):
        import io
        from contextlib import redirect_stdout, redirect_stderr
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = fn(argv)
        return rc, out.getvalue(), err.getvalue()

    # probing
    def test_probe_requires_every_expected_flag_in_the_clis_own_help(self):
        run = lambda text: (lambda *a, **k: types.SimpleNamespace(stdout=text, stderr=""))        # noqa: E731
        d = {"probe": {"args": ["--help"], "expect": ["--resume", "--continue"]}}
        self.assertEqual(self.m.probe_agent("x", d, which=lambda n: "/bin/x", run=run("--resume --continue"))[0], True)
        ok, detail, _ = self.m.probe_agent("x", d, which=lambda n: "/bin/x", run=run("--resume only"))
        self.assertFalse(ok)
        self.assertIn("--continue", detail)
        self.assertEqual(self.m.probe_agent("x", d, which=lambda n: None, run=run(""))[1], "not installed")
        self.assertFalse(self.m.probe_agent("x", d, which=lambda n: "/bin/x", run=mock.Mock(side_effect=OSError))[0])

    def test_probe_results_are_cached_per_executable(self):
        calls = []

        def probe(name, d):
            calls.append(name)
            return True, "ok", "/bin/x"
        agents = {"x": {"probe": {"expect": ["a"]}}}
        cache = os.path.join(self.tmp.name, "check.json")
        with mock.patch.object(self.m.shutil, "which", lambda n: "/bin/sh"):
            self.assertTrue(self.m.agent_enabled("x", agents, cache, 1000.0, probe))
            self.assertTrue(self.m.agent_enabled("x", agents, cache, 1100.0, probe))              # cached
            self.assertEqual(len(calls), 1)
            self.assertTrue(self.m.agent_enabled("x", agents, cache, 1000.0 + self.m.CHECK_TTL_S + 1, probe))   # expired: probed again
            self.assertEqual(len(calls), 2)
        self.assertFalse(self.m.agent_enabled("unknown", agents, cache, 1000.0, probe))
        self.assertEqual(oct(os.stat(cache).st_mode & 0o777), "0o600")

    # templates
    def test_every_shipped_template_renders_and_is_a_valid_kitty_session(self):
        for name in ("plain", "agent", "duo", "review"):
            self.assertIn(name, self.m.list_templates())
        for name in sorted(self.m.list_templates()):
            rc, out, err = self.run_cli(self.m.sessions_new, [f"t-{name}", "--template", name, "--cwd", self.tmp.name, "--agent", "claude"])
            self.assertEqual(rc, 0, (name, err))
            text = open(os.path.join(self.sdir, f"t-{name}.kitty-session"), encoding="utf-8").read()
            self.assertNotRegex(re.sub(r"#.*", "", text), r"@[A-Z0-9_]+@|@Q:", name)               # nothing left unfilled
            self.assertEqual(stat_mode(os.path.join(self.sdir, f"t-{name}.kitty-session")), 0o600)

    def test_new_validates_name_template_cwd_and_refuses_to_overwrite(self):
        self.assertEqual(self.run_cli(self.m.sessions_new, ["../evil"])[0], 2)
        self.assertEqual(self.run_cli(self.m.sessions_new, ["ok", "--template", "nope"])[0], 2)
        self.assertEqual(self.run_cli(self.m.sessions_new, ["ok", "--cwd", "/definitely/not/here"])[0], 2)
        self.assertEqual(self.run_cli(self.m.sessions_new, ["ok", "--agent", "x; rm -rf ~"])[0], 2)
        self.assertEqual(self.run_cli(self.m.sessions_new, ["ok", "--cwd", self.tmp.name])[0], 0)
        self.assertEqual(self.run_cli(self.m.sessions_new, ["ok", "--cwd", self.tmp.name])[0], 1)       # exists
        self.assertEqual(self.run_cli(self.m.sessions_new, ["ok", "--cwd", self.tmp.name, "--force"])[0], 0)

    def test_a_path_with_spaces_and_quotes_stays_one_token_in_the_template(self):
        import shlex
        weird = os.path.join(self.tmp.name, "my 'odd' project")
        os.makedirs(weird)
        self.assertEqual(self.run_cli(self.m.sessions_new, ["w", "--template", "agent", "--cwd", weird])[0], 0)
        cd = next(l for l in open(os.path.join(self.sdir, "w.kitty-session")).read().splitlines() if l.startswith("cd "))
        self.assertEqual(shlex.split(cd), ["cd", weird])

    def test_a_users_own_template_wins(self):
        udir = os.path.join(self.tmp.name, "xdg", "kittymux", "templates")
        os.makedirs(udir)
        with open(os.path.join(udir, "agent.kitty-session"), "w") as f:
            f.write("# mine\nnew_tab @NAME@\n")
        self.assertEqual(self.run_cli(self.m.sessions_new, ["u", "--template", "agent", "--cwd", self.tmp.name])[0], 0)
        self.assertIn("# mine", open(os.path.join(self.sdir, "u.kitty-session")).read())

    # files
    def test_rewrite_file_is_atomic_private_and_idempotent(self):
        os.makedirs(self.sdir)
        path = os.path.join(self.sdir, "s.kitty-session")
        with open(path, "w") as f:
            f.write("launch 'kitty-unserialize-data={\"id\": 1}' --var=kittymux_status=working --var=kittymux_resume=exact "
                    "--var=kittymux_sid=0a1b2c3d-0000-4000-8000-000000000001 /usr/bin/claude --model x\n")
        os.chmod(path, 0o644)
        with mock.patch.object(self.m, "agent_enabled", lambda n, a, *k: True):
            first = self.m.rewrite_file(path, direct=True)
            second = self.m.rewrite_file(path, direct=True)
        self.assertEqual(len(first), 1)
        self.assertEqual(first, second)
        text = open(path).read()
        self.assertIn("--resume 0a1b2c3d-0000-4000-8000-000000000001", text)
        self.assertNotIn("kittymux_status", text)
        self.assertEqual(stat_mode(path), 0o600)
        self.assertFalse(os.path.exists(path + ".tmp"))

    def test_rewrite_file_by_default_makes_the_agent_window_ask(self):
        import shlex
        os.makedirs(self.sdir)
        path = os.path.join(self.sdir, "s.kitty-session")
        with open(path, "w") as f:
            f.write("launch 'kitty-unserialize-data={\"id\": 1}' --var=kittymux_resume=exact "
                    "--var=kittymux_sid=0a1b2c3d-0000-4000-8000-000000000001 /usr/bin/claude --model x\n")
        with mock.patch.object(self.m, "agent_enabled", lambda n, a, *k: True):
            first = self.m.rewrite_file(path)
            second = self.m.rewrite_file(path)
        self.assertEqual((len(first), second), (1, []))
        tokens = shlex.split(open(path).read())
        self.assertEqual(tokens[-3:-1], ["resume-prompt", "--info"])
        self.assertTrue(os.access(tokens[-4], os.X_OK))                              # the wrapper it launches is this install's kittymux

    def test_history_and_recover_read_the_journal(self):
        import kittymux_journal as J
        import time
        sid = "0a1b2c3d-0000-4000-8000-000000000001"
        work = os.path.join(self.tmp.name, "proj")
        os.makedirs(work)
        now = time.time()
        recs = {}
        J.observe(recs, {"agent": "claude", "sid": sid, "cwd": work, "tab": "api work", "argv": ["/usr/bin/claude", "--model", "x"], "state": "working",
                         "kitty_pid": 2 ** 22 + 5, "wid": 3, "mode": ""}, now - 900)
        J.observe(recs, {"agent": "claude", "sid": sid, "cwd": work, "tab": "api work", "argv": ["/usr/bin/claude", "--model", "x"], "state": "done",
                         "kitty_pid": 2 ** 22 + 5, "wid": 3, "mode": ""}, now - 600)
        J.observe(recs, {"agent": "codex", "sid": None, "cwd": "/gone/dir", "tab": "x", "argv": ["codex"], "state": "idle", "kitty_pid": 2 ** 22 + 5, "wid": 4,
                         "mode": ""}, now - 600)
        J.flush(self.tmp.name, recs, now)
        rc, out, _ = self.run_cli(self.m.sessions_history, [])
        self.assertEqual(rc, 0)
        self.assertIn("2 agent sessions", out)
        self.assertIn("1 runs finished", out)
        rc, out, _ = self.run_cli(self.m.sessions_history, ["--json", "--since", "1h"])
        self.assertEqual(json.loads(out)["insights"]["sessions"], 2)
        recs2 = J.load(self.tmp.name)
        filler = "q" * 14                                                            # built at run time: nothing credential-shaped in the repository
        recs2[f"claude:{sid}"]["argv"] = ["/usr/bin/claude", "--api-key", filler]
        J.flush(self.tmp.name, recs2, now)
        self.assertNotIn(filler, self.run_cli(self.m.sessions_history, ["--json"])[1])             # pasted output carries no secret
        from pathlib import Path
        Path(self.sdir).mkdir(exist_ok=True)
        victim = Path(self.tmp.name, "untouched")
        victim.write_text("original")
        Path(self.sdir, "recovered.kitty-session").symlink_to(victim)
        with mock.patch.object(self.m, "agent_enabled", lambda n, a, *k: True):
            rc, out, _ = self.run_cli(self.m.sessions_recover, ["--since", "1h"])
        self.assertEqual(rc, 0)
        text = open(os.path.join(self.sdir, "recovered.kitty-session")).read()
        self.assertEqual(victim.read_text(), "original")
        self.assertNotIn(filler, text)
        self.assertNotIn("<redacted>", text)
        self.assertNotIn("--api-key", text)
        self.assertIn(sid, text)
        self.assertIn("new_tab api work", text)
        self.assertIn("resume-prompt", text)
        self.assertNotIn("/gone/dir", text)                                          # a directory that no longer exists is not recovered
        self.assertEqual(stat_mode(os.path.join(self.sdir, "recovered.kitty-session")), 0o600)
        self.assertEqual(self.run_cli(self.m.sessions_recover, ["bad/name"])[0], 2)

    def test_recover_with_nothing_to_do_says_so(self):
        rc, out, _ = self.run_cli(self.m.sessions_recover, [])
        self.assertEqual(rc, 0)
        self.assertIn("nothing to recover", out)
        self.assertFalse(os.path.exists(os.path.join(self.sdir, "recovered.kitty-session")))

    def test_find_session_and_restore_use_kittys_own_goto_session_when_inside_kitty(self):
        os.makedirs(self.sdir)
        for n, t in (("old", 100), ("new", 200)):
            p = os.path.join(self.sdir, n + ".kitty-session")
            open(p, "w").close()
            os.utime(p, (t, t))
        self.assertTrue(self.m._find_session("last").endswith("new.kitty-session"))
        self.assertTrue(self.m._find_session("old").endswith("old.kitty-session"))
        self.assertIsNone(self.m._find_session("../../etc/passwd"))
        calls = []
        # sessions_restore asks _focused_socket (not _target_socket): patching the one it calls keeps the test from
        # depending on whether it runs inside a kitty, where discovery would otherwise record a `kitty @ ls` first
        with mock.patch.object(self.m, "_focused_socket", lambda: "unix:/tmp/mykitty-1"), mock.patch.object(self.m, "_run", lambda cmd, t=3.0: (calls.append(cmd) or (0, ""))):
            rc, out, _ = self.run_cli(self.m.sessions_restore, ["old"])
        self.assertEqual(rc, 0)
        self.assertEqual(calls, [["kitty", "@", "--to", "unix:/tmp/mykitty-1", "action", "goto_session", self.m._find_session("old")]])

    def test_usage_errors(self):
        self.assertEqual(self.run_cli(self.m.sessions, ["bogus"])[0], 2)
        self.assertEqual(self.run_cli(self.m.sessions_save, ["bad/name"])[0], 2)


def stat_mode(path):
    return os.stat(path).st_mode & 0o777


class LifecycleCliTests(unittest.TestCase):
    """pin / unpin / settle / unsettle and the lifecycle of reopenable conversations — always against a throwaway state dir."""

    @classmethod
    def setUpClass(cls):
        cls.m = history

    def setUp(self):
        import tempfile
        import time as _t
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"KITTYMUX_STATE": self.tmp.name, "KITTY_WINDOW_ID": ""})
        self.env.start()
        import sys
        sys.path.insert(0, os.path.join(ROOT, "python"))
        import kittymux_journal as J
        self.J, self.now = J, _t.time()
        self.work = os.path.join(self.tmp.name, "w")
        os.makedirs(self.work)
        recs = {}
        for i, (sid, age) in enumerate((("0a1b2c3d-0000-4000-8000-00000000000a", 600), ("0a1b2c3d-0000-4000-8000-00000000000b", 5 * 86400))):
            J.observe(recs, {"agent": "claude", "sid": sid, "cwd": self.work, "tab": f"t{i}", "argv": ["claude"], "state": "idle", "kitty_pid": 2 ** 22 + 9, "wid": i + 1, "mode": ""}, self.now - age)
        J.flush(self.tmp.name, recs, self.now)
        self.keys = sorted(recs)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def run_cli(self, fn, *a):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = fn(*a)
        return rc, out.getvalue(), err.getvalue()

    def flags(self, key):
        return {k: v for k, v in self.J.load(self.tmp.name)[key].items() if k in ("pinned", "settled")}

    def test_reopen_takes_the_newest_close_whichever_way_it_was_kept(self):
        from kirx_cli import undo
        for since_kept, back in ((5, False), (-5, True)):
            recs = self.J.load(self.tmp.name)
            recs[self.keys[1]]["closed"] = self.now - 30 + since_kept                  # last seen days ago, closed just now
            self.J._write(self.tmp.name, {"version": 1, "records": recs})
            row = {"id": 3, "name": "api", "agent": True, "closed": self.now - 30, "until": self.now + 9}
            with self.subTest(back=back), mock.patch.object(self.m, "_focused_socket", return_value="unix:/x"), mock.patch.object(undo, "kept", return_value=[row]), \
                    mock.patch.object(undo, "bring_back", return_value=True) as bring, mock.patch.object(self.m, "reopen_entry", return_value=True) as start:
                self.assertEqual(self.run_cli(self.m.reopen, [])[0], 0)
                self.assertEqual((bring.called, start.called), (back, not back))
                if not back:
                    self.assertEqual(start.call_args.args[0]["key"], self.keys[1])

    def test_reopen_passes_over_a_record_whose_close_time_is_damaged(self):
        recs = self.J.load(self.tmp.name)
        recs[self.keys[0]]["closed"], recs[self.keys[1]]["closed"] = "soon", self.now - 30
        self.J._write(self.tmp.name, {"version": 1, "records": recs})
        with mock.patch.object(self.m, "_focused_socket", return_value="unix:/x"), mock.patch("kirx_cli.undo.kept", return_value=[]), mock.patch.object(self.m, "reopen_entry", return_value=True) as start:
            self.assertEqual(self.run_cli(self.m.reopen, [])[0], 0)
        self.assertEqual(start.call_args.args[0]["key"], self.keys[1])
        self.assertIn("1 damaged record", " ".join(self.J.health(self.tmp.name)))

    def test_reopen_says_what_it_leaves_out_of_the_command(self):
        """The prompt in the tab looks the words up by the session: without one, only this can say it."""
        recs = {"claude:w9.1": {"agent": "claude", "sid": "", "cwd": self.work, "argv": ["claude", "--api-key", "x" * 12], "last": self.now, "kitty_pid": 2 ** 22 + 9, "wid": 3}}
        self.J.flush(self.tmp.name, recs, self.now)
        row = next(r for r in self.m._reopenable(self.now) if r["key"] == "claude:w9.1")
        with mock.patch.object(self.m, "_launch_tab_before_scratch", return_value=True):
            rc, _out, err = self.run_cli(self.m.reopen_entry, row, "unix:/x")
        self.assertTrue(rc)
        self.assertIn("started without --api-key", err)

    def test_closed_conversations_are_recent_or_settled_by_age_and_a_pin_beats_age(self):
        life = {e["key"]: e["lifecycle"] for e in self.m._reopenable(self.now)}
        self.assertEqual(sorted(life.values()), ["recent", "settled"])
        old = next(k for k, v in life.items() if v == "settled")
        self.assertEqual(self.run_cli(self.m.lifecycle_verb, "pin", [old])[0], 0)
        self.assertEqual({e["key"]: e["lifecycle"] for e in self.m._reopenable(self.now)}[old], "pinned")
        self.assertEqual(self.flags(old), {"pinned": True, "settled": False})
        self.assertEqual(self.run_cli(self.m.lifecycle_verb, "unpin", [old])[0], 0)
        self.assertEqual({e["key"]: e["lifecycle"] for e in self.m._reopenable(self.now)}[old], "settled")

    def test_a_unique_prefix_is_enough_and_a_shared_one_is_refused(self):
        recs = self.J.load(self.tmp.name)
        odd = dict(next(iter(recs.values())))
        recs["codex:uniq-session"] = odd
        self.J.flush(self.tmp.name, recs, self.now)
        self.assertEqual(self.run_cli(self.m.lifecycle_verb, "pin", ["codex:uniq"])[0], 0)
        self.assertTrue(self.flags("codex:uniq-session")["pinned"])
        rc, _o, err = self.run_cli(self.m.lifecycle_verb, "pin", [self.keys[0][:20]])               # both claude keys share this prefix
        self.assertEqual(rc, 1)
        self.assertIn("several conversations match", err)

    def test_settle_and_unsettle_a_recent_conversation(self):
        recent = next(e["key"] for e in self.m._reopenable(self.now) if e["lifecycle"] == "recent")
        self.assertEqual(self.run_cli(self.m.lifecycle_verb, "settle", [recent])[0], 0)
        self.assertEqual({e["key"]: e["lifecycle"] for e in self.m._reopenable(self.now)}[recent], "settled")
        self.assertEqual(self.run_cli(self.m.lifecycle_verb, "unsettle", [recent])[0], 0)
        self.assertEqual({e["key"]: e["lifecycle"] for e in self.m._reopenable(self.now)}[recent], "recent")

    def test_the_settle_age_is_configurable_within_sane_bounds(self):
        with mock.patch.dict(os.environ, {"KITTYMUX_SETTLE_DAYS": "30"}):
            self.assertEqual(sorted(e["lifecycle"] for e in self.m._reopenable(self.now)), ["recent", "recent"])
        for bad in ("0", "-3", "9999", "soon", ""):
            with mock.patch.dict(os.environ, {"KITTYMUX_SETTLE_DAYS": bad}):
                self.assertEqual(self.m.kittymux_pick._settle_after(), self.J.SETTLE_AFTER_S, bad)

    def test_unknown_options_ambiguity_and_missing_records_are_refused_and_change_nothing(self):
        before = self.J.load(self.tmp.name)
        for args in (["--bogus"], ["nosuchkey"], ["claude:"], []):                                          # "claude:" matches both; [] has no window to mean
            rc, _out, err = self.run_cli(self.m.lifecycle_verb, "pin", args)
            self.assertEqual(rc, 1, args)
            self.assertTrue(err, args)
        self.assertEqual(self.J.load(self.tmp.name), before)


class FanoutCliTests(unittest.TestCase):
    """`kittymux fanout` against a real repository, fake agents on PATH (fake_reader.py), and kitty's launch replaced by a recorder."""
    AGENTS = ("claude", "codex", "devin", "opencode", "cursor-agent", "grok", "droid", "agy")

    @classmethod
    def setUpClass(cls):
        cls.m = fanout

    def setUp(self):
        import subprocess
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.repo, self.state, self.bin = (os.path.join(self.tmp.name, n) for n in ("repo", "state", "bin"))
        for d in (self.repo, self.state, self.bin):
            os.makedirs(d)
        self.git = ["git", "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=self.repo, check=True)
        with open(os.path.join(self.repo, "a.txt"), "w") as f:
            f.write("one\n")
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        subprocess.run(self.git + ["commit", "-qm", "init"], cwd=self.repo, check=True)
        for a in self.AGENTS:
            shutil.copy(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_reader.py"), os.path.join(self.bin, a))
            os.chmod(os.path.join(self.bin, a), 0o755)
        self.env = mock.patch.dict(os.environ, {"KITTYMUX_STATE": self.state, "XDG_CONFIG_HOME": os.path.join(self.tmp.name, "xdg"), "PATH": self.bin + ":" + os.environ["PATH"]})
        self.env.start()
        self.launched = []
        only_ours = lambda name, *a, **k: os.path.join(self.bin, name) if os.path.exists(os.path.join(self.bin, name)) else None        # noqa: E731
        self.p0 = mock.patch.object(self.m.shutil, "which", only_ours)                                  # the agents installed on THIS machine must not matter
        self.p0.start()
        self.p1 = mock.patch.object(self.m, "_focused_socket", lambda: "unix:/fake")
        self.p2 = mock.patch.object(self.m, "_launch_tab_before_scratch", lambda sock, make: (self.launched.append(make(False)), True)[1])
        self.p1.start()
        self.p2.start()

    def tearDown(self):
        self.p2.stop()
        self.p1.stop()
        self.p0.stop()
        self.env.stop()
        self.tmp.cleanup()

    def invoke(self, *argv):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = self.m.fanout(list(argv))
        return rc, out.getvalue(), err.getvalue()

    run_cli = invoke

    def start(self, launched):
        """Run what kitty was asked to run, in that folder: what the agent got, and whether it had to ask."""
        import subprocess
        log = tempfile.mkdtemp(dir=self.tmp.name)
        cwd = next(x[len("--cwd="):] for x in launched if x.startswith("--cwd="))
        subprocess.run(launched[launched.index("--") + 1:], cwd=cwd, env={**os.environ, "FANOUT_LOG": log}, stdin=subprocess.DEVNULL, check=True, timeout=20)
        with open(os.path.join(log, os.listdir(log)[0])) as f:
            return json.load(f)

    def test_every_agent_reads_the_whole_task_without_asking_and_it_is_in_no_command_line(self):
        task = "fix the login bug\nkeep `tests` green"
        for words, stdin in ((task, ""), ("-", task + "\n")):                        # the short form, and the one for secrets
            self.launched.clear()
            with mock.patch.object(sys, "stdin", io.StringIO(stdin)):
                rc, out, err = self.invoke(words, "claude,codex,devin,opencode,cursor-agent,grok,droid", "--name", "s" if stdin else "w", "--cwd", self.repo)
            self.assertEqual((rc, err), (0, ""))
            self.assertEqual(len(self.launched), 7)
            for a in self.launched:
                got = self.start(a)
                self.assertEqual((got["task"], got["asked"]), (task + "\n", False), got)
                self.assertNotIn("login bug", str(a))
                self.assertTrue(got["cwd"].endswith(f".worktrees/{'s' if stdin else 'w'}-{got['agent']}"), got)
        self.assertIn("fanout compare s", out)
        self.assertNotIn("login bug", json.dumps(self.m.kittymux_fanout.load(self.state)))

    def test_an_agent_that_cannot_be_given_a_file_gets_the_task_in_its_prompt_unsent(self):
        placed, why = [], ["Antigravity is not at its normal prompt", ""]

        def put(key, agent, reply_id, text, sock):
            placed.append((key, agent, reply_id, text))
            return why.pop(0)
        window = {"id": 9, "cwd": os.path.join(self.repo, ".worktrees", "g-agy"), "user_vars": {"kittymux_agent": "agy"}}
        with mock.patch.object(self.m, "put_in_prompt", put), mock.patch.object(self.m, "_ls", lambda sock, fresh=False: [{"tabs": [{"windows": [window]}]}]), \
             mock.patch.object(self.m, "_socket_pid", lambda sock: 4242), mock.patch.object(self.m.time, "sleep", lambda s: None):
            rc, out, err = self.invoke("fix it all", "agy", "--name", "g", "--cwd", self.repo)
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(placed, [("w4242.9", "agy", None, "fix it all")] * 2)        # waited for the prompt, then put it there once
        self.assertEqual(self.launched[0][-1], os.path.join(self.bin, "agy"))         # nothing on its command line
        self.assertIn("Press Enter there to send", out)

    def test_the_task_goes_to_the_kitty_that_was_asked_whatever_its_socket_is_called(self):
        from kirx_cli import answer as A
        window, asked = {"id": 9, "cwd": os.path.join(self.repo, ".worktrees", "g-agy"), "user_vars": {"kittymux_agent": "agy"}}, []
        with mock.patch.object(self.m, "_ls", lambda sock, fresh=False: [{"tabs": [{"windows": [window]}]}]), mock.patch.object(A, "_run", lambda cmd, _t: (asked.append(cmd), (0, '{"ok": true}'))[1]):
            rc, _out, err = self.invoke("fix it all", "agy", "--name", "g", "--cwd", self.repo)
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(asked[0][:7], ["kitty", "@", "--to", "unix:/fake", "kitten", "--match", "id:9"])

    def test_a_task_no_prompt_can_take_is_refused_before_anything_is_made(self):
        for task in ("x", "123", "fix\u00a0it"):
            rc, _out, err = self.invoke(task, "claude,agy", "--name", "p", "--cwd", self.repo)
            self.assertEqual((rc, self.launched, os.path.exists(os.path.join(self.repo, ".worktrees"))), (2, [], False), task)
            self.assertIn("agy", err)
        self.assertEqual(self.invoke("x", "claude", "--name", "p", "--cwd", self.repo)[0], 0)          # a file takes any task

    def test_an_agent_that_can_get_the_task_neither_way_is_not_started(self):
        import subprocess
        os.mkdir(os.path.join(self.repo, ".kirx"))                                   # the project's own: never written into
        with open(os.path.join(self.repo, ".kirx", "notes"), "w") as f:
            f.write("theirs")
        subprocess.run(["git", "add", ".kirx"], cwd=self.repo, check=True)
        subprocess.run(self.git + ["commit", "-qm", "theirs"], cwd=self.repo, check=True)
        put = []
        with mock.patch.object(self.m, "_put_tasks", lambda sock, items, prompt: (put.extend(i["agent"] for i in items), 0)[1]):
            rc, _out, err = self.invoke("fix it all", "devin,claude,opencode", "--name", "k", "--cwd", self.repo)
        self.assertEqual((rc, len(self.launched), put), (1, 1, ["claude"]))
        self.assertIn(".kirx", err)
        self.assertEqual([w in err for w in ("devin", "opencode", "claude")], [True, True, False])

    def test_fanout_starts_the_status_relay_when_the_switch_is_on(self):
        os.environ.pop("KITTYMUX_RELAY", None)
        open(os.path.join(self.state, "relay-on"), "a").close()
        rc, _out, err = self.run_cli("fix it", "claude", "--name", "rel", "--cwd", self.repo)
        self.assertEqual(rc, 0, err)
        a = self.launched[0]
        i = a.index("--")
        relay = os.path.join(self.m.HOME_DIR, "bin", "mux-pty")
        self.assertEqual(a[i + 1:i + 3], [relay, "--"])
        self.assertTrue(a[i + 3].endswith("/claude"), a)

    def test_a_hostile_prompt_stays_in_a_private_file_until_clean(self):
        evil = 'x"; touch /tmp/pwned; `id` $(id)'
        self.assertEqual(self.run_cli(evil, "claude", "--name", "h", "--cwd", self.repo)[0], 0)
        self.assertNotIn(evil, str(self.launched[0]))
        task = os.path.join(self.repo, ".worktrees", "h-claude", ".kirx", "task.md")
        self.assertEqual(stat_mode(task), 0o600)
        with open(task) as f:
            self.assertEqual(f.read(), evil + "\n")
        self.assertEqual(self.run_cli("clean", "h", "--yes")[0], 0)
        self.assertFalse(os.path.exists(task))
        self.assertFalse(os.path.exists("/tmp/pwned"))

    def test_refusals_change_nothing(self):
        cases = [(("p", "nosuch"), 2), (("p", "claude,gemini"), 1), (("-x", "claude"), 2), (("", "claude"), 2), (("p",), 2),
                 (("p", "claude", "--name", "bad name"), 2), (("p", "claude", "--base", "nosuchref"), 1), (("p", "claude", "--bogus"), 2)]
        for args, want in cases:
            rc, _o, err = self.run_cli(*args, "--cwd", self.repo) if "--bogus" not in args else self.run_cli(*args)
            self.assertEqual(rc, want, (args, err))
        plain = os.path.join(self.tmp.name, "plain")
        os.makedirs(plain)
        self.assertEqual(self.run_cli("p", "claude", "--cwd", plain)[0], 1)                         # not a git repository
        self.assertEqual(self.launched, [])
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".worktrees")))                     # nothing was created by any refusal

    def test_no_kitty_socket_refuses_before_creating_anything(self):
        with mock.patch.object(self.m, "_focused_socket", lambda: None):
            self.assertEqual(self.run_cli("p", "claude", "--name", "n", "--cwd", self.repo)[0], 1)
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".worktrees")))

    def test_a_name_that_exists_is_refused_not_reused(self):
        self.assertEqual(self.run_cli("p", "claude", "--name", "dup", "--cwd", self.repo)[0], 0)
        rc, _o, err = self.run_cli("p", "claude", "--name", "dup", "--cwd", self.repo)
        self.assertEqual(rc, 1)
        self.assertIn("already exists", err)

    def test_compare_list_and_clean(self):
        self.assertEqual(self.run_cli("p", "claude,codex", "--name", "c", "--cwd", self.repo)[0], 0)
        rec = self.m.kittymux_fanout.load(self.state)["c"]
        with open(os.path.join(rec["agents"][0]["path"], "a.txt"), "a") as f:
            f.write("two\nthree\n")
        rc, out, _ = self.run_cli("compare", "c")
        self.assertEqual(rc, 0)
        lines = {l.split()[0]: l for l in out.splitlines()[1:]}
        self.assertIn("1 file +2", lines["claude"])
        self.assertIn("no changes", lines["codex"])
        self.assertIn("c", self.run_cli("list")[1])
        rc, out, _ = self.run_cli("clean", "c")                                                     # dry run
        self.assertIn("dry run", out)
        self.assertTrue(os.path.isdir(rec["agents"][0]["path"]))
        rc, out, _ = self.run_cli("clean", "c", "--yes")
        self.assertIn("kept claude", out)                                                           # it has uncommitted work
        self.assertTrue(os.path.isdir(rec["agents"][0]["path"]))
        self.assertFalse(os.path.exists(rec["agents"][1]["path"]))
        self.assertIn("c", self.m.kittymux_fanout.load(self.state))                                 # not forgotten while something is kept
        self.run_cli("clean", "c", "--yes", "--force")
        self.assertFalse(os.path.exists(rec["agents"][0]["path"]))
        self.assertNotIn("c", self.m.kittymux_fanout.load(self.state))


def in_a_terminal(argv, env, *steps, limit=20):
    """(exit code, all it printed) of a program in a terminal of its own. `steps`: (the words to wait for, what is typed then). It never outlives this call,
    and one that waits for more fails the test after `limit` seconds."""
    import pty
    import select
    pid, fd = pty.fork()
    if pid == 0:
        os.execve(argv[0], argv, env)
    said, until, status = b"", time.monotonic() + limit, None
    try:
        for words, keys in (*steps, (None, b"")):
            while words is None or words not in said:
                if not select.select([fd], [], [], max(0, until - time.monotonic()))[0]:
                    raise AssertionError(f"still waiting after {limit} s: {said}")
                try:
                    new = os.read(fd, 4096)
                except OSError:                                                  # it closed the terminal
                    new = b""
                if not new:
                    break
                said += new
            os.write(fd, keys)
        while status is None and time.monotonic() < until:
            done, got = os.waitpid(pid, os.WNOHANG)
            status = got if done else time.sleep(0.01)
        return os.waitstatus_to_exitcode(status) if status is not None else None, said
    finally:
        os.close(fd)
        if status is None:
            os.kill(pid, 9)
            os.waitpid(pid, 0)


class AnswerOrderTests(unittest.TestCase):
    """A screen check can only navigate, even if a replacement takes over after the read."""
    SCREEN = " Bash command\n   rm -rf node_modules\n Do you want to proceed?\n ❯ 1. Yes\n   2. No\n"

    def setUp(self):
        self.K = answer
        import kittymux_agentsnap
        import kittymux_answer
        import kittymux_inbox
        import kittymux_state
        self.A = kittymux_answer
        self.state = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.state, True)
        env = mock.patch.dict(os.environ, {"KITTYMUX_STATE": self.state})
        env.start()
        self.addCleanup(env.stop)
        with open(kittymux_agentsnap.path_for(self.state), "w", encoding="utf-8") as f:
            json.dump({"agents": [{"key": "w4242.7", "agent": "claude", "state": "waiting", "window_id": 7}]}, f)
        ev = kittymux_inbox.make_event("permission", "claude", 7, "screen", 1000.0, pid=4242,
                                       prompt=kittymux_state.request_text(self.SCREEN), prompt_cols=80)
        self.pin = kittymux_answer.event_expect(ev)
        self.calls = []

    def test_a_prompt_on_screen_opens_its_pane_and_gets_no_keys(self):
        for action in (["allow"], ["deny"], ["text", "go", "on"]):
            calls = []
            with mock.patch.object(self.K, "_inbox_socket", return_value="unix:/nonexistent"), \
                 mock.patch.object(self.K, "_run", side_effect=lambda cmd, timeout=3.0: (calls.append(cmd), (1, ""))[1]), \
                 mock.patch.object(inbox, "inbox_jump", return_value=0) as jump, \
                 redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                rc = self.K.answer_cmd(["w4242.7", *action, "--prompt-id", self.pin])
            self.assertEqual((rc, calls), (3, []))
            jump.assert_called_once()

    def test_deny_without_a_hook_names_the_request_on_screen_and_sends_nothing_else(self):
        from pathlib import Path
        row = {"key": "w4242.7", "agent": "claude", "state": "waiting", "menu_id": "c" * 16, "menu_fp": "e" * 16, "question": "Do you want to proceed?", "published_at": time.time()}
        Path(self.state, "agents.json").write_text(json.dumps({"agents": [row]}))
        asked = []

        def kitten(cmd, timeout=3.0):
            asked.append(json.loads(Path(cmd[-1]).read_text()))
            return 0, json.dumps({"ok": True, "why": ""})
        for argv, rc, says in ((["deny"], 3, "--request-id " + "c" * 16 + ". Its pane is open."), (["deny", "--request-id", "d" * 16], 3, "Another request"), (["allow", "--request-id", "c" * 16], 3, "not sent"),
                               (["deny", "--request-id", "c" * 16, "--dry-run"], 0, "Nothing sent"), (["deny", "--request-id", "c" * 16], 0, "Cancelled with Escape")):
            said = io.StringIO()
            with mock.patch.object(self.K, "_inbox_socket", return_value="unix:/nonexistent"), mock.patch.object(self.K, "_run", side_effect=kitten), \
                 mock.patch.object(inbox, "inbox_jump", return_value=0), mock.patch.object(sys, "stdin", io.StringIO("")), redirect_stdout(said), redirect_stderr(said):
                self.assertEqual(self.K.answer_cmd(["w4242.7", *argv]), rc, argv)
            self.assertIn(says, said.getvalue())
        self.assertEqual(asked, [{"window": 7, "agent": "claude", "id": "c" * 16}])

    def test_words_travel_in_a_private_file_and_are_never_called_sent(self):
        from pathlib import Path
        said, seen = "keep going " + "x" * 5, {}
        row = {"key": "w4242.7", "agent": "claude", "state": "idle", "reply_id": "a" * 16, "published_at": time.time()}
        Path(self.state, "agents.json").write_text(json.dumps({"agents": [row]}))

        def kitten(cmd, timeout=3.0):
            seen["argv"], path = " ".join(cmd), Path(cmd[-1])
            seen["mode"], seen["ask"] = path.stat().st_mode & 0o777, json.loads(path.read_text())
            return 0, json.dumps({"ok": True, "why": ""})

        out = io.StringIO()
        with mock.patch.object(self.K, "_inbox_socket", return_value="unix:/nonexistent"), mock.patch.object(self.K, "_run", side_effect=kitten), \
             mock.patch.object(inbox, "inbox_jump", return_value=0), mock.patch.object(sys, "stdin", io.StringIO(said)), redirect_stdout(out):
            self.assertEqual(self.K.answer_cmd(["w4242.7", "text", "-", "--reply-id", "a" * 16]), 0)
            self.assertEqual(seen["ask"], {"window": 7, "agent": "claude", "id": "a" * 16, "text": said, "stay": False})
            self.assertNotIn(said, seen["argv"])
            self.assertEqual(seen["mode"], 0o600)
            self.assertEqual(out.getvalue(), "In Claude's prompt. Press Enter to send.\n")
            self.assertEqual([n for n in os.listdir(self.state) if n.startswith(".reply-")], [])
            seen.clear()
            with redirect_stderr(io.StringIO()) as err:                                    # the conversation you saw is not this one
                self.assertEqual(self.K.answer_cmd(["w4242.7", "text", "go", "on", "--reply-id", "b" * 16]), 3)
            self.assertEqual(seen, {})
            self.assertIn("moved on", err.getvalue())

    def test_a_binding_that_is_no_longer_checked_is_refused_not_dropped(self):
        from pathlib import Path
        row = {"key": "w4242.7", "agent": "claude", "state": "idle", "reply_id": "a" * 16, "published_at": time.time()}
        Path(self.state, "agents.json").write_text(json.dumps({"agents": [row]}))
        for flag in ("--expect", "--prompt-id"):
            with mock.patch.object(self.K, "put_in_prompt", side_effect=AssertionError(flag)), mock.patch.object(inbox, "inbox_jump", return_value=0), redirect_stderr(io.StringIO()) as err:
                self.assertEqual(self.K.answer_cmd(["w4242.7", "text", "yes please", flag, "old"]), 3)
            self.assertIn("--reply-id. Its pane is open.", err.getvalue())

    KEY = "w4242.7"

    def hold(self, rid, **more):
        import kittymux_requests as Q
        from pathlib import Path
        asks = Path(self.state, "asks")
        asks.mkdir(mode=0o700, exist_ok=True)
        req = dict(version=Q.VERSION, key=self.KEY, agent="codex", tool="Bash", what="Run: make", cwd="/work", secret="ab" * 32, at=time.time() - 1, until=time.time() + 30, id=rid,
                   hook_pid=os.getpid(), **more)
        (asks / (self.KEY + ".json")).write_text(json.dumps(req))
        return req, asks / (self.KEY + ".answer")

    def submit(self, how, *rid, why="", yes=True, piped=()):
        import kittymux_requests as Q
        said = io.StringIO()
        with mock.patch.object(Q, "nobody", return_value=why), mock.patch.object(self.K.os, "isatty", lambda fd: fd not in piped), mock.patch.object(self.K, "_confirm", return_value=yes) as asked, redirect_stdout(said), redirect_stderr(said):
            rc = self.K.answer_cmd([self.KEY, how, *(("--request-id", *rid) if rid else ())])
        return rc, said.getvalue(), asked.call_count

    def test_same_pane_reused_and_two_successive_requests(self):
        import kittymux_requests as Q
        first, second = "a" * 16, "b" * 16
        _, reply = self.hold(first)
        self.assertEqual(self.submit("allow", first)[0], 0)
        self.assertEqual(self.submit("allow", first)[0], 3)
        reply.unlink()
        now, _ = self.hold(second)
        self.assertEqual(self.submit("allow", first)[0], 3)
        self.assertFalse(reply.exists())
        self.assertEqual(self.submit("allow", second)[0], 0)
        self.assertEqual(reply.read_bytes(), Q.seal(now, "allow"))

    def test_allow_always_asks_a_person_and_deny_by_its_id_does_not(self):
        _, reply = self.hold("a" * 16)
        for why, yes, says, asked in (("an agent started this", True, "not sent: an agent started this.", 0), ("", False, "not sent.", 1)):
            rc, said, n = self.submit("allow", "a" * 16, why=why, yes=yes)
            self.assertEqual((rc, n, reply.exists()), (3, asked, False))
            self.assertIn(says, said)
        for fd in (0, 1):                                    # a tool of an agent nobody listed has that pane's terminal, and pipes
            self.assertEqual((self.submit("allow", "a" * 16, piped=(fd,))[::2], reply.exists()), ((3, 0), False))
        self.assertEqual(self.submit("deny", "a" * 16, why="an agent started this"), (0, "Sent to the permission hook.\n", 0))

    def test_no_single_command_allows_without_a_person(self):
        """The real program: with no terminal, in a session of its own, and in a terminal it was given together with a typed yes (`script` does that)."""
        _, reply = self.hold("a" * 16)
        cmd = [os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "kirx"), "answer", self.KEY, "allow", "--request-id", "a" * 16]
        env = {**os.environ, "KITTYMUX_SOCKET_DIRS": self.state}
        for own in (False, True):
            r = subprocess.run(cmd, input="y\n", env=env, capture_output=True, text=True, start_new_session=own, timeout=10)
            self.assertEqual((r.returncode, reply.exists()), (3, False), r)
            self.assertIn("not sent: ", r.stderr)
        code, said = in_a_terminal(cmd, env, (b"", b"y\n"))
        self.assertEqual((code, reply.exists()), (3, False), said)
        self.assertIn(b"not sent: ", said)

    def test_the_question_takes_only_what_is_typed_after_it(self):
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); from kirx_cli import answer; time.sleep(.3)\n"
                "print('yes' if answer._confirm('k', 'allow', 'i', {'agent': 'claude', 'what': 'Run: make'}) else 'no')")
        for late, says in ((b"y\n", b"yes"), (b"\n", b"no"), (b"\x04", b"no")):
            argv = [sys.executable, "-c", code, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python")]
            _, said = in_a_terminal(argv, dict(os.environ), (b"", b"y\n"), (b"[y/N] ", late))         # typed ahead: not an answer to a question nobody had read
            self.assertIn(says, said.rpartition(b"[y/N] ")[2])
            if late != b"y\n":
                self.assertNotIn(b"yes", said.rpartition(b"[y/N] ")[2])


class RestoreSpawnTests(unittest.TestCase):
    def test_a_missing_kitty_binary_is_exit_1_and_does_not_claim_success(self):
        m = sessions
        with tempfile.TemporaryDirectory() as d:
            session = os.path.join(d, "x.kitty-session")
            open(session, "w").close()
            with mock.patch.object(m, "_find_session", return_value=session), mock.patch.object(m, "_focused_socket", return_value=None), \
                 mock.patch.object(m.subprocess, "Popen", side_effect=FileNotFoundError("kitty")), \
                 mock.patch("sys.stdout") as out, mock.patch("sys.stderr"):
                code = m.sessions_restore([session])
        self.assertEqual(code, 1)
        self.assertNotIn("opening", "".join(c.args[0] for c in out.write.call_args_list))


class MuteCommandTests(unittest.TestCase):
    """`kittymux mute [TAB]` / `unmute`: the store is per kitty, the tab is resolved from `ls`, and nothing is touched without a kitty."""

    LS = [{"id": 1, "is_focused": True, "tabs": [
        {"id": 3, "title": "api", "windows": [{"id": 30, "foreground_processes": [{"cmdline": ["zsh"]}]}]},
        {"id": 4, "title": "pricing review", "windows": [{"id": 40, "foreground_processes": [{"cmdline": ["codex"]}]},
                                                         {"id": 41, "foreground_processes": [{"cmdline": ["zsh"]}]}]}]}]

    def setUp(self):
        self.m = notify
        self.dir = tempfile.mkdtemp()
        for p in (mock.patch.object(self.m, "_focused_socket", lambda: "unix:/tmp/mykitty-4321"),
                  mock.patch.object(self.m, "_own_kitty_socket", lambda: None),
                  mock.patch.object(self.m, "_ls", lambda sock, fresh=False: self.LS),
                  mock.patch.object(self.m.kittymux_layout, "state_dir", lambda: self.dir)):
            p.start()
            self.addCleanup(p.stop)

    def test_mute_a_tab_by_number_then_unmute_it_by_title(self):
        import io, contextlib
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(self.m.mute_cmd(["2"], True), 0)
        self.assertEqual(self.m.kittymux_quiet.load_mutes(self.dir, 4321), {"40"})       # the agent window, not the shell beside it
        self.assertIn("muted pricing review", out.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.m.mute_cmd(["pricing"], False), 0)
        self.assertEqual(self.m.kittymux_quiet.load_mutes(self.dir, 4321), set())

    def test_pid_and_window_mute_one_pane_of_a_named_kitty_without_a_socket(self):
        import builtins, io, contextlib
        real_open = builtins.open
        def fake_open(path, *a, **kw):                                  # /proc/<pid>/comm: 4321 is a kitty, 999 is not
            if path == "/proc/4321/comm":
                return io.StringIO("kitty\n")
            if path == "/proc/999/comm":
                return io.StringIO("bash\n")
            return real_open(path, *a, **kw)
        with mock.patch.object(self.m, "_focused_socket", side_effect=AssertionError("a named kitty needs no focus guess")), \
             mock.patch("builtins.open", fake_open), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.m.mute_cmd(["--pid", "4321", "--window", "41"], True), 0)
            self.assertEqual(self.m.kittymux_quiet.load_mutes(self.dir, 4321), {"41"})
            self.assertEqual(self.m.mute_cmd(["--pid", "4321", "--window", "41"], False), 0)
            self.assertEqual(self.m.kittymux_quiet.load_mutes(self.dir, 4321), set())
            self.assertEqual(self.m.mute_cmd(["--pid", "999", "--window", "41"], True), 1)        # not a kitty: nothing written
            self.assertEqual(self.m.mute_cmd(["--pid", "4321"], True), 2)                         # half the form
            self.assertEqual(self.m.mute_cmd(["--pid", "x", "--window", "41"], True), 2)
            self.assertEqual(self.m.mute_cmd(["--pid", "4321", "--window", "41", "--list"], True), 2)   # surplus: rejected, nothing muted
            self.assertEqual(self.m.mute_cmd(["--pid", "4321", "--window", "41", "--pid", "4321"], True), 2)
            self.assertEqual(self.m.kittymux_quiet.load_mutes(self.dir, 4321), set())
        self.assertEqual(self.m.kittymux_quiet.load_mutes(self.dir, 999), set())

    def test_an_unknown_tab_and_no_tab_outside_kitty_are_errors(self):
        import io, contextlib
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.m.mute_cmd(["nothing"], True), 1)
            self.assertEqual(self.m.mute_cmd([], True), 2)
        self.assertEqual(self.m.kittymux_quiet.load_mutes(self.dir, 4321), set())

    def test_list_names_the_muted_windows(self):
        import io, contextlib
        self.m.kittymux_quiet.set_muted(self.dir, 4321, 40, True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(self.m.mute_cmd(["--list"], True), 0)
        self.assertIn("pricing review", out.getvalue())
