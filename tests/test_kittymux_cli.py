import kmx_tmp  # noqa: F401  (temp dirs made here are removed at exit)
import io
import json
import shutil
import subprocess
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch
import importlib.machinery
import importlib.util
import os
import types
import re
import shlex
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(__file__), "..")


def load():
    path = os.path.join(ROOT, "bin", "kittymux")
    loader = importlib.machinery.SourceFileLoader("kittymux_cli", path)
    spec = importlib.util.spec_from_loader("kittymux_cli", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


TPL = """\
map ctrl+alt+u launch x
map ctrl+alt+shift+left move_tab_backward
map ctrl+alt+comma launch y
map ctrl+alt+n new_os_window
map shift+left launch z
"""


class ConflictTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def test_exact_chord_conflicts(self):
        binds = [{"modmask": 12, "key": "U"}]                       # ctrl+alt+u
        self.assertEqual(self.m.conflicts_from_binds(binds, TPL), ["ctrl+alt+u"])

    def test_super_chord_is_not_a_conflict(self):
        binds = [{"modmask": 76, "key": "U"}, {"modmask": 77, "key": "Left"}]   # super+ctrl+alt(+shift)
        self.assertEqual(self.m.conflicts_from_binds(binds, TPL), [])

    def test_numlock_bits_ignored(self):
        binds = [{"modmask": 12 | 16, "key": "n"}]
        self.assertEqual(self.m.conflicts_from_binds(binds, TPL), ["ctrl+alt+n"])

    def test_shift_distinguished(self):
        binds = [{"modmask": 12, "key": "Left"}]                     # ctrl+alt+left, not +shift
        self.assertEqual(self.m.conflicts_from_binds(binds, TPL), [])
        binds = [{"modmask": 13, "key": "Left"}]
        self.assertEqual(self.m.conflicts_from_binds(binds, TPL), ["ctrl+alt+shift+left"])

    def test_a_bind_inside_a_submap_is_not_a_conflict(self):
        # Hyprland's resize submap binds shift+left/right; they act only while that submap is entered, so they never take
        # kittymux's tab keys (doctor used to report them)
        binds = [{"modmask": 1, "key": "left", "submap": "resize"}, {"modmask": 12, "key": "e", "submap": ""}]
        self.assertEqual(self.m.conflicts_from_binds(binds, TPL + "\nmap shift+left x\nmap ctrl+alt+e y\n"), ["ctrl+alt+e"])

    def test_a_universal_bind_inside_a_submap_is_a_conflict(self):
        # a bind with the `u` flag acts in every submap; Hyprland reports the flag as the STRING "true"/"false"
        binds = [{"modmask": 1, "key": "left", "submap": "resize", "submap_universal": "true"},
                 {"modmask": 1, "key": "right", "submap": "resize", "submap_universal": "false"}]
        tpl = TPL + "\nmap shift+left x\nmap shift+right y\n"
        self.assertEqual(self.m.conflicts_from_binds(binds, tpl), ["shift+left"])
        binds[0]["submap_universal"] = True                   # a JSON boolean, should a later Hyprland send one
        self.assertEqual(self.m.conflicts_from_binds(binds, tpl), ["shift+left"])

    def test_a_taken_chord_names_the_twin_that_still_works(self):
        # the owner's Hyprland takes ctrl+alt+e and ctrl+alt+shift+w; both jobs have a chord that reaches kitty
        hints = self.m.twin_hints(["ctrl+alt+e", "ctrl+alt+shift+w", "ctrl+alt+z"])
        self.assertEqual(hints, ["ctrl+alt+e → ctrl+shift+f7 (kitty's own: number the panes)",
                                 "ctrl+alt+shift+w → ctrl+shift+q (close the tab)"])
        self.assertEqual(self.m.twin_hints([]), [])

    def test_named_keys(self):
        self.assertEqual(self.m.conflicts_from_binds([{"modmask": 12, "key": ","}], TPL), ["ctrl+alt+comma"])

    def test_template_avoids_the_keys_hyprland_takes_with_ctrl_alt(self):
        # What this user's Hyprland (HyDE, scrolling layout) binds on exactly ctrl+alt. The WM sees a global chord first, so a
        # kittymux map on one of these never fires (or fires twice). `kittymux doctor` checks the live binds; this pins the
        # template so a new key cannot be added on top of a known one (ctrl+alt+p once was: it is `layoutmsg promote`).
        reserved = "a s f c x p w m left right up down equal minus".split()
        tpl = open(os.path.join(ROOT, "kittymux-keys.conf.tpl"), encoding="utf-8").read()
        tpl = "\n".join(l for l in tpl.splitlines() if not l.startswith("map --when-focus-on"))   # tmux passthroughs
        binds = [{"modmask": 12, "key": k} for k in reserved]
        self.assertEqual(self.m.conflicts_from_binds(binds, tpl), [])

    def test_number_chords_are_panes_with_ctrl_alt_and_tabs_with_alt(self):
        """ctrl+alt+N focuses pane N (the digit ctrl+alt+e draws), alt+N jumps tabs; 0 is the LAST of each; no second chord for the same job."""
        tpl = open(os.path.join(ROOT, "kittymux-keys.conf.tpl"), encoding="utf-8").read()
        maps = {}
        for line in tpl.splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3 and parts[0] == "map" and not parts[1].startswith("-"):
                maps[parts[1]] = parts[2].strip()
        for n in range(1, 10):
            self.assertEqual(maps[f"ctrl+alt+{n}"], f"nth_window {n - 1}")
            self.assertTrue(maps[f"alt+{n}"].endswith(f"mux-nav.sh {n}"), maps[f"alt+{n}"])
            self.assertNotIn(f"ctrl+alt+shift+{n}", maps)                      # the old alias is gone
        self.assertTrue(maps["alt+0"].endswith("mux-nav.sh last"))
        self.assertTrue(maps["ctrl+alt+0"].endswith("workflow pane last"))
        self.assertEqual(maps["ctrl+alt+e"], "focus_visible_window")

    def test_equalize_lives_with_the_resize_keys_and_resize_moves_the_edge_by_more_than_a_cell(self):
        tpl = open(os.path.join(ROOT, "kittymux-keys.conf.tpl"), encoding="utf-8").read()
        maps = {}
        for line in tpl.splitlines():
            parts = line.split(None, 2)
            if len(parts) == 3 and parts[0] == "map" and not parts[1].startswith("-"):
                maps[parts[1]] = parts[2].strip()
        self.assertEqual(maps["alt+shift+equal"], "layout_action equalize")
        self.assertNotIn("layout_action equalize", maps["ctrl+alt+0"])
        for key, word in (("h", "narrower"), ("l", "wider"), ("j", "taller"), ("k", "shorter")):
            action, kind, step = maps[f"alt+shift+{key}"].split()
            self.assertEqual((action, kind), ("resize_window", word))
            self.assertGreaterEqual(int(step), 2)

    def test_real_template_parses(self):
        tpl = open(os.path.join(ROOT, "kittymux-keys.conf.tpl"), encoding="utf-8").read()
        self.assertEqual(self.m.conflicts_from_binds([], tpl), [])


class ExplainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"KITTYMUX_STATE": self.tmp.name})
        self.env.start()
        self.patches = [mock.patch.object(self.m, "_target_socket", lambda: "unix:/tmp/mykitty-4321"),
                        mock.patch.object(self.m, "_focused_socket", lambda: "unix:/tmp/mykitty-4321"),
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
        cls.m = load()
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

    def test_empty_inbox_says_so(self):
        self.assertIn("inbox is empty", self.out([])[1])

    def test_limit_line_shows_the_countdown_and_a_screen_only_finish_says_so(self):
        reset = self.now + 2 * 3600 + 30 * 60
        line = self.m.format_event(self.add("limit", reset_at=reset, body="usage limit reached"), self.now)
        self.assertIn("resets in 2h 30m", line)
        line = self.m.format_event(self.add("done", w=3, source="screen", confidence="low"), self.now)
        self.assertIn("judged from the screen", line)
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
                mock.patch.object(self.m, "_run", lambda cmd, t=3.0: (calls.append(cmd) or (0, ""))), mock.patch.object(self.m.shutil, "which", lambda n: None):
            self.assertEqual(self.m.inbox(["jump"]), 0)
        self.assertEqual(calls[0][-2:], ["--match", "id:1"])                  # window 1: the one that needs you
        self.assertEqual([e["status"] for e in self.I.load(self.tmp.name)], ["unread", "read"])

    def test_jump_fails_cleanly_when_the_kitty_or_window_is_gone(self):
        self.add("permission", w=1)
        with mock.patch("sys.stderr"), mock.patch.object(self.m, "_inbox_socket", lambda pid: None):
            self.assertEqual(self.m.inbox(["jump"]), 1)
        with mock.patch("sys.stderr"), mock.patch.object(self.m, "_inbox_socket", lambda pid: "unix:/x"), mock.patch.object(self.m, "_run", lambda *a, **k: (1, "")):
            self.assertEqual(self.m.inbox(["jump"]), 1)
        self.assertEqual(self.I.load(self.tmp.name)[0]["status"], "unread")   # a failed jump acknowledges nothing


class SessionsCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load()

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
        with mock.patch.object(self.m, "agent_enabled", lambda n, a, *k: True):
            rc, out, _ = self.run_cli(self.m.sessions_recover, ["--since", "1h"])
        self.assertEqual(rc, 0)
        text = open(os.path.join(self.sdir, "recovered.kitty-session")).read()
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
        cls.m = load()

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
                self.assertEqual(self.m._settle_after(), self.J.SETTLE_AFTER_S, bad)

    def test_unknown_options_ambiguity_and_missing_records_are_refused_and_change_nothing(self):
        before = self.J.load(self.tmp.name)
        for args in (["--bogus"], ["nosuchkey"], ["claude:"], []):                                          # "claude:" matches both; [] has no window to mean
            rc, _out, err = self.run_cli(self.m.lifecycle_verb, "pin", args)
            self.assertEqual(rc, 1, args)
            self.assertTrue(err, args)
        self.assertEqual(self.J.load(self.tmp.name), before)


class FanoutCliTests(unittest.TestCase):
    """`kittymux fanout` against a real repository, fake agents on PATH, and kitty's launch replaced by a recorder."""

    @classmethod
    def setUpClass(cls):
        cls.m = load()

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
        for a in ("claude", "codex", "devin", "opencode"):
            with open(os.path.join(self.bin, a), "w") as f:
                f.write("#!/bin/sh\n")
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

    def run_cli(self, *argv):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = self.m.fanout(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_one_tab_per_agent_in_its_own_worktree_with_the_prompt_in_each_clis_own_form(self):
        rc, out, err = self.run_cli("fix the login bug", "claude,devin,opencode", "--name", "fix", "--cwd", self.repo)
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.launched), 3)
        by_title = {a[a.index("--tab-title") + 1]: a for a in self.launched}
        self.assertEqual(sorted(by_title), ["claude · fix", "devin · fix", "opencode · fix"])
        tail = lambda a: a[a.index("--") + 1:]                                  # noqa: E731
        self.assertEqual(tail(by_title["claude · fix"])[1:], ["fix the login bug"])
        self.assertEqual(tail(by_title["devin · fix"])[1:], ["--", "fix the login bug"])
        self.assertEqual(tail(by_title["opencode · fix"])[1:], ["--prompt", "fix the login bug"])
        for title, a in by_title.items():
            path = next(x[len("--cwd="):] for x in a if x.startswith("--cwd="))
            self.assertTrue(os.path.isdir(path) and path.endswith(f".worktrees/fix-{title.split(' ')[0]}"), path)
        self.assertEqual(sorted(self.m.kittymux_fanout.load(self.state)["fix"]["agents"][i]["agent"] for i in range(3)), ["claude", "devin", "opencode"])
        self.assertIn("fanout compare fix", out)
        for a in self.launched:
            self.assertNotIn("mux-pty", " ".join(a))                       # the relay stays off until its switch is on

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

    def test_a_hostile_prompt_reaches_the_agent_as_one_argument(self):
        evil = 'x"; touch /tmp/pwned; `id` $(id)'
        self.assertEqual(self.run_cli(evil, "claude", "--name", "h", "--cwd", self.repo)[0], 0)
        a = self.launched[0]
        self.assertEqual(a[a.index("--") + 2:], [evil])
        self.assertFalse(os.path.exists("/tmp/pwned"))

    def test_refusals_change_nothing(self):
        cases = [(("p", "nosuch"), 2), (("p", "claude,agy"), 1), (("-x", "claude"), 2), (("", "claude"), 2), (("p",), 2),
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


class LauncherTargetTests(unittest.TestCase):
    """A key inside a kitty acts on THAT kitty. (Once a test rig's key-launched spawn followed 'the focused kitty' into the author's real one.)"""

    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        for k in ("KITTYMUX_TARGET", "KITTY_LISTEN_ON", "KITTY_PID"):
            os.environ.pop(k, None)
        parent = mock.patch.object(os, "getppid", return_value=42)
        parent.start()
        self.addCleanup(parent.stop)
        self.owned = mock.patch.object(self.m, "_owned_socket", lambda p: p in ("/run/u/mykitty-1", "/run/u/mykitty-2"))        # exactly these two exist
        self.owned.start()
        self.dirs = mock.patch.object(self.m, "_socket_dirs", lambda: ["/run/u"])
        self.dirs.start()
        self.socks = mock.patch.object(self.m, "_sockets", lambda: ["unix:/run/u/mykitty-1", "unix:/run/u/mykitty-2"])
        self.socks.start()
        self.ls = mock.patch.object(self.m, "_ls", lambda s: [{"is_focused": s.endswith("-2")}])        # kitty 2 is the focused one
        self.ls.start()

    def tearDown(self):
        for p in (self.ls, self.socks, self.dirs, self.owned, self.env):
            p.stop()

    def test_started_inside_a_kitty_it_acts_on_that_kitty_even_when_another_has_focus(self):
        os.environ["KITTY_LISTEN_ON"] = "unix:/run/u/mykitty-1"
        self.assertEqual(self.m._focused_socket(), "unix:/run/u/mykitty-1")

    def test_started_from_outside_every_kitty_it_follows_the_focus(self):
        self.assertEqual(self.m._focused_socket(), "unix:/run/u/mykitty-2")

    def test_an_explicit_target_always_wins(self):
        os.environ["KITTYMUX_TARGET"] = "unix:/run/u/mykitty-1"
        os.environ["KITTY_LISTEN_ON"] = "unix:/run/u/mykitty-2"
        self.assertEqual(self.m._focused_socket(), "unix:/run/u/mykitty-1")

    def test_a_foreign_socket_in_the_environment_is_not_trusted(self):
        os.environ["KITTY_LISTEN_ON"] = "unix:/tmp/someone-elses"
        self.assertEqual(self.m._focused_socket(), "unix:/run/u/mykitty-2")


class PurgeGuardTests(unittest.TestCase):
    """`uninstall --purge` deletes $KITTYMUX_STATE: a mistyped value must never take your home directory with it."""

    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "home")
        os.makedirs(os.path.join(self.home, ".local", "state"))

    def tearDown(self):
        self.tmp.cleanup()

    def reason(self, path):
        return self.m.unsafe_purge_reason(path, self.home)

    def test_the_root_the_home_and_anything_above_it_are_refused(self):
        self.assertIn("home directory", self.reason("/"))
        self.assertIn("home directory", self.reason(self.home))
        self.assertIn("home directory", self.reason(os.path.dirname(self.home)))
        self.assertIn("home directory", self.reason(self.tmp.name))

    def test_a_directory_that_is_not_ours_is_refused_and_ours_is_allowed(self):
        other = os.path.join(self.home, "Documents")
        os.makedirs(other)
        open(os.path.join(other, "thesis.tex"), "w").close()
        self.assertIn("does not look like a kittymux state directory", self.reason(other))
        named = os.path.join(self.home, ".local", "state", "kittymux")
        os.makedirs(named)
        self.assertIsNone(self.reason(named))                                           # the default location
        custom = os.path.join(self.home, "my-state")
        os.makedirs(custom)
        open(os.path.join(custom, "inbox.jsonl"), "w").close()
        self.assertIsNone(self.reason(custom))                                          # a custom location that holds our files
        self.assertIsNone(self.reason(os.path.join(self.home, "gone")))                 # nothing there

    def test_a_symlink_is_never_followed_into_a_delete(self):
        real = os.path.join(self.home, ".local", "state", "kittymux")
        os.makedirs(real)
        link = os.path.join(self.home, "state-link")
        os.symlink(real, link)
        self.assertIn("symlink", self.reason(link))


class DimAndScreenshotTests(unittest.TestCase):
    """Never touch a real kitty from tests: no socket, no kitty subprocess."""

    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"KITTYMUX_STATE": self.tmp.name})
        self.env.start()
        self.patches = [mock.patch.object(self.m, "_target_socket", lambda: None),
                        mock.patch.object(self.m, "_kitty_version", lambda: (0, 49, 2)),
                        mock.patch.object(self.m, "_run", lambda *a, **k: (1, ""))]
        for p in self.patches:
            p.start()
        self.flag = os.path.join(self.tmp.name, "dim-inactive")

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.env.stop()
        self.tmp.cleanup()

    def test_dim_toggles_a_flag_file(self):
        with mock.patch("sys.stdout"), mock.patch.object(self.m.kittymux_layout, "have_slangc", lambda: True):
            self.assertEqual(self.m.dim(["show"]), 0)
            self.assertFalse(os.path.exists(self.flag))
            self.m.dim(["on"])
            self.assertTrue(os.path.exists(self.flag))
            self.m.dim(["toggle"])
            self.assertFalse(os.path.exists(self.flag))
            self.m.dim(["toggle"])
            self.assertTrue(os.path.exists(self.flag))
            self.m.dim(["off"])
            self.assertFalse(os.path.exists(self.flag))
            self.m.dim(["off"])                                       # idempotent

    def test_dim_refuses_without_the_shader_compiler(self):
        with mock.patch("sys.stderr"), mock.patch.object(self.m.kittymux_layout, "have_slangc", lambda: False):
            self.assertEqual(self.m.dim(["on"]), 1)
        self.assertFalse(os.path.exists(self.flag))                  # no flag, so no failing shader on every reload

    def test_uninstall_plan_removes_only_our_path_link(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            home, cfg, fonts, binp = (os.path.join(d, n) for n in ("home", "cfg", "fonts", "bin"))
            os.makedirs(os.path.join(home, "bin")), os.makedirs(cfg), os.makedirs(fonts), os.makedirs(binp)
            open(os.path.join(home, "bin", "kittymux"), "w").close()
            os.symlink(os.path.join(home, "bin", "kittymux"), os.path.join(binp, "kittymux"))
            self.assertIn(os.path.join(binp, "kittymux"), self.m.plan_uninstall(cfg, home, fonts, binp)["links"])
            os.unlink(os.path.join(binp, "kittymux"))
            open(os.path.join(binp, "kittymux"), "w").close()               # a file of the user's with that name
            self.assertNotIn(os.path.join(binp, "kittymux"), self.m.plan_uninstall(cfg, home, fonts, binp)["links"])
            os.unlink(os.path.join(binp, "kittymux"))
            os.symlink("/usr/bin/true", os.path.join(binp, "kittymux"))     # a link to something else
            self.assertNotIn(os.path.join(binp, "kittymux"), self.m.plan_uninstall(cfg, home, fonts, binp)["links"])

    def test_dim_rejects_nonsense(self):
        with mock.patch("sys.stderr"):
            self.assertEqual(self.m.dim(["sideways"]), 2)

    def test_screenshot_needs_a_kitty_and_valid_options(self):
        with mock.patch("sys.stderr"):
            self.assertEqual(self.m.screenshot(["--bogus"]), 2)
            self.assertEqual(self.m.screenshot([]), 1)               # no socket


class DemoSessionTests(unittest.TestCase):
    """`kittymux demo`'s panes, as a recording sees them."""
    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def test_demo_panes_hand_back_to_your_shell_not_a_bare_bash(self):
        # a bare `exec bash` loads the system profile: a recording showed "[user@host ~]$" (the machine's user and host). $SHELL is
        # your own shell for a real user and the recorder's neutral one in tools/record-demo.sh.
        text = self.m.DEMO_SESSION.format(home="/home/demo", project="/home/demo/project", twins="")
        self.assertNotIn("exec bash'", text)
        self.assertIn('exec "${SHELL:-bash}"', text)
        self.assertIn("9;4;1;64", text)
        self.assertIn("background #f5f7fb", self.m.DEMO_THEME_LIGHT)


class OpenCodePluginTests(unittest.TestCase):
    """OpenCode reports its own state (its events, not its screen): `kittymux hooks --opencode --install|--remove`."""
    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def setUp(self):
        self.cfg = tempfile.mkdtemp()
        p = patch.dict(os.environ, {"XDG_CONFIG_HOME": self.cfg})
        p.start()
        self.addCleanup(p.stop)
        self.path = os.path.join(self.cfg, "opencode", "plugins", "kittymux-agent-state.js")

    def test_install_renders_the_plugin_and_remove_takes_only_ours(self):
        for major, events in ((2, ("permission.asked", "form.created", "session.execution.succeeded")),
                              (1, ("permission.asked", "question.asked", "session.idle"))):
            with patch.object(self.m, "_opencode_major", return_value=major), redirect_stdout(io.StringIO()):
                self.assertEqual(self.m.hooks(["--opencode", "--install"]), 0)
                text = open(self.path, encoding="utf-8").read()
                self.assertNotIn("@KITTYMUX_HOME@", text)
                self.assertIn(os.path.join(self.m.HOME_DIR, "bin", "mux-status"), text)
                for event in events:
                    self.assertIn(event, text)
                self.assertEqual(self.m.hooks(["--opencode", "--install"]), 0)          # idempotent, and ours: replaced in place
                self.assertEqual(self.m.hooks(["--opencode", "--remove"]), 0)
            self.assertFalse(os.path.exists(self.path))

    def test_someone_elses_plugin_of_that_name_is_never_touched(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "w") as f:
            f.write("// my own plugin\n")
        with redirect_stderr(io.StringIO()):
            self.assertEqual(self.m.hooks(["--opencode", "--install"]), 1)
            self.assertEqual(self.m.hooks(["--opencode", "--remove"]), 1)
        self.assertEqual(open(self.path).read(), "// my own plugin\n")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_plugin_is_valid_javascript(self):
        for name in ("kittymux-agent-state.js", "kittymux-agent-state.v1.js"):
            src = os.path.join(self.m.HOME_DIR, "integrations", "opencode", name)
            r = subprocess.run(["node", "--check", src], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, name + ": " + r.stderr)

    def _install_for(self, version_output):
        with patch.object(self.m, "_opencode_major", return_value=self.m._opencode_major_from(version_output)), redirect_stdout(io.StringIO()):
            self.assertEqual(self.m.hooks(["--opencode", "--install"]), 0)
        return open(self.path, encoding="utf-8").read()

    def test_install_picks_the_plugin_for_the_installed_opencode(self):
        # OpenCode 2 only loads `export default { id, setup }`; OpenCode 1 calls every named export. 2.3.0 rejected the 1.x file
        # ("Plugin must export a default definition with an id and an effect or setup function"), so it reported nothing.
        self.assertIn("export default", self._install_for("2.3.0\n"))
        self.assertIn("session.execution.succeeded", self._install_for("opencode v2.3.0"))
        v1 = self._install_for("1.4.7")
        self.assertNotIn("export default", v1)
        self.assertIn("session.idle", v1)
        self.assertIn("export default", self._install_for(None))       # not installed or unreadable: the current API
        self.assertEqual(self.m._opencode_major_from("opencode v2.3.0"), 2)
        self.assertEqual(self.m._opencode_major_from("garbage"), None)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_v2_plugin_reports_what_opencode_2_does(self):
        """Replays the event sequence a live OpenCode 2.3.0 sent (captured 2026-11-13; ids are synthetic) through the rendered
        plugin with a stub mux-status, and checks what the pane is told."""
        d = tempfile.mkdtemp()
        log, stub = os.path.join(d, "calls.log"), os.path.join(d, "mux-status")
        with open(stub, "w") as f:
            f.write(f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> {log}\n")
        os.chmod(stub, 0o755)
        src = os.path.join(self.m.HOME_DIR, "integrations", "opencode", "kittymux-agent-state.js")
        with open(src, encoding="utf-8") as f:
            plugin = f.read().replace("@KITTYMUX_HOME@/bin/mux-status", stub)
        with open(os.path.join(d, "plugin.mjs"), "w", encoding="utf-8") as f:
            f.write(plugin)
        s, child = "ses_0a1b2c3d0000calmotter0001", "ses_0a1b2c3d0000calmotter0002"
        events = [
            {"type": "session.created", "properties": {"sessionID": s, "agent": "build"}},
            {"type": "session.execution.started", "properties": {"sessionID": s}},
            {"type": "permission.asked", "properties": {"id": "per_1", "sessionID": s, "action": "shell", "resources": ["touch probe.txt"]}},
            {"type": "permission.replied", "properties": {"sessionID": s, "requestID": "per_1", "reply": "once"}},
            {"type": "session.created", "properties": {"sessionID": child, "parentID": s}},
            {"type": "session.execution.succeeded", "properties": {"sessionID": child}},          # a subagent finishing is not the turn
            {"type": "session.execution.succeeded", "properties": {"sessionID": s}},
            {"type": "session.execution.started", "properties": {"sessionID": s}},
            {"type": "form.created", "properties": {"form": {"id": "frm_1", "sessionID": s, "title": "Questions", "metadata": {"kind": "question"},
                "fields": [{"key": "q0", "title": "File name", "description": "What should the new file be called?", "options": [{"value": "a"}]}]}}},
            {"type": "form.cancelled", "properties": {"id": "frm_1", "sessionID": s}},
            {"type": "session.execution.interrupted", "properties": {"sessionID": s, "reason": "user"}},
            {"type": "session.execution.started", "properties": {"sessionID": s}},
            {"type": "session.execution.failed", "properties": {"sessionID": s}},
        ]
        harness = os.path.join(d, "run.mjs")
        with open(harness, "w", encoding="utf-8") as f:
            f.write(
                "import plugin from './plugin.mjs';\n"
                f"const events = {json.dumps(events)};\n"
                "const sleep = (ms) => new Promise((r) => setTimeout(r, ms));\n"
                "if (!plugin || typeof plugin.id !== 'string' || typeof plugin.setup !== 'function') { console.error('no v2 definition'); process.exit(3); }\n"
                "const ctx = { event: { subscribe: ({ signal } = {}) => (async function* () { for (const e of events) { if (signal?.aborted) return; yield e; await sleep(120); } })() } };\n"
                "const stop = await plugin.setup(ctx);\n"
                "await sleep(events.length * 120 + 600);\n"
                "if (typeof stop === 'function') stop();\n")
        r = subprocess.run(["node", harness], capture_output=True, text=True, timeout=30, env={**os.environ, "KITTY_WINDOW_ID": "7"})
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = open(log).read().splitlines() if os.path.exists(log) else []
        self.assertEqual(calls, [
            "working",
            "--msg Allow shell: touch probe.txt? waiting",
            "working",
            "done",
            "working",
            "--msg What should the new file be called? waiting",
            "working",
            "idle",                    # an interrupted turn is never "finished"
            "working",
            "idle",                    # nor is a failed one
        ])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_outside_kitty_the_v2_plugin_reports_nothing(self):
        d = tempfile.mkdtemp()
        src = os.path.join(self.m.HOME_DIR, "integrations", "opencode", "kittymux-agent-state.js")
        with open(src, encoding="utf-8") as f:
            plugin = f.read().replace("@KITTYMUX_HOME@/bin/mux-status", os.path.join(d, "never"))
        with open(os.path.join(d, "plugin.mjs"), "w", encoding="utf-8") as f:
            f.write(plugin)
        with open(os.path.join(d, "run.mjs"), "w", encoding="utf-8") as f:
            f.write("import plugin from './plugin.mjs';\nlet subscribed = false;\n"
                    "await plugin.setup({ event: { subscribe: () => { subscribed = true; return (async function* () {})(); } } });\n"
                    "if (subscribed) process.exit(4);\n")
        env = {k: v for k, v in os.environ.items() if k != "KITTY_WINDOW_ID"}
        r = subprocess.run(["node", os.path.join(d, "run.mjs")], capture_output=True, text=True, timeout=30, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)


class HooksTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def test_adds_every_event_to_empty(self):
        merged, added = self.m.merge_hooks({})
        self.assertEqual(sorted(added), ["Notification", "PostToolUse", "SessionEnd", "Stop", "UserPromptSubmit"])
        self.assertNotIn("PermissionRequest", merged["hooks"])     # opt-in: the agent waits for it before its own prompt
        merged, added = self.m.merge_hooks({}, ask=True)
        self.assertIn("PermissionRequest", added)
        ask = merged["hooks"]["PermissionRequest"][0]["hooks"][0]
        self.assertTrue(ask["command"].endswith("bin/mux-ask claude"))
        self.assertGreater(ask["timeout"], 45)        # longer than mux-ask's own wait
        self.assertTrue(merged["hooks"]["PostToolUse"][0]["hooks"][0]["command"].endswith("bin/mux-status working"))
        self.assertTrue(merged["hooks"]["SessionEnd"][0]["hooks"][0]["command"].endswith("bin/mux-status idle"))
        cmd = merged["hooks"]["Notification"][0]["hooks"][0]["command"]
        self.assertTrue(cmd.endswith("bin/mux-status waiting"))

    def test_idempotent(self):
        once, _ = self.m.merge_hooks({})
        twice, added = self.m.merge_hooks(once)
        self.assertEqual(added, [])
        self.assertEqual(once, twice)

    def test_preserves_existing_settings_and_hooks(self):
        cur = {"model": "opus", "permissions": {"allow": ["Bash(ls)"]},
               "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}],
                         "PreToolUse": [{"matcher": "Bash", "hooks": []}]}}
        merged, added = self.m.merge_hooks(cur)
        self.assertEqual(merged["model"], "opus")
        self.assertEqual(merged["permissions"], cur["permissions"])
        self.assertEqual(merged["hooks"]["PreToolUse"], cur["hooks"]["PreToolUse"])
        self.assertEqual(merged["hooks"]["Stop"][0]["hooks"][0]["command"], "echo mine")
        self.assertEqual(len(merged["hooks"]["Stop"]), 2)
        self.assertEqual(cur["hooks"]["Stop"], [{"hooks": [{"type": "command", "command": "echo mine"}]}])  # input untouched

    def test_install_writes_backup_and_valid_json(self):
        import json, tempfile
        d = tempfile.mkdtemp()
        path = os.path.join(d, "settings.json")
        open(path, "w").write(json.dumps({"theme": "dark"}))
        self.assertEqual(self.m.hooks(["--install", "--settings", path]), 0)
        data = json.load(open(path))
        self.assertEqual(data["theme"], "dark")
        self.assertIn("Stop", data["hooks"])
        self.assertTrue([f for f in os.listdir(d) if ".bak-kittymux-" in f])
        self.assertEqual(self.m.hooks(["--install", "--settings", path]), 0)      # second run: no-op
        self.assertEqual(len([f for f in os.listdir(d) if ".bak-kittymux-" in f]), 1)

    def test_install_preserves_restrictive_permissions(self):
        import stat, tempfile
        d = tempfile.mkdtemp()
        path = os.path.join(d, "settings.json")
        open(path, "w").write("{}")
        os.chmod(path, 0o600)
        self.assertEqual(self.m.hooks(["--install", "--settings", path]), 0)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        backup = [f for f in os.listdir(d) if ".bak-kittymux-" in f][0]
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(d, backup)).st_mode), 0o600)

    def test_invalid_json_untouched(self):
        import tempfile
        d = tempfile.mkdtemp()
        path = os.path.join(d, "settings.json")
        open(path, "w").write("{not json")
        self.assertEqual(self.m.hooks(["--install", "--settings", path]), 1)
        self.assertEqual(open(path).read(), "{not json")

    def test_remove_roundtrip_restores_original(self):
        cur = {"model": "opus", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}]}}
        merged, _ = self.m.merge_hooks(cur, ask=True)
        pruned, gone = self.m.remove_hooks(merged)
        self.assertEqual(sorted(gone), ["Notification", "PermissionRequest", "PostToolUse", "SessionEnd", "Stop", "UserPromptSubmit"])
        self.assertEqual(pruned, cur)

    def test_remove_takes_our_scripts_by_name_only(self):
        mine = {"hooks": {"PermissionRequest": [{"hooks": [{"command": "/usr/local/bin/tmux-ask claude"}]}],
                          "Stop": [{"hooks": [{"command": "~/bin/my-mux-status-logger"}]}]}}
        self.assertEqual(self.m.remove_hooks(mine), (mine, []))

    def test_codex_remove_takes_only_the_ask_hook(self):
        cur = {"hooks": {"Stop": [{"hooks": [{"command": "/opt/kittymux/bin/mux-status done"}]}]}}      # added by hand
        merged, _ = self.m.merge_hooks(cur, "codex", status=False, ask=True)
        pruned, gone = self.m.remove_hooks(merged, ("mux-ask",))
        self.assertEqual((pruned, gone), (cur, ["PermissionRequest"]))

    def test_the_codex_snippet_is_the_codex_hook(self):
        rc, out, _ = self.run_cli(self.m.hooks, ["--codex"]) if hasattr(self, "run_cli") else (None, None, None)
        if rc is None:
            import io
            from contextlib import redirect_stdout
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = self.m.hooks(["--codex"])
            out = buf.getvalue()
        self.assertEqual(rc, 0)
        self.assertIn("mux-ask codex", out)
        self.assertNotIn("mux-status", out)
        self.assertNotIn("mux-ask claude", out)

    def test_codex_gets_only_the_ask_hook(self):
        merged, added = self.m.merge_hooks({"hooks": {"SessionStart": [{"hooks": [{"command": "x"}]}]}}, "codex", status=False, ask=True)
        self.assertEqual(added, ["PermissionRequest"])
        self.assertTrue(merged["hooks"]["PermissionRequest"][0]["hooks"][0]["command"].endswith("bin/mux-ask codex"))
        self.assertEqual(merged["hooks"]["SessionStart"], [{"hooks": [{"command": "x"}]}])
        again, added2 = self.m.merge_hooks(merged, "codex", status=False, ask=True)
        self.assertEqual((again, added2), (merged, []))

    def test_remove_from_empty_or_foreign_is_noop(self):
        for cur in ({}, {"hooks": {}}, {"hooks": {"Stop": [{"hooks": [{"command": "echo x"}]}]}}, {"hooks": "junk"}):
            pruned, gone = self.m.remove_hooks(cur)
            self.assertEqual(gone, [])
            self.assertEqual(pruned, cur)

    def test_remove_keeps_a_group_that_mixes_ours_and_theirs(self):
        cur = {"hooks": {"Stop": [{"matcher": "x", "hooks": [{"command": "/a/bin/mux-status done"},
                                                              {"command": "echo mine"}]}]}}
        pruned, gone = self.m.remove_hooks(cur)
        self.assertEqual(gone, ["Stop"])
        self.assertEqual(pruned["hooks"]["Stop"], [{"matcher": "x", "hooks": [{"command": "echo mine"}]}])

    def test_remove_command_backs_up_and_is_idempotent(self):
        import json, tempfile
        d = tempfile.mkdtemp()
        path = os.path.join(d, "settings.json")
        open(path, "w").write(json.dumps({"theme": "dark"}))
        self.m.hooks(["--install", "--settings", path])
        self.assertEqual(self.m.hooks(["--remove", "--settings", path]), 0)
        self.assertEqual(json.load(open(path)), {"theme": "dark"})
        self.assertEqual(len([f for f in os.listdir(d) if ".bak-kittymux-" in f]), 2)   # install + remove
        self.assertEqual(self.m.hooks(["--remove", "--settings", path]), 0)             # nothing left: no new backup
        self.assertEqual(len([f for f in os.listdir(d) if ".bak-kittymux-" in f]), 2)

    def test_remove_missing_file_creates_nothing(self):
        import tempfile
        d = tempfile.mkdtemp()
        path = os.path.join(d, "settings.json")
        self.assertEqual(self.m.hooks(["--remove", "--settings", path]), 0)
        self.assertFalse(os.path.exists(path))


class SocketListTests(unittest.TestCase):
    def test_a_dead_kittys_left_over_socket_is_not_a_kitty(self):
        # doctor warned "agent scanner is not running in kitty <pid>" and upgrade tried to reload a kitty that had exited
        import socket, tempfile
        m = load()
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        live, dead = os.path.join(d, f"mykitty-{os.getpid()}"), os.path.join(d, f"mykitty-{2 ** 22 + 777}")
        servers = []
        for path in (live, dead):
            srv = socket.socket(socket.AF_UNIX)
            srv.bind(path)
            servers.append(srv)
        self.addCleanup(lambda: [s.close() for s in servers])
        with mock.patch.object(m, "_socket_dirs", return_value=[d]), mock.patch.dict(os.environ, {"KITTY_LISTEN_ON": ""}):
            self.assertEqual(m._sockets(), ["unix:" + live])

    def test_a_socket_name_without_a_pid_is_no_claim(self):
        # `kitty --listen-on unix:…/mykitty-work` keeps the name as given: no pid to check, so the kitty is not dropped
        import kittymux_sockets as KS
        for name in ("mykitty-work", "mykitty-main-kitty", "mykitty"):
            self.assertTrue(KS.pid_alive(name), name)
        self.assertFalse(KS.pid_alive(f"mykitty-{2 ** 22 + 777}"))

    def test_no_claim_when_proc_cannot_see_this_process(self):
        import kittymux_sockets as KS
        real = os.path.exists
        with mock.patch.object(KS.os.path, "exists", side_effect=lambda p: False if str(p).startswith("/proc/") else real(p)):
            self.assertTrue(KS.pid_alive(f"mykitty-{2 ** 22 + 777}"))      # macOS, a container: every kitty would look dead

    def test_a_socket_named_by_env_and_found_by_glob_is_listed_once(self):
        import socket, tempfile
        m = load()
        d = tempfile.mkdtemp(dir="/tmp")
        path = os.path.join(d, "mykitty-777")
        srv = socket.socket(socket.AF_UNIX)
        srv.bind(path)
        old = (m._socket_dirs, os.environ.get("KITTY_LISTEN_ON"))
        try:
            m._socket_dirs = lambda: [d]
            os.environ["KITTY_LISTEN_ON"] = "unix:" + path
            self.assertEqual(m._sockets(), ["unix:" + path])
        finally:
            m._socket_dirs = old[0]
            if old[1] is None:
                os.environ.pop("KITTY_LISTEN_ON", None)
            else:
                os.environ["KITTY_LISTEN_ON"] = old[1]
            srv.close()
            os.unlink(path)
            os.rmdir(d)


class BinaryReplacedTests(unittest.TestCase):
    def test_a_replaced_binary_is_detected_and_a_normal_one_is_not(self):
        m = load()
        with mock.patch.object(m.os, "readlink", return_value="/usr/bin/kitty (deleted)"):
            self.assertTrue(m.binary_replaced(123))
        with mock.patch.object(m.os, "readlink", return_value="/usr/bin/kitty"):
            self.assertFalse(m.binary_replaced(123))
        with mock.patch.object(m.os, "readlink", side_effect=OSError):
            self.assertFalse(m.binary_replaced(123))                  # gone or not ours: no claim


class ScannerAgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def test_missing_file_means_not_running(self):
        import tempfile
        self.assertIsNone(self.m.scanner_age(tempfile.mkdtemp(), 4242))

    def test_age_is_seconds_since_last_write(self):
        import tempfile, time
        d = tempfile.mkdtemp()
        path = os.path.join(d, "scan-4242.json")
        open(path, "w").write("{}")
        mtime = os.stat(path).st_mtime
        self.assertAlmostEqual(self.m.scanner_age(d, 4242, now=mtime + 7.5), 7.5, places=3)
        self.assertEqual(self.m.scanner_age(d, 4242, now=mtime - 100), 0.0)          # never negative


class TargetSocketTests(unittest.TestCase):
    """The layout command must act on the kitty that launched it — never a stale env hint."""

    def setUp(self):
        self.m = load()
        self.saved = (self.m._owned_socket, os.getppid, dict(os.environ))
        os.environ.pop("KITTYMUX_SOCKET_DIRS", None)
        self.m._socket_dirs = lambda: ["/tmp"]  # synthetic paths checked by the stub below
        for k in ("KITTYMUX_TARGET", "KITTY_LISTEN_ON", "KITTY_PID"):
            os.environ.pop(k, None)

    def tearDown(self):
        self.m._owned_socket, os.getppid = self.saved[0], self.saved[1]
        os.environ.clear(); os.environ.update(self.saved[2])

    def owned(self, *paths):
        self.m._owned_socket = lambda p: p in paths

    def test_parent_kitty_beats_stale_env(self):
        os.getppid = lambda: 111
        os.environ["KITTY_PID"] = "999"                       # stale (inherited from another kitty)
        os.environ["KITTY_LISTEN_ON"] = "unix:/tmp/mykitty-999"
        self.owned("/tmp/mykitty-111", "/tmp/mykitty-999")
        self.assertEqual(self.m._target_socket(), "unix:/tmp/mykitty-111")

    def test_explicit_target_wins(self):
        os.getppid = lambda: 111
        os.environ["KITTYMUX_TARGET"] = "unix:/tmp/mykitty-555"
        self.owned("/tmp/mykitty-111", "/tmp/mykitty-555")
        self.assertEqual(self.m._target_socket(), "unix:/tmp/mykitty-555")

    def test_env_used_when_parent_is_not_kitty(self):
        os.getppid = lambda: 42                               # e.g. launched from a shell
        os.environ["KITTY_PID"] = "999"
        self.owned("/tmp/mykitty-999")
        self.assertEqual(self.m._target_socket(), "unix:/tmp/mykitty-999")

    def test_unowned_sockets_are_never_trusted(self):
        os.getppid = lambda: 111
        os.environ["KITTY_LISTEN_ON"] = "unix:/tmp/mykitty-111"
        self.owned()                                          # someone else planted them
        self.m._owned_socket = lambda p: False
        import glob
        real_glob = glob.glob
        glob.glob = lambda pattern: ["/tmp/mykitty-666"]
        try:
            self.assertIsNone(self.m._target_socket())
        finally:
            glob.glob = real_glob

    def test_socket_pid_parse(self):
        self.assertEqual(self.m._socket_pid("unix:/tmp/mykitty-2165171"), 2165171)
        self.assertIsNone(self.m._socket_pid("unix:/tmp/kitty-abc"))


class UninstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def fresh(self):
        import tempfile
        t = tempfile.mkdtemp()
        cfg, home, fonts = (os.path.join(t, n) for n in ("cfg", "kittymux", "fonts"))
        os.makedirs(os.path.join(home, "python"))
        os.makedirs(cfg)
        os.makedirs(fonts)
        for n in ("tab_bar.py", "kittymux_agents.py"):
            open(os.path.join(home, "python", n), "w").write("# x\n")
            os.symlink(os.path.join(home, "python", n), os.path.join(cfg, n))
        open(os.path.join(cfg, "kittymux_mine.py"), "w").write("# not ours: a real file\n")
        os.symlink("/etc/hostname", os.path.join(cfg, "kittymux_foreign.py"))      # a link, but not into kittymux
        for n in ("kittymux-keys.conf", "include-tab-edge.conf"):
            open(os.path.join(cfg, n), "w").write("# generated\n")
        open(os.path.join(fonts, "kittymux-icons.ttf"), "w").write("x")
        open(os.path.join(cfg, "kitty.conf"), "w").write(
            "font_size 12\n\n"
            f"include {cfg}/kittymux-keys.conf\n\n"
            f"include {home}/kittymux.conf\n\n"
            f"include {cfg}/include-tab-edge.conf\n\n"
            f"geninclude {home}/python/kittymux_layout.py\n"
            "include my-other.conf\n")
        return cfg, home, fonts

    def test_plan_finds_only_what_install_added(self):
        cfg, home, fonts = self.fresh()
        plan = self.m.plan_uninstall(cfg, home, fonts)
        self.assertEqual(len(plan["conf_lines"]), 4)
        self.assertEqual(sorted(os.path.basename(p) for p in plan["links"]), ["kittymux_agents.py", "tab_bar.py"])
        self.assertEqual(sorted(os.path.basename(p) for p in plan["files"]), ["include-tab-edge.conf", "kittymux-keys.conf"])
        self.assertTrue(plan["font"])

    def test_apply_removes_them_keeps_everything_else_and_backs_up(self):
        cfg, home, fonts = self.fresh()
        self.m.apply_uninstall(self.m.plan_uninstall(cfg, home, fonts), cfg, "T")
        text = open(os.path.join(cfg, "kitty.conf")).read()
        self.assertEqual(text, "font_size 12\n\ninclude my-other.conf\n")
        self.assertTrue(os.path.exists(os.path.join(cfg, "kitty.conf.bak.kittymux-uninstall-T")))
        self.assertFalse(os.path.lexists(os.path.join(cfg, "tab_bar.py")))
        self.assertTrue(os.path.exists(os.path.join(cfg, "kittymux_mine.py")))               # a real file stays
        self.assertTrue(os.path.lexists(os.path.join(cfg, "kittymux_foreign.py")))           # a foreign link stays
        self.assertFalse(os.path.exists(os.path.join(fonts, "kittymux-icons.ttf")))

    def test_a_second_pass_finds_nothing(self):
        cfg, home, fonts = self.fresh()
        self.m.apply_uninstall(self.m.plan_uninstall(cfg, home, fonts), cfg, "T")
        plan = self.m.plan_uninstall(cfg, home, fonts)
        self.assertEqual((plan["conf_lines"], plan["links"], plan["files"], plan["font"]), ([], [], [], None))

    def test_dry_run_changes_nothing(self):
        import io, contextlib
        cfg, home, fonts = self.fresh()
        before = open(os.path.join(cfg, "kitty.conf")).read()
        old = (self.m.CFG, self.m.HOME_DIR)
        self.m.CFG, self.m.HOME_DIR = cfg, home
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(self.m.uninstall([]), 0)
        finally:
            self.m.CFG, self.m.HOME_DIR = old
        self.assertEqual(open(os.path.join(cfg, "kitty.conf")).read(), before)
        self.assertIn("dry run", out.getvalue())


class AnswerOrderTests(unittest.TestCase):
    """CodeRabbit on #51: kitty's send-text takes no condition, so the gap between the last screen read and the keys is kept as short
    as the calls allow: the width first, the screen last, and send-text straight after the check."""

    SCREEN = " Bash command\n   rm -rf node_modules\n Do you want to proceed?\n ❯ 1. Yes\n   2. No\n"

    def setUp(self):
        self.K = load()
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

    def run_answer(self, *extra, real_send=False):
        def fake_run(cmd, timeout=3.0):
            self.calls.append(cmd[4])
            if cmd[4] == "ls":
                return 0, json.dumps([{"tabs": [{"windows": [{"id": 7, "columns": 80}]}]}])
            return 0, self.SCREEN

        def fake_input(cmd, data, timeout=4.0):
            self.calls.append(cmd[4])
            return True, 0

        out = io.StringIO()
        with mock.patch.object(self.K, "_inbox_socket", return_value="unix:/nonexistent"), \
             mock.patch.object(self.K, "_run", side_effect=fake_run), \
             mock.patch.object(self.K, "_run_input", side_effect=None if real_send else fake_input, wraps=self.K._run_input if real_send else None), \
             redirect_stdout(out), redirect_stderr(err := io.StringIO()):
            rc = self.K.answer_cmd(["w4242.7", "allow", "--prompt-id", self.pin, *extra])
        self.err = err.getvalue()
        return rc, out.getvalue()

    def fake_kitty(self, body):
        """A `kitty` first on PATH for send-text: it stores what it was given (the keys delivered), then does `body`."""
        bindir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, bindir, True)
        self.got = os.path.join(bindir, "got")
        with open(os.path.join(bindir, "kitty"), "w", encoding="utf-8") as f:
            f.write(f'#!/bin/sh\ncat > "{self.got}"\n{body}\n')
        os.chmod(os.path.join(bindir, "kitty"), 0o755)
        return mock.patch.dict(os.environ, {"PATH": bindir + os.pathsep + os.environ.get("PATH", "")})

    def test_a_sender_that_delivers_then_hangs_is_sent_unconfirmed_not_refused(self):
        # CodeRabbit on #51: once send-text has started, a timeout may follow keys that were delivered
        with self.fake_kitty("sleep 30"), mock.patch.object(self.A, "SEND_S", 0.5):
            started = time.monotonic()
            rc, out = self.run_answer(real_send=True)
        self.assertLess(time.monotonic() - started, 10)
        with open(self.got, encoding="utf-8") as f:
            self.assertEqual(f.read(), "1")                                      # the keys did land
        self.assertEqual(rc, 4)
        self.assertIn("sent, unconfirmed", self.err)
        self.assertNotIn("did not take", self.err)

    def test_a_sender_that_fails_after_starting_is_sent_unconfirmed(self):
        with self.fake_kitty("exit 1"):
            rc, _ = self.run_answer(real_send=True)
        self.assertEqual((rc, "sent, unconfirmed" in self.err), (4, True))

    def test_a_sender_killed_by_a_signal_after_delivering_is_sent_unconfirmed(self):
        # CodeRabbit on #51: a signal's negative returncode is not "could not start"
        for sig in ("HUP", "TERM", "KILL"):
            with self.subTest(sig=sig), self.fake_kitty(f"kill -{sig} $$"):
                rc, _ = self.run_answer(real_send=True)
                with open(self.got, encoding="utf-8") as f:
                    self.assertEqual(f.read(), "1")
                self.assertEqual(rc, 4)
                self.assertIn("sent, unconfirmed", self.err)
                self.assertNotIn("did not take", self.err)

    def test_only_a_sender_that_never_started_is_not_taken(self):
        empty = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, empty, True)
        with mock.patch.dict(os.environ, {"PATH": empty}):
            rc, _ = self.run_answer(real_send=True)
        self.assertEqual(rc, 1)
        self.assertIn("did not take the keys", self.err)

    def test_the_width_is_read_first_and_the_keys_follow_the_screen_read(self):
        rc, out = self.run_answer()
        self.assertEqual(rc, 0)
        self.assertEqual(self.calls, ["ls", "get-text", "send-text"])
        self.assertTrue(out.startswith("sending allow to w4242.7\n"), out)       # said before the keys, for a caller that stops waiting

    def test_reads_past_their_deadline_type_nothing(self):
        with mock.patch.object(self.A, "READ_S", -1.0):
            rc, out = self.run_answer()
        self.assertEqual(rc, 3)
        self.assertNotIn("send-text", self.calls)
        self.assertNotIn("sending", out)

    def test_the_inbox_waits_longer_than_a_run_can_take(self):
        self.assertGreater(self.A.WAIT_S, self.A.READ_S + self.A.SEND_S + 1.0)       # + the CLI's own start


if __name__ == "__main__":
    unittest.main()


class ResumePromptTests(unittest.TestCase):
    """The prompt a restored agent window runs, driven through a real pty — the way kitty runs it."""
    SID = "0a1b2c3d-0000-4000-8000-000000000001"

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.bin = os.path.join(self.tmp.name, "bin")
        os.makedirs(self.bin)
        self.out = os.path.join(self.tmp.name, "ran")
        for name in ("claude", "fakeshell"):
            with open(os.path.join(self.bin, name), "w") as f:
                f.write('#!/bin/sh\necho "%s $*" > "$RAN"\n' % name)
            os.chmod(os.path.join(self.bin, name), 0o755)
        self.env = dict(os.environ, KITTYMUX_STATE=self.tmp.name, RAN=self.out, PATH=self.bin + ":/usr/bin:/bin", SHELL=os.path.join(self.bin, "fakeshell"),
                        XDG_CONFIG_HOME=os.path.join(self.tmp.name, "xdg"))
        self.env.pop("KITTYMUX_RESUME", None)
        sys_path = os.path.join(ROOT, "python")
        import sys
        sys.path.insert(0, sys_path)
        import kittymux_resume as R
        self.info = R.prompt_info("claude", "exact", self.SID, ["claude", "--model", "x"], ["claude", "--model", "x", "--resume", self.SID])

    def tearDown(self):
        self.tmp.cleanup()

    def run_prompt(self, keys, info=None, env=None):
        """Run the prompt on a pty, send `keys` once it is showing, return (what ran, the screen text)."""
        import pty
        import select
        import time
        pid, fd = pty.fork()
        if pid == 0:
            os.execve(os.path.join(ROOT, "bin", "kittymux"), ["kittymux", "resume-prompt", "--info", info or self.info], env or self.env)
        screen, sent, deadline = b"", False, time.time() + 10
        while time.time() < deadline:
            r, _, _ = select.select([fd], [], [], 0.2)
            if r:
                try:
                    chunk = os.read(fd, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                screen += chunk
            if not sent and b"commands" in screen and keys is not None:
                for key in ([keys] if isinstance(keys, bytes) else keys):
                    time.sleep(0.3)
                    os.write(fd, key)
                sent = True
            done, _ = os.waitpid(pid, os.WNOHANG)
            if done:
                break
        else:
            os.kill(pid, 9)
            os.waitpid(pid, 0)
            self.fail("the prompt did not finish: " + screen.decode(errors="replace"))
        ran = open(self.out).read().strip() if os.path.exists(self.out) else ""
        return ran, screen.decode(errors="replace")

    def test_enter_resumes_the_conversation_with_every_flag(self):
        ran, screen = self.run_prompt(b"\r")
        self.assertEqual(ran, "claude --model x --resume " + self.SID)
        self.assertIn("resume session 0a1b2c3d", screen)

    def test_n_starts_a_new_conversation_with_the_original_command(self):
        self.assertEqual(self.run_prompt(b"n")[0], "claude --model x")

    def test_s_and_a_lone_escape_open_a_shell(self):
        self.assertEqual(self.run_prompt(b"s")[0], "fakeshell")
        self.assertEqual(self.run_prompt(b"\x1b")[0], "fakeshell")

    def test_a_resumes_and_answers_the_other_waiting_prompts(self):
        self.assertEqual(self.run_prompt(b"a")[0], "claude --model x --resume " + self.SID)
        until = float(open(os.path.join(self.tmp.name, "resume-all-until")).read())
        self.assertGreater(until, __import__("time").time() + 60)
        ran, screen = self.run_prompt(None)                                           # the next restored window does not even ask
        self.assertEqual(ran, "claude --model x --resume " + self.SID)

    def test_auto_mode_never_asks(self):
        ran, screen = self.run_prompt(None, env=dict(self.env, KITTYMUX_RESUME="auto"))
        self.assertEqual(ran, "claude --model x --resume " + self.SID)
        self.assertNotIn("Enter", screen)

    def test_i_shows_both_commands_and_keeps_waiting(self):
        import time
        ran, screen = self.run_prompt([b"i", b"s"])           # "i" prints and keeps waiting; "s" then leaves
        self.assertEqual(ran, "fakeshell")
        self.assertIn("--resume " + self.SID, screen)

    def test_the_window_is_titled_while_it_asks_and_the_title_is_cleared_before_the_agent_takes_over(self):
        """An unnamed restored tab showed "python" (the prompt's own process); and an agent that never sets a title must not be left with a stale one."""
        asking = "\x1b]2;↻ claude — resume?\x07"
        clear = "\x1b]2;\x07"
        for keys in (b"\r", b"n", b"s", b"a"):
            ran, screen = self.run_prompt(keys)
            self.assertIn(asking, screen, keys)
            self.assertGreater(screen.rindex(clear), screen.index(asking), keys)           # cleared AFTER it was set, i.e. before the exec

    def test_a_hostile_agent_name_in_a_session_file_cannot_inject_into_the_title(self):
        import sys
        sys.path.insert(0, os.path.join(ROOT, "python"))
        import kittymux_resume as R
        info = R.prompt_info("claude", "exact", self.SID, ["claude"], ["claude", "--resume", self.SID])
        hostile = info.replace('"agent": "claude"', '"agent": "cl\\u001b]0;pwned\\u0007aude"')
        ran, screen = self.run_prompt(b"s", info=hostile)
        self.assertNotIn("pwned\x07", screen.replace("\x1b]2;↻", ""))                  # whatever the validator did with it, no raw OSC from the name

    def test_an_invalid_record_opens_a_shell_instead_of_running_anything(self):
        ran, screen = self.run_prompt(None, info='{"agent":"claude","mode":"exact","sid":"","orig":["claude"],"resume":["rm","-rf","x"]}')
        self.assertEqual(ran, "fakeshell")
        self.assertIn("do not understand", screen)

    def test_a_missing_agent_falls_back_to_a_shell(self):
        os.unlink(os.path.join(self.bin, "claude"))
        ran, screen = self.run_prompt(b"\r")
        self.assertEqual(ran, "fakeshell")
        self.assertIn("not on PATH", screen)


class FeaturesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def run_cmd(self, *argv, nudged=1, extra_env=None):
        import contextlib
        import io
        import tempfile
        sdir = tempfile.mkdtemp()
        env = {"KITTYMUX_STATE": sdir, **(extra_env or {})}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(self.m, "_nudge_bars", return_value=nudged), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            for k in [k for k in os.environ if k.startswith("KITTYMUX_") and k not in env]:
                os.environ.pop(k)
            rc = self.m.features_cmd(list(argv))
        return rc, out.getvalue(), err.getvalue(), sdir

    def test_list_shows_every_feature_and_where_it_comes_from(self):
        rc, out, _err, _ = self.run_cmd()
        self.assertEqual(rc, 0)
        for name in ("folder", "hue", "collide", "sheet", "hover", "panetitle", "motion", "titles"):
            self.assertIn(name, out)
        self.assertIn("default", out)

    def test_off_and_on_round_trip(self):
        rc, out, _e, sdir = self.run_cmd("off", "hue")
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(os.path.join(sdir, "hue-off")))

    def test_preset_and_unknown_names(self):
        rc, _o, _e, sdir = self.run_cmd("preset", "minimal")
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(os.path.join(sdir, "hue-off")))
        rc, _o, err, _ = self.run_cmd("on", "nonsense")
        self.assertEqual(rc, 2)
        self.assertIn("unknown setting", err)
        rc, _o, err, _ = self.run_cmd("preset", "loud")
        self.assertEqual(rc, 2)

    def test_usage_on_garbage(self):
        rc, _o, err, _ = self.run_cmd("frobnicate")
        self.assertEqual(rc, 2)
        self.assertIn("usage: kirx settings", err)

    def test_an_env_override_is_called_out(self):
        import contextlib
        import io
        import tempfile
        sdir = tempfile.mkdtemp()
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"KITTYMUX_STATE": sdir, "KITTYMUX_HUE": "off"}), mock.patch.object(self.m, "_nudge_bars"), \
                contextlib.redirect_stdout(out):
            self.m.features_cmd(["on", "hue"])
        self.assertIn("KITTYMUX_HUE", out.getvalue())

    def test_pieces_that_do_not_exist_yet_say_so(self):
        """`off sheet` must not look like it stopped something: nothing reads that switch yet."""
        _rc, out, _e, _ = self.run_cmd()
        for name in ("sheet", "hover"):
            line = next(ln for ln in out.splitlines() if ln.split()[:1] == [name])
            self.assertIn("planned", line, line)
        for name in ("folder", "hue", "collide", "panetitle", "motion", "titles"):
            line = next(ln for ln in out.splitlines() if ln.split()[:1] == [name])
            self.assertNotIn("planned", line, line)
        rc, out, _e, sdir = self.run_cmd("off", "sheet")
        self.assertEqual(rc, 0)
        self.assertIn("not built yet", out)
        self.assertTrue(os.path.exists(os.path.join(sdir, "sheet-off")))      # still saved, for when it exists
        rc, out, _e, _ = self.run_cmd("off", "hue")
        self.assertNotIn("not built yet", out)

    def test_help_prints_usage_and_succeeds(self):
        for flag in ("-h", "--help", "help"):
            rc, out, err, _ = self.run_cmd(flag)
            self.assertEqual(rc, 0, flag)
            self.assertIn("usage: kirx settings", out)
            self.assertEqual(err, "")

    def test_features_is_in_the_help_the_cli_prints(self):
        self.assertIn("kittymux features", self.m.__doc__)

    def test_the_env_note_only_fires_for_a_value_that_actually_wins(self):
        _rc, out, _e, _ = self.run_cmd("on", "hue", extra_env={"KITTYMUX_HUE": "banana"})
        self.assertNotIn("KITTYMUX_HUE", out)                  # garbage is ignored by the resolver, so it does not "win"
        _rc, out, _e, _ = self.run_cmd("on", "hue", extra_env={"KITTYMUX_HUE": "off"})
        self.assertIn("KITTYMUX_HUE", out)

    def test_an_unwritable_state_dir_is_a_message_not_a_traceback(self):
        with mock.patch.object(self.m.kittymux_switches, "set_switch", side_effect=PermissionError("denied")):
            rc, out, err, _ = self.run_cmd("off", "hue")
        self.assertEqual(rc, 1)
        self.assertIn("denied", err)
        self.assertNotIn("Traceback", err)

    def test_it_says_how_many_kitties_it_reloaded(self):
        _rc, out, _e, _ = self.run_cmd("off", "hue", nudged=2)
        self.assertIn("reloaded 2 kitties", out)
        _rc, out, _e, _ = self.run_cmd("off", "hue", nudged=1)
        self.assertIn("reloaded 1 kitty", out)
        _rc, out, _e, _ = self.run_cmd("off", "hue", nudged=0)
        self.assertIn("no running kitty found", out)


class KeysCmdTests(unittest.TestCase):
    """`kittymux keys`: chords that BOTH your kitty config and kittymux define. kitty reads kittymux-keys.conf after your files and the last
    definition wins — a clash silently switches your own shortcut off."""

    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        with open(os.path.join(d, "kitty.conf"), "w") as f:
            f.write("include userprefs.conf\ninclude %s/kittymux-keys.conf\n" % d)
        with open(os.path.join(d, "userprefs.conf"), "w") as f:
            f.write("map ctrl+alt+shift+h launch --type=background /x/scratch-tab.sh --cwd /home/u/.config/hypr -- nvim\n"
                    "map ctrl+alt+q close_window_with_confirmation\n")
        with open(os.path.join(d, "kittymux-keys.conf"), "w") as f:
            f.write("map ctrl+alt+shift+h toggle_window_title_bars\nmap ctrl+alt+q close_window_with_confirmation\nmap ctrl+alt+z layout_action maximize\n")

    def tearDown(self):
        self.tmp.cleanup()

    def run_keys(self, *argv):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(self.m, "CFG", self.tmp.name), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = self.m.keys_cmd(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_it_lists_a_chord_both_define_with_different_actions_and_who_wins(self):
        rc, out, _e = self.run_keys()
        self.assertEqual(rc, 0)
        self.assertIn("ctrl+alt+shift+h", out)
        self.assertIn("userprefs.conf", out)
        self.assertIn("scratch-tab.sh", out)
        self.assertIn("toggle_window_title_bars", out)
        self.assertNotIn("ctrl+alt+q", out)                           # same action in both: not a clash
        self.assertIn("kirX", out.split("ctrl+alt+shift+h")[0])   # the header says kittymux's wins

    def test_it_says_so_when_nothing_clashes(self):
        with open(os.path.join(self.tmp.name, "userprefs.conf"), "w") as f:
            f.write("map ctrl+alt+x launch htop\n")
        rc, out, _e = self.run_keys("conflicts")
        self.assertEqual(rc, 0)
        self.assertIn("no chord is defined by both", out)

    def test_a_missing_kittymux_file_or_config_is_not_an_error(self):
        os.unlink(os.path.join(self.tmp.name, "kittymux-keys.conf"))
        rc, out, _e = self.run_keys()
        self.assertEqual(rc, 0)
        self.assertIn("no chord is defined by both", out)

    def test_junk_arguments_get_usage(self):
        rc, _o, err = self.run_keys("frobnicate")
        self.assertEqual(rc, 2)
        self.assertIn("usage: kirx keys", err)


class JoinCmdTests(unittest.TestCase):
    """`kittymux join`: the chord's twin for a shell. It only validates and hands over to python/join-kit.py in the kitty it was started inside."""

    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def run_join(self, argv, sock="unix:/nonexistent/mykitty-1", win="7"):
        import io
        from contextlib import redirect_stderr
        from unittest.mock import patch
        err = io.StringIO()
        calls = []
        with patch.object(self.m, "_own_kitty_socket", return_value=sock), \
                patch.dict(os.environ, {"KITTY_WINDOW_ID": win} if win else {}, clear=False), \
                patch.object(self.m.subprocess, "run", side_effect=lambda cmd, **kw: calls.append(cmd) or type("R", (), {"returncode": 0})()), \
                redirect_stderr(err):
            if not win:
                os.environ.pop("KITTY_WINDOW_ID", None)
            rc = self.m.join_cmd(argv)
        return rc, err.getvalue(), calls

    def test_junk_arguments_are_refused_with_usage(self):
        for argv in (["--to"], ["--to", "abc"], ["--to", "-3"], ["--side", "sideways"], ["--side"], ["nope"], ["--pane", "--what"]):
            rc, err, calls = self.run_join(argv)
            self.assertEqual(rc, 2, argv)
            self.assertIn("usage: kirx join", err)
            self.assertEqual(calls, [], "nothing may run for bad input")

    def test_outside_a_kitty_it_says_so_and_runs_nothing(self):
        rc, err, calls = self.run_join([], sock=None)
        self.assertEqual(rc, 1)
        self.assertIn("run it from a pane", err)
        self.assertEqual(calls, [])
        rc, err, calls = self.run_join([], win="")
        self.assertEqual(rc, 1)
        self.assertEqual(calls, [])

    def test_it_hands_over_to_the_kitten_in_this_kitty_for_this_pane(self):
        rc, _err, calls = self.run_join(["--to", "12", "--side", "below", "--pane"])
        self.assertEqual(rc, 0)
        cmd = calls[0]
        self.assertEqual(cmd[:6], ["kitty", "@", "--to", "unix:/nonexistent/mykitty-1", "kitten", "--match"])
        self.assertEqual(cmd[6], "id:7")
        self.assertTrue(cmd[7].endswith("python/join-kit.py"))
        self.assertEqual(cmd[8:], ["--to", "12", "--side", "below", "--pane"])

    def test_without_a_target_the_picker_opens(self):
        rc, _err, calls = self.run_join([])
        self.assertEqual(rc, 0)
        self.assertEqual(calls[0][8:], [])


class PeekCmdTests(unittest.TestCase):
    """`kittymux peek [TAB_ID | --waiting]`: opens the peek card (python/peek-kit.py) over the pane it is run from, for this tab, a given tab or the agent that needs you most."""
    LS = [{"id": 1, "tabs": [{"id": 10, "windows": [{"id": 7}, {"id": 8, "is_focused": True}]}, {"id": 11, "windows": [{"id": 9}]}]}]

    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def run_peek(self, argv, sock="unix:/nonexistent/mykitty-200", win="7", rows_target=None, ls=None):
        import io
        from contextlib import redirect_stderr
        from unittest.mock import patch
        err, calls, notes = io.StringIO(), [], []
        with patch.object(self.m, "_own_kitty_socket", return_value=sock), \
                patch.object(self.m, "_ls", return_value=self.LS if ls is None else ls), \
                patch.object(self.m, "_pick_data", return_value=([], [], [], [])), \
                patch.object(self.m.kittymux_launcher, "build_rows", return_value=[]), \
                patch.object(self.m.kittymux_launcher, "needs_you_target", return_value=rows_target), \
                patch.object(self.m, "_notify", side_effect=notes.append), \
                patch.dict(os.environ, {"KITTY_WINDOW_ID": win} if win else {}, clear=False), \
                patch.object(self.m.subprocess, "run", side_effect=lambda cmd, **kw: calls.append(cmd) or type("R", (), {"returncode": 0})()), \
                redirect_stderr(err):
            if not win:
                os.environ.pop("KITTY_WINDOW_ID", None)
            rc = self.m.peek_cmd(argv)
        return rc, err.getvalue(), calls, notes

    def test_junk_arguments_are_refused_with_usage(self):
        for argv in (["abc"], ["-3"], ["--tab"], ["12", "13"], ["--waiting", "12"], ["--what"]):
            rc, err, calls, _ = self.run_peek(argv)
            self.assertEqual(rc, 2, argv)
            self.assertIn("usage: kirx peek", err)
            self.assertEqual(calls, [])

    def test_outside_a_kitty_it_says_so_and_runs_nothing(self):
        rc, err, calls, _ = self.run_peek([], sock=None)
        self.assertEqual(rc, 1)
        self.assertIn("run it from a pane", err)
        self.assertEqual(calls, [])

    def test_a_key_bound_launch_uses_the_focused_pane_not_its_own_hidden_window(self):
        """`launch --type=background` runs us in a hidden window with its own id (KITTY_WINDOW_ID): that is not a pane of any tab and `--match id:` finds nothing."""
        rc, _err, calls, _ = self.run_peek([], win="5")                     # 5 is not in `ls`; window 8 is the focused one (tab 10)
        self.assertEqual(rc, 0)
        self.assertEqual((calls[0][6], calls[0][8:]), ("id:8", ["10"]))
        rc, _err, calls, _ = self.run_peek([], win="")                      # no id at all
        self.assertEqual((rc, calls[0][6]), (0, "id:8"))

    def test_with_no_pane_to_show_the_card_over_it_says_so(self):
        ls = [{"id": 1, "tabs": [{"id": 10, "windows": [{"id": 7}]}]}]       # nothing focused
        rc, err, calls, _ = self.run_peek([], win="5", ls=ls)
        self.assertEqual(rc, 1)
        self.assertEqual(calls, [])
        self.assertIn("focused", err)

    def test_with_no_argument_it_peeks_at_this_panes_tab(self):
        rc, _err, calls, _ = self.run_peek([], win="9")
        self.assertEqual(rc, 0)
        cmd = calls[0]
        self.assertEqual(cmd[:6], ["kitty", "@", "--to", "unix:/nonexistent/mykitty-200", "kitten", "--match"])
        self.assertEqual(cmd[6], "id:9")
        self.assertTrue(cmd[7].endswith("python/peek-kit.py"))
        self.assertEqual(cmd[8:], ["11"])                                   # window 9 lives in tab 11

    def test_a_tab_id_is_passed_through_when_this_kitty_has_it(self):
        rc, _err, calls, _ = self.run_peek(["10"])
        self.assertEqual((rc, calls[0][8:]), (0, ["10"]))

    def test_a_tab_this_kitty_does_not_have_is_refused(self):
        rc, err, calls, _ = self.run_peek(["99"])
        self.assertEqual(rc, 1)
        self.assertIn("no tab 99", err)
        self.assertEqual(calls, [])

    def test_waiting_peeks_at_the_tab_of_the_agent_that_needs_you(self):
        rc, _err, calls, _ = self.run_peek(["--waiting"], win="7", rows_target="9")
        self.assertEqual((rc, calls[0][6], calls[0][8:]), (0, "id:7", ["11"]))          # shown over THIS pane (7), about the tab of window 9

    def test_waiting_with_nothing_waiting_says_so_without_opening_anything(self):
        rc, err, calls, notes = self.run_peek(["--waiting"], rows_target=None)
        self.assertEqual(rc, 1)
        self.assertIn("needs you", err)
        self.assertEqual(calls, [])
        self.assertEqual(len(notes), 1)                                   # a key-bound command has no terminal: the message must reach the desktop

    def test_waiting_whose_window_is_gone_is_refused(self):
        rc, err, calls, _ = self.run_peek(["--waiting"], rows_target="555")
        self.assertEqual(rc, 1)
        self.assertEqual(calls, [])


class UsageLaunchTests(unittest.TestCase):
    def setUp(self):
        self.m = load()

    def test_picker_usage_entry_is_available_without_any_agents(self):
        with mock.patch.object(self.m, "_focused_socket", return_value=None), mock.patch.object(self.m, "_pick_data", return_value=([], [], [], [])), mock.patch.object(self.m, "_focus_cwd", return_value=""), mock.patch.object(self.m, "_risk_table", return_value={}), mock.patch("builtins.print") as out:
            self.assertEqual(self.m.pick(["--json"]), 0)
            rows = json.loads(out.call_args.args[0])
        self.assertEqual(rows[0]["action"]["op"], "usage")

    def test_global_usage_opens_separate_window_and_clears_parent_identity(self):
        with mock.patch.dict(os.environ, KITTY_PID="7", KITTY_WINDOW_ID="8", KITTY_LISTEN_ON="unix:/synthetic", KITTYMUX_TARGET="unix:/synthetic"), mock.patch.object(self.m.subprocess, "Popen") as start:
            self.assertEqual(self.m.usage_cmd(["--window"]), 0)
        args, kw = start.call_args
        self.assertIn("kittymux-usage", args[0])
        self.assertTrue(kw["start_new_session"])
        self.assertNotIn("KITTY_PID", kw["env"])
        self.assertNotIn("KITTYMUX_TARGET", kw["env"])

    def test_inside_kitty_usage_uses_own_socket(self):
        with mock.patch.object(self.m, "_own_kitty_socket", return_value="unix:/own"), mock.patch.object(self.m, "_modal_launch", return_value=0) as launch, mock.patch.dict(os.environ, KITTY_WINDOW_ID="8"):
            self.assertEqual(self.m.usage_cmd([]), 0)
        launch.assert_called_once_with("unix:/own", "usage", 8)


class PanelVerbTests(unittest.TestCase):
    """`kittymux panel summon|dock` are in the usage line and in mux-panel, and the CHANGELOG announces them: the CLI must pass them on (it rejected them with exit 2)."""

    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def run_panel(self, argv):
        with mock.patch.object(self.m.subprocess, "run", return_value=types.SimpleNamespace(returncode=0)) as run:
            code = self.m.panel_cmd(argv)
        return code, run

    def test_every_verb_in_the_usage_line_reaches_mux_panel(self):
        for verb in ("toggle", "start", "stop", "status", "summon", "dock", "wider", "narrower"):
            code, run = self.run_panel([verb])
            self.assertEqual(code, 0, verb)
            self.assertEqual(run.call_args[0][0][1:], [verb])

    def test_unknown_verbs_and_bad_widths_are_usage_errors(self):
        for argv in (["summoned"], ["dock", "now"], ["width"], ["width", "x"]):
            code, run = self.run_panel(argv)
            self.assertEqual(code, 2, argv)
            run.assert_not_called()


class DanglingValueTests(unittest.TestCase):
    """An option that ends the command line with no value used to be read as an empty string: `spawn claude --cwd` started claude in the current directory
    (or `/`), `sessions new x --cwd` saved a template for ''. Each is now a usage error (exit 2) and starts nothing."""

    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def run_cmd(self, argv):
        with mock.patch.object(self.m, "_run", side_effect=AssertionError("must not reach kitty")), \
             mock.patch.object(self.m.subprocess, "Popen", side_effect=AssertionError("must not start a process")), \
             mock.patch("sys.stderr") as err:
            code = self.m.main(argv)
        return code, "".join(c.args[0] for c in err.write.call_args_list)

    def test_every_dangling_option_is_exit_2_with_its_name(self):
        for argv, flag in ((["spawn", "claude", "--cwd"], "--cwd"), (["sessions", "new", "x", "--cwd"], "--cwd"),
                           (["sessions", "new", "x", "--agent"], "--agent"), (["fanout", "do it", "claude", "--name"], "--name"),
                           (["fanout", "do it", "claude", "--base"], "--base"), (["explain", "--window"], "--window"),
                           (["hooks", "--settings"], "--settings")):
            code, err = self.run_cmd(argv)
            self.assertEqual(code, 2, argv)
            self.assertIn(f"{flag} needs a value", err, argv)

    def test_an_option_followed_by_another_option_is_not_given_a_value(self):
        code, err = self.run_cmd(["spawn", "claude", "--cwd", "--tab"])
        self.assertEqual(code, 2)
        self.assertIn("--cwd needs a value", err)


class RestoreSpawnTests(unittest.TestCase):
    def test_a_missing_kitty_binary_is_exit_1_and_does_not_claim_success(self):
        m = load()
        with tempfile.TemporaryDirectory() as d:
            session = os.path.join(d, "x.kitty-session")
            open(session, "w").close()
            with mock.patch.object(m, "_find_session", return_value=session), mock.patch.object(m, "_target_socket", return_value=None), \
                 mock.patch.object(m.subprocess, "Popen", side_effect=FileNotFoundError("kitty")), \
                 mock.patch("sys.stdout") as out, mock.patch("sys.stderr"):
                code = m.sessions_restore([session])
        self.assertEqual(code, 1)
        self.assertNotIn("opening", "".join(c.args[0] for c in out.write.call_args_list))


class FocusedBeatsNewestTests(unittest.TestCase):
    """Started from outside every kitty (a window-manager bind): two kitties, the OLDER one has the keyboard focus. The commands below must act on it."""

    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def test_commands_started_outside_a_kitty_follow_the_focus(self):
        src = open(os.path.join(ROOT, "bin", "kittymux"), encoding="utf-8").read()
        for fn in ("layout", "sessions_save", "sessions_list", "sessions_restore", "changes_cmd", "snooze", "explain", "screenshot", "dim"):
            body = src[src.index(f"\ndef {fn}(") + 1:]
            body = body[:body.index("\ndef ", 1)]
            self.assertNotIn("_target_socket()", body, f"{fn} must use _focused_socket(): from a WM bind _target_socket() is 'the newest kitty'")

    def test_the_focused_kitty_wins_over_the_newest(self):
        older, newer = "unix:/run/user/1000/mykitty-100", "unix:/run/user/1000/mykitty-200"
        data = {older: [{"is_focused": True, "tabs": []}], newer: [{"is_focused": False, "tabs": []}]}
        with mock.patch.object(self.m, "_own_kitty_socket", return_value=None), \
             mock.patch.object(self.m, "_sockets", return_value=[newer, older]), \
             mock.patch.object(self.m, "_ls", side_effect=lambda s: data[s]), \
             mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KITTYMUX_TARGET", None)
            self.assertEqual(self.m._focused_socket(), older)

    def test_the_kitty_we_were_started_in_wins_over_the_focused_one(self):
        mine, other = "unix:/run/user/1000/mykitty-100", "unix:/run/user/1000/mykitty-200"
        with mock.patch.object(self.m, "_own_kitty_socket", return_value=mine), \
             mock.patch.object(self.m, "_sockets", return_value=[other, mine]), \
             mock.patch.object(self.m, "_ls", side_effect=lambda s: [{"is_focused": s == other, "tabs": []}]), \
             mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KITTYMUX_TARGET", None)
            self.assertEqual(self.m._focused_socket(), mine)


class GuessIsSaidTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def said(self, tty, run):
        with mock.patch("sys.stderr") as err:
            err.isatty.return_value = tty
            run()
        return "".join(c.args[0] for c in err.write.call_args_list)

    def test_a_guessed_kitty_is_named_for_a_person_at_a_terminal(self):
        sock = "unix:/run/user/1000/mykitty-200"
        with mock.patch.object(self.m, "_own_kitty_socket", return_value=None), mock.patch.object(self.m, "_socket_dirs", return_value=["/x"]), \
             mock.patch.object(__import__("kittymux_sockets"), "target_how", return_value=(sock, "newest")), \
             mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KITTYMUX_TARGET", None)
            self.assertIn("kitty 200 (the newest one", self.said(True, lambda: self.m._target_socket()))
            self.assertEqual(self.said(False, lambda: self.m._target_socket()), "")

    def test_the_kitty_we_were_started_in_is_never_called_a_guess(self):
        with mock.patch.object(self.m, "_own_kitty_socket", return_value="unix:/run/user/1000/mykitty-100"), mock.patch.object(self.m, "_socket_dirs", return_value=["/x"]), \
             mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KITTYMUX_TARGET", None)
            self.assertEqual(self.said(True, lambda: self.m._target_socket()), "")


class OneNoSocketMessageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def test_the_wording_lives_in_kittymux_diag_only(self):
        src = open(os.path.join(ROOT, "bin", "kittymux"), encoding="utf-8").read()
        self.assertEqual(src.count("no kitty remote-control socket found"), 1, "only doctor's warning title may carry the phrase; use _no_socket()")
        self.assertNotIn("no trusted kitty socket", src)

    def test_no_socket_says_it_in_one_line_and_returns_1(self):
        with mock.patch.object(self.m, "_socket_dirs", return_value=["/x", "/y"]), mock.patch("sys.stderr") as err:
            err.isatty.return_value = True
            self.assertEqual(self.m._no_socket("spawn"), 1)
        said = "".join(c.args[0] for c in err.write.call_args_list)
        self.assertIn("kirx spawn: no kitty remote-control socket found (looked in /x, /y)", said)

    def test_a_command_without_a_terminal_leaves_a_line_doctor_can_show(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(self.m.kittymux_layout, "state_dir", return_value=d), \
             mock.patch.object(self.m, "_socket_dirs", return_value=["/x"]), mock.patch("sys.stderr") as err:
            err.isatty.return_value = False
            self.m._no_socket("workflow nav")
            import kittymux_diag
            self.assertEqual(len(kittymux_diag.recent_failures(d)), 1)
            self.assertIn("workflow nav: no kitty socket", kittymux_diag.recent_failures(d)[0])


class SettingsCmdTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = {"KITTYMUX_STATE": self.tmp.name}
        for k in list(os.environ):
            if k.startswith("KITTYMUX_") and k != "KITTYMUX_STATE":
                env[k] = ""
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        nudge = mock.patch.object(self.m, "_nudge_bars", return_value=1)
        self.nudge = nudge.start()
        self.addCleanup(nudge.stop)

    def run_cmd(self, *argv):
        with mock.patch("sys.stdout") as out, mock.patch("sys.stderr") as err:
            code = self.m.settings_cmd(list(argv))
        join = lambda m: "".join(c.args[0] for c in m.write.call_args_list)       # noqa: E731
        return code, join(out), join(err)

    def files(self):
        return sorted(os.listdir(self.tmp.name))

    def test_list_shows_every_group_and_every_setting(self):
        code, out, _ = self.run_cmd()
        self.assertEqual(code, 0)
        import kittymux_switches as SW
        for group in SW.GROUPS:
            self.assertIn(group, out)
        for sw in SW.CATALOG:
            self.assertIn(sw.id, out)

    def test_off_and_on_write_and_remove_the_one_file(self):
        self.assertEqual(self.run_cmd("off", "bell")[0], 0)
        self.assertEqual(self.files(), ["bell-off"])
        self.assertEqual(self.run_cmd("on", "bell")[0], 0)
        self.assertEqual(self.files(), [])

    def test_a_risky_switch_needs_yes_and_says_why(self):
        for name in ("usage-live", "attention", "resume-auto"):
            code, _, err = self.run_cmd("on", name)
            self.assertEqual(code, 2, name)
            self.assertIn("--yes", err)
            self.assertEqual(self.files(), [], name)
        self.assertEqual(self.run_cmd("on", "usage-live", "--yes")[0], 0)
        self.assertEqual(self.files(), ["usage-live-on"])
        self.assertEqual(self.run_cmd("off", "usage-live")[0], 0)          # off never asks
        self.assertEqual(self.files(), [])

    def test_unknown_names_and_extra_words_are_usage_errors(self):
        self.assertEqual(self.run_cmd("on", "nope")[0], 2)
        self.assertEqual(self.run_cmd("off", "bell", "now")[0], 2)
        self.assertEqual(self.run_cmd("frobnicate")[0], 2)
        self.assertEqual(self.files(), [])

    def test_reset_by_name_by_group_and_all(self):
        for name in ("bell", "notify", "hue"):
            self.run_cmd("off", name)
        self.assertEqual(self.run_cmd("reset", "bell")[0], 0)
        self.assertEqual(self.files(), ["hue-off", "notify-off"])
        self.assertEqual(self.run_cmd("reset", "notifications")[0], 0)
        self.assertEqual(self.files(), ["hue-off"])
        self.assertEqual(self.run_cmd("reset", "all")[0], 0)
        self.assertEqual(self.files(), [])

    def test_a_setting_held_by_the_environment_says_so(self):
        with mock.patch.dict(os.environ, {"KITTYMUX_BELL": "0"}):
            code, out, _ = self.run_cmd("on", "bell")
        self.assertEqual(code, 0)
        self.assertIn("KITTYMUX_BELL", out)

    def test_apply_reloads_once_and_a_change_reloads_too(self):
        self.run_cmd("apply")
        self.assertEqual(self.nudge.call_count, 1)
        self.run_cmd("off", "hue")
        self.assertEqual(self.nudge.call_count, 2)

    def test_a_directory_in_the_way_is_exit_1_not_a_traceback(self):
        os.mkdir(os.path.join(self.tmp.name, "hue-off"))
        code, _, err = self.run_cmd("off", "hue")
        self.assertEqual(code, 1)
        self.assertIn("cannot save", err)


class LsMemoTests(unittest.TestCase):
    def test_a_fresh_read_skips_the_two_second_memo(self):
        m = load()
        m._LS_MEMO.clear()
        answers = iter([(0, '[{"id": 1}]'), (0, '[{"id": 2}]')])
        with mock.patch.object(m, "_run", side_effect=lambda *a, **k: next(answers)) as run:
            self.assertEqual(m._ls("unix:/s"), [{"id": 1}])
            self.assertEqual(m._ls("unix:/s"), [{"id": 1}])
            self.assertEqual(run.call_count, 1)
            self.assertEqual(m._ls("unix:/s", fresh=True), [{"id": 2}])
            self.assertEqual(run.call_count, 2)

    def test_focus_wm_asks_for_a_fresh_listing(self):
        m = load()
        with mock.patch.object(m, "_ls", return_value=[]) as ls:
            m._focus_wm(42, "unix:/s")
        ls.assert_called_once_with("unix:/s", fresh=True)


class MuteCommandTests(unittest.TestCase):
    """`kittymux mute [TAB]` / `unmute`: the store is per kitty, the tab is resolved from `ls`, and nothing is touched without a kitty."""

    LS = [{"id": 1, "is_focused": True, "tabs": [
        {"id": 3, "title": "api", "windows": [{"id": 30, "foreground_processes": [{"cmdline": ["zsh"]}]}]},
        {"id": 4, "title": "pricing review", "windows": [{"id": 40, "foreground_processes": [{"cmdline": ["codex"]}]},
                                                         {"id": 41, "foreground_processes": [{"cmdline": ["zsh"]}]}]}]}]

    def setUp(self):
        self.m = load()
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


_GIT_ENV = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}     # never act on an inherited GIT_DIR (a hook running the suite)
_GIT_ENV.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")


@unittest.skipUnless(shutil.which("git"), "git not installed")
class LiveCheckoutTests(unittest.TestCase):
    """Live kitties load whatever the checkout they are linked to has checked out. A feature branch left checked out there ran
    as 'the release' for 10 days (2026-11-15..25) while main got fixes it never saw: doctor names the branch."""

    @classmethod
    def setUpClass(cls):
        cls.m = load()

    def _git(self, repo, *args):
        subprocess.run(["git", "-C", repo, "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
                       check=True, capture_output=True, env=_GIT_ENV)

    def _root(self, name="root"):
        root = os.path.join(tempfile.mkdtemp(), name)
        os.makedirs(root)
        self.addCleanup(shutil.rmtree, os.path.dirname(root), True)
        return root

    def _install(self, root=None, git=True):
        root = root or self._root()
        repo, cfg = os.path.join(root, "repo"), os.path.join(root, "cfg")
        os.makedirs(os.path.join(repo, "python")); os.makedirs(cfg)
        with open(os.path.join(repo, "python", "tab_bar.py"), "w") as f:
            f.write("# bar\n")
        if git:
            self._git(repo, "init", "-q", "-b", "main")
            self._git(repo, "add", "-A"); self._git(repo, "commit", "-q", "-m", "init")
        os.symlink(os.path.join(repo, "python", "tab_bar.py"), os.path.join(cfg, "tab_bar.py"))
        return repo, cfg

    def _doctor(self, cfg):
        r = self.m.Report()
        out = io.StringIO()
        with redirect_stdout(out), patch.dict(os.environ, {"GIT_DIR": "/nonexistent-git-dir"}):   # the doctor must ignore it too
            self.m._doctor_live_checkout(r, cfg)
        return r.warn, out.getvalue()

    def test_main_checked_out_is_fine(self):
        repo, cfg = self._install()
        self.assertEqual(self.m.live_checkout(cfg), os.path.realpath(repo))
        warn, out = self._doctor(cfg)
        self.assertEqual(warn, 0)
        self.assertIn("on main", out)

    def test_a_feature_branch_checked_out_is_named(self):
        repo, cfg = self._install()
        self._git(repo, "switch", "-q", "-c", "feat/calm-otter")
        warn, out = self._doctor(cfg)
        self.assertEqual(warn, 1)
        self.assertIn("feat/calm-otter", out)
        self.assertIn("switch main", out)

    def test_a_detached_head_is_named(self):
        repo, cfg = self._install()
        self._git(repo, "switch", "-q", "--detach")
        warn, out = self._doctor(cfg)
        self.assertEqual(warn, 1)
        self.assertIn("detached", out)

    def test_uncommitted_edits_are_live_too(self):
        repo, cfg = self._install()
        with open(os.path.join(repo, "python", "tab_bar.py"), "a") as f:
            f.write("# half-edited\n")
        warn, out = self._doctor(cfg)
        self.assertEqual(warn, 1)
        self.assertIn("uncommitted", out)

    def test_a_tag_named_main_does_not_rename_the_branch(self):
        repo, cfg = self._install()
        self._git(repo, "tag", "main")
        self.assertEqual(self._doctor(cfg)[0], 0)

    def test_a_linked_worktree_is_told_to_upgrade_from_the_main_checkout(self):
        repo, cfg = self._install()
        wt = os.path.join(os.path.dirname(repo), "wt")
        self._git(repo, "worktree", "add", "-q", "-b", "feat/calm-otter", wt)
        os.unlink(os.path.join(cfg, "tab_bar.py"))
        os.symlink(os.path.join(wt, "python", "tab_bar.py"), os.path.join(cfg, "tab_bar.py"))
        warn, out = self._doctor(cfg)
        self.assertEqual(warn, 1)
        self.assertIn("worktree", out)
        self.assertIn(os.path.realpath(repo), out)                  # where to run `kittymux upgrade` from
        self.assertNotIn("switch main", out)                         # git refuses: main is checked out in the main checkout

    def test_a_path_with_a_space_is_quoted_in_the_hint(self):
        repo, cfg = self._install(self._root("my kitty"))
        self._git(repo, "switch", "-q", "-c", "feat/calm-otter")
        self.assertIn(shlex.quote(os.path.realpath(repo)), self._doctor(cfg)[1])

    def test_a_copy_inside_some_other_repository_says_nothing(self):
        root = self._root()
        self._git(root, "init", "-q", "-b", "master")                 # e.g. a dotfiles repository holding a plain copy
        repo, cfg = self._install(root, git=False)
        self.assertEqual(self._doctor(cfg), (0, ""))

    def test_a_failed_status_is_not_reported_as_clean(self):
        repo, cfg = self._install()
        real = self.m._git_live

        def flaky(r, *args):
            return (1, "") if args[:1] == ("status",) else real(r, *args)
        with patch.object(self.m, "_git_live", side_effect=flaky):
            warn, out = self._doctor(cfg)
        self.assertNotIn("on main", out)

    def test_not_a_git_checkout_says_nothing(self):
        repo, cfg = self._install(git=False)
        self.assertEqual(self._doctor(cfg), (0, ""))

    def test_no_linked_bar_says_nothing(self):
        root = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, root, True)
        self.assertIsNone(self.m.live_checkout(root))
        self.assertEqual(self._doctor(root), (0, ""))


class MuxAskTests(unittest.TestCase):
    """bin/mux-ask: a PermissionRequest hook answered by a desktop shell (asks/<pane>.answer)."""
    BIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "mux-ask")

    def run_ask(self, payload, env_extra, answer=None, wait="3", focused_pid=999, heartbeat=True, hypr=True):
        """bin/mux-ask, run from a temp bin beside a stub mux-status and a stub hyprctl: it must never reach a real kitty (the
        real mux-status writes to the terminal or to KITTY_LISTEN_ON) nor depend on the compositor running the tests."""
        import shutil, tempfile, threading, time
        with tempfile.TemporaryDirectory() as root:
            bindir, state = os.path.join(root, "bin"), os.path.join(root, "state")
            os.makedirs(bindir)
            shutil.copy(self.BIN, os.path.join(bindir, "mux-ask"))
            calls = os.path.join(root, "mux-status.calls")
            for name, body in (("mux-status", f'printf "%s\\n" "$*" >> {shlex.quote(calls)}\n'),
                               ("hyprctl", f'printf \'{{"pid": %s}}\\n\' "$(cat {shlex.quote(os.path.join(root, "focused"))} 2>/dev/null || echo 0)"\n')):
                with open(os.path.join(bindir, name), "w") as f:
                    f.write("#!/usr/bin/env bash\n" + body)
                os.chmod(os.path.join(bindir, name), 0o755)
            with open(os.path.join(root, "focused"), "w") as f:
                f.write(str(focused_pid))
            env = {k: v for k, v in os.environ.items()
                   if k not in ("KITTY_WINDOW_ID", "KITTY_PID", "KITTY_LISTEN_ON", "KITTYMUX_STATE", "XDG_STATE_HOME")}
            env.update({"KITTYMUX_STATE": state, "MUX_ASK_WAIT": wait, "PATH": bindir + ":/usr/bin:/bin"}, **env_extra)
            asks = os.path.join(state, "asks")
            if heartbeat:
                os.makedirs(asks)
                beat = os.path.join(asks, ".answerer")
                open(beat, "w").close()
                if heartbeat == "stale":
                    os.utime(beat, (1, 1))
            if not hypr:
                os.unlink(os.path.join(bindir, "hyprctl"))
                for tool in "bash dirname readlink jq timeout head stat date mkdir chmod od tr mv grep rm sleep".split():
                    os.symlink(shutil.which(tool), os.path.join(bindir, tool))
                env["PATH"] = bindir
            self.asks_root = root

            def answer_it():
                for _ in range(50):
                    reqs = [f for f in os.listdir(asks)] if os.path.isdir(asks) else []
                    reqs = [f for f in reqs if f.endswith(".json")]
                    if reqs:
                        with open(os.path.join(asks, reqs[0])) as f:
                            req = json.load(f)
                        if callable(answer) and getattr(answer, "focus_after", False):
                            with open(os.path.join(root, "focused"), "w") as f:
                                f.write(env_extra.get("KITTY_PID", "0"))
                            return
                        with open(os.path.join(asks, reqs[0][:-5] + ".answer"), "w") as f:
                            f.write(answer(req) if callable(answer) else f"{answer} {req['id']}")
                        return
                    time.sleep(0.05)
            t = threading.Thread(target=answer_it)
            if answer:
                t.start()
            r = subprocess.run([os.path.join(bindir, "mux-ask"), "claude"], input=json.dumps(payload), capture_output=True,
                               text=True, env=env, timeout=20, start_new_session=True)
            if answer:
                t.join()
            left = sorted(set(os.listdir(asks)) - {".answerer"}) if os.path.isdir(asks) else []
            self.status_calls = []
            if os.path.exists(calls):
                with open(calls) as handle:
                    self.status_calls = handle.read().splitlines()
            return r, left

    def test_missing_or_stale_answerer_and_unknown_focus_pass_through(self):
        import time
        for opts in (dict(heartbeat=False), dict(heartbeat="stale"), dict(hypr=False), dict(focused_pid=0)):
            start = time.monotonic()
            r, left = self.run_ask({"tool_name": "Bash", "tool_input": {"command": "ls"}},
                                   {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}, wait="4", **opts)
            self.assertEqual((r.returncode, r.stdout, left, self.status_calls), (0, "", [], []), opts)
            self.assertLess(time.monotonic() - start, 2)

    def test_outside_kitty_says_nothing(self):
        r, _ = self.run_ask({"tool_name": "Bash", "tool_input": {"command": "ls"}}, {})
        self.assertEqual((r.returncode, r.stdout), (0, ""))

    def test_allow_and_deny_come_back_as_the_decision(self):
        for choice in ("allow", "deny"):
            r, left = self.run_ask({"tool_name": "Bash", "tool_input": {"command": "rm -rf node_modules"}},
                                   {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}, answer=choice)
            self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["decision"]["behavior"], choice)
            self.assertEqual(left, [])                     # request and answer cleaned up

    def test_an_answer_without_this_requests_id_is_ignored(self):
        for stale, kept in (("allow", []), ("allowx", []), ("allow 0123456789abcdef", ["w1.7.answer"])):
            # a malformed answer is dropped; one naming another id is left for that request (the next one clears it)
            r, left = self.run_ask({"tool_name": "Bash", "tool_input": {"command": "ls"}},
                                   {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}, answer=lambda req, s=stale: s, wait="2")
            self.assertEqual((r.returncode, r.stdout, left), (0, "", kept), stale)        # wait 2: whole seconds, at least one of looking

    def test_it_never_reaches_a_real_kitty_or_the_compositor(self):
        r, _ = self.run_ask({"tool_name": "Bash", "tool_input": {"command": "ls"}}, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"},
                            answer="allow")
        self.assertEqual(self.status_calls, ["--msg Allow? Run: ls waiting", "working"])      # the stub, not the real mux-status

    def test_the_focused_kitty_shows_its_own_prompt_at_once_and_when_you_come_back(self):
        r, left = self.run_ask({"tool_name": "Bash", "tool_input": {"command": "ls"}}, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "4242"},
                               focused_pid=4242)
        self.assertEqual((r.stdout, left, self.status_calls), ("", [], []))
        import time

        def come_back(req):
            return ""
        come_back.focus_after = True
        t0 = time.monotonic()
        r, left = self.run_ask({"tool_name": "Bash", "tool_input": {"command": "ls"}}, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "4242"},
                               answer=come_back, wait="10")
        self.assertEqual((r.stdout, left), ("", []))
        self.assertLess(time.monotonic() - t0, 5, "coming back to the pane must release the hook, not wait out MUX_ASK_WAIT")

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
                     {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}, answer=lambda req: (seen.update(req), "deny " + req["id"])[1])
        self.assertEqual(seen.get("what"), "NotebookEdit: /tmp/calm-otter.ipynb")

    def test_the_request_names_the_command_and_a_random_id(self):
        seen = {}

        def grab(req):
            seen.update(req)
            return "deny " + req["id"]
        self.run_ask({"tool_name": "Bash", "tool_input": {"command": "ls -la"}}, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}, answer=grab)
        self.assertEqual(seen["what"], "Run: ls -la")
        self.assertRegex(seen["id"], r"^[0-9a-f]{16}$")

    def test_what_cannot_be_read_whole_is_not_offered(self):
        for cmd in ("echo " + "x" * 300, "echo a\necho b"):
            r, left = self.run_ask({"tool_name": "Bash", "tool_input": {"command": cmd}}, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"})
            self.assertEqual((r.stdout, left), ("", []))

    def test_no_answer_falls_back_to_the_agents_prompt(self):
        r, left = self.run_ask({"tool_name": "Edit", "tool_input": {"file_path": "/tmp/x"}}, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}, wait="1")
        self.assertEqual((r.returncode, r.stdout, left), (0, "", []))
