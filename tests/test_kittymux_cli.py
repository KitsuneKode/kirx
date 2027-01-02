import kmx_tmp  # noqa: F401  (temp dirs made here are removed at exit)
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock
from unittest.mock import patch

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "python"))
from kirx_cli import agentfile, demo, dispatch, hooks, panes, uninstall  # noqa: E402


class PurgeGuardTests(unittest.TestCase):
    """`uninstall --purge` deletes $KITTYMUX_STATE: a mistyped value must never take your home directory with it."""

    @classmethod
    def setUpClass(cls):
        cls.m = uninstall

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
        cls.m = panes

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"KITTYMUX_STATE": self.tmp.name})
        self.env.start()
        self.patches = [mock.patch.object(self.m, "_focused_socket", lambda: None),
                        mock.patch.object(self.m, "_run", lambda *a, **k: (1, ""))]
        for p in self.patches:
            p.start()
        self.flag = os.path.join(self.tmp.name, "dim-inactive")

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.env.stop()
        self.tmp.cleanup()

    def test_uninstall_plan_removes_only_our_path_link(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            home, cfg, fonts, binp = (os.path.join(d, n) for n in ("home", "cfg", "fonts", "bin"))
            os.makedirs(os.path.join(home, "bin")), os.makedirs(cfg), os.makedirs(fonts), os.makedirs(binp)
            for name in ("kittymux", "kirx", "kirx-mcp"):
                cmd = os.path.join(binp, name)
                target = os.path.join(home, "bin", name)
                open(target, "w").close()
                os.symlink(target, cmd)
                self.assertIn(cmd, uninstall.plan_uninstall(cfg, home, fonts, binp)["links"])
                os.unlink(cmd)
                open(cmd, "w").close()
                self.assertNotIn(cmd, uninstall.plan_uninstall(cfg, home, fonts, binp)["links"])
                os.unlink(cmd)
                os.symlink("/usr/bin/true", cmd)
                self.assertNotIn(cmd, uninstall.plan_uninstall(cfg, home, fonts, binp)["links"])

    def test_screenshot_needs_a_kitty_and_valid_options(self):
        with mock.patch("sys.stderr"):
            self.assertEqual(self.m.screenshot(["--bogus"]), 2)
            self.assertEqual(self.m.screenshot([]), 1)               # no socket


class DemoSessionTests(unittest.TestCase):
    """`kittymux demo`'s panes, as a recording sees them."""
    @classmethod
    def setUpClass(cls):
        cls.m = demo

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
        cls.m = hooks

    def setUp(self):
        self.cfg = tempfile.mkdtemp()
        p = patch.dict(os.environ, {"XDG_CONFIG_HOME": self.cfg})
        p.start()
        self.addCleanup(p.stop)
        self.path = os.path.join(self.cfg, "opencode", "plugins", "kittymux-agent-state.js")

    def test_install_renders_the_plugin_and_remove_takes_only_ours(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.m.hooks(["--opencode", "--install"]), 0)
        text = open(self.path, encoding="utf-8").read()
        self.assertNotIn("@KITTYMUX_HOME@", text)
        self.assertIn(os.path.join(self.m.HOME_DIR, "bin", "mux-status"), text)
        for event, state in (("permission.asked", "waiting"), ("question.asked", "waiting"), ("session.idle", "done")):
            self.assertIn(event, text)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(self.m.hooks(["--opencode", "--install"]), 0)          # idempotent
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
        src = os.path.join(self.m.HOME_DIR, "integrations", "opencode", "kittymux-agent-state.js")
        r = subprocess.run(["node", "--check", src], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_how_a_turn_ended(self):
        """A stand-in mux-status writes down what the plugin reports for one event list each."""
        def error(name, sid="ses_1"):
            return {"type": "session.error", "properties": {**({"sessionID": sid} if sid else {}), "error": {"name": name, "data": {"message": "key rejected"}}}}
        idle = {"type": "session.idle", "properties": {"sessionID": "ses_1"}}
        def status(what, sid="ses_1"):
            return {"type": "session.status", "properties": {"sessionID": sid, "status": {"type": what}}}
        busy, done = status("busy"), [status("idle"), idle]
        child = {"type": "session.created", "properties": {"info": {"id": "ses_2", "parentID": "ses_1"}}}
        failed = ["working", "--msg key rejected error"]
        for name, events, want in (
                ("a failure, then idle", [error("ProviderAuthError"), idle], failed),
                ("a failure without a session id", [error("APIError", None), idle], failed),
                ("your abort", [error("MessageAbortedError"), *done], ["working", "idle"]),
                ("a full context it compacted", [busy, error("ContextOverflowError"), busy, busy, *done], [*failed, "working", "done"]),
                ("a failure while a child works", [child, error("APIError"), status("busy", "ses_2"), *done], failed),
                ("a child that failed", [child, error("APIError", "ses_2"), idle], ["working", "done"]),
                ("a plain end", [idle], ["working", "done"])):
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                stub, log, plugin = (os.path.join(tmp, n) for n in ("mux-status", "log", "plugin.mjs"))
                with open(stub, "w") as f:
                    f.write(f'#!/bin/sh\necho "$@" >> {shlex.quote(log)}\n')
                os.chmod(stub, 0o700)
                with open(os.path.join(self.m.HOME_DIR, "integrations/opencode/kittymux-agent-state.js")) as src, open(plugin, "w") as f:
                    f.write(src.read().replace("@KITTYMUX_HOME@/bin/mux-status", stub))
                script = ("const [plugin, events] = process.argv.slice(1); const wait = () => new Promise(r => setTimeout(r, 60));"
                          "const h = await (await import(plugin)).KittymuxAgentStatePlugin();"
                          "await h['chat.message']({sessionID: 'ses_1'}); await wait();"
                          "for (const event of JSON.parse(events)) { await h.event({event}); await wait(); }")
                subprocess.run(["node", "--input-type=module", "-e", script, plugin, json.dumps(events)], check=True, timeout=20,
                               env=dict(os.environ, KITTY_WINDOW_ID="1"))
                with open(log) as f:
                    self.assertEqual(f.read().splitlines(), want)


class HooksTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = hooks

    def setUp(self):                                      # never this machine's agents or state
        self.home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.home, True)
        env = mock.patch.dict(os.environ, {"HOME": self.home, "KITTYMUX_STATE": self.home + "/state", "CLAUDE_CONFIG_DIR": "", "CODEX_HOME": ""})
        env.start()
        self.addCleanup(env.stop)
        os.mkdir(self.home + "/state", 0o700)

    def test_adds_every_event_to_empty(self):
        merged, added = self.m.merge_hooks({})
        self.assertEqual(sorted(added), ["Notification", "PostToolUse", "SessionEnd", "SessionStart", "Stop", "UserPromptSubmit"])
        self.assertNotIn("PermissionRequest", merged["hooks"])     # opt-in: the agent waits for it before its own prompt
        merged, added = self.m.merge_hooks({}, ask=True)
        self.assertIn("PermissionRequest", added)
        ask = merged["hooks"]["PermissionRequest"][0]["hooks"][0]
        self.assertTrue(ask["command"].endswith("bin/mux-ask claude 570"))
        self.assertGreater(ask["timeout"], 570)       # longer than mux-ask's own wait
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
        self.assertEqual(sorted(gone), ["Notification", "PermissionRequest", "PostToolUse", "SessionEnd", "SessionStart", "Stop", "UserPromptSubmit"])
        self.assertEqual(pruned, cur)

    def other_kirx(self):
        """Another copy of kirX, where an earlier install could be."""
        for name in ("bin/kittymux", "python/kittymux_state.py"):
            os.makedirs(os.path.dirname(f"{self.home}/old/{name}"), exist_ok=True)
            open(f"{self.home}/old/{name}", "w").close()
        return self.home + "/old"

    def test_a_hook_of_yours_with_our_programs_name_is_neither_replaced_nor_removed(self):
        ours = os.path.join(self.m.HOME_DIR, "bin")
        for command in ("/usr/local/bin/tmux-ask claude", "/home/me/bin/mux-ask claude", "/home/me/bin/mux-ask --mine", "mux-ask claude", f"{ours}/mux-ask claude 570 | tee /tmp/log"):
            mine = {"hooks": {"PermissionRequest": [{"hooks": [{"command": command, "timeout": 9}]}], "Stop": [{"hooks": [{"command": "/home/me/bin/mux-status done"}]}]}}
            merged, _ = self.m.merge_hooks(mine, ask=True)
            self.assertIn(mine["hooks"]["PermissionRequest"][0], merged["hooks"]["PermissionRequest"], command)
            self.assertEqual(len(merged["hooks"]["PermissionRequest"]), 1 if ours in command else 2)          # around ours: it runs already
            self.assertEqual(len(merged["hooks"]["Stop"]), 2)
            self.assertEqual(self.m.remove_hooks(merged), (mine, [e for e in merged["hooks"] if merged["hooks"][e] != mine["hooks"].get(e)]))
            self.assertEqual(self.m.remove_hooks(mine), (mine, []))

    def test_codex_remove_keeps_manual_status(self):
        cur = {"hooks": {"Stop": [{"hooks": [{"command": self.other_kirx() + "/bin/mux-status done"}]}]}}      # added by hand
        merged, _ = self.m.merge_hooks(cur, "codex", status=False, ask=True)
        pruned, gone = self.m.remove_hooks(merged, ("mux-ask", "mux-context"))
        self.assertEqual((pruned, gone), (cur, ["SessionStart", "PermissionRequest"]))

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

    def test_devin_installs_only_the_blocking_permission_hook(self):
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, HOME=d):
            path = Path(d, ".config/devin/config.json")
            self.assertEqual(self.m.hooks(["--devin", "--install"]), 0)
            self.assertEqual(self.m.hooks(["--devin", "--install"]), 0)
            settings = json.loads(path.read_text())
            self.assertEqual(set(settings["hooks"]), {"PermissionRequest"})
            group, = settings["hooks"]["PermissionRequest"]
            self.assertTrue(group["hooks"][0]["command"].endswith("mux-ask devin 570"))
            self.assertEqual(self.m.hooks(["--devin", "--remove"]), 0)
            self.assertFalse(path.exists())                       # there was none before

    # every form: (the file, whether hooks can be added to it)
    FORMS = {"two spaces": (b'{\n  "model": "opus"\n}\n', True), "four spaces, no last newline": (b'{\n    "model": "opus"\n}', True), "tabs": (b'{\n\t"model": "opus"\n}\n', True),
             "windows lines": (b'{\r\n  "a": 1\r\n}\r\n', True), "other letters": ('{\n  "env": {"A": "\u00e9"}\n}\n'.encode(), True), "one line": (b'{"model":"opus"}', True),
             "null": (b'{"hooks":null}\n', True), "an empty list": (b'{"hooks":[]}\n', True), "an empty event": (b'{"hooks":{"PermissionRequest":[]}}\n', True),
             "a null event": (b'{"hooks":{"Stop":null}}\n', True), "someone else's hook": (b'{"hooks":{"PermissionRequest":[{"hooks":[{"type":"command","command":"mine"}]}]}}', True),
             "an empty file": (b"", False), "cut off": (b'{"a":', False), "comments": (b'{\n  // mine\n  "a": 1\n}\n', False), "a list": (b"[]\n", False), "zero": (b'{"hooks":0}', False),
             "a list of hooks": (b'{"hooks":["x"]}\n', False), "an event that is an object": (b'{"hooks":{"PermissionRequest":{}}}\n', False), "a group that is a word": (b'{"hooks":{"PermissionRequest":["x"]}}\n', False),
             "a byte order mark": (b'\xef\xbb\xbf{"a":1}\n', False), "not UTF-8": (b'{"a":"\xff"}\n', False)}

    def quiet(self, *argv):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            return self.m.hooks(list(argv)), out.getvalue() + err.getvalue()

    def test_every_form_of_settings_is_added_to_and_given_back_to_the_byte_or_left_alone(self):
        from pathlib import Path
        for flags in (["--ask"], ["--codex"]):
            for name, (raw, can) in self.FORMS.items():
                with self.subTest(name, flags=flags), tempfile.TemporaryDirectory() as d:
                    path = Path(d, "settings.json")
                    path.write_bytes(raw)
                    rc, said = self.quiet(*flags, "--settings", str(path), "--install")
                    self.assertEqual((rc, path.read_bytes() != raw), (0, True) if can else (1, False), said)
                    self.assertEqual("mux-ask" in path.read_text(errors="replace"), can)
                    if can:
                        self.assertEqual(path.read_text().endswith("\n"), raw.endswith(b"\n"))
                        self.assertEqual(self.quiet(*flags, "--settings", str(path), "--remove")[0], 0)
                    self.assertEqual(path.read_bytes(), raw)

    def test_a_file_we_made_goes_and_one_with_other_changes_since_keeps_them(self):
        path = self.home + "/made.json"
        self.assertEqual(self.quiet("--settings", path, "--install")[0], 0)
        self.assertEqual(self.quiet("--ask", "--settings", path, "--install")[0], 0)          # a second step leaves a backup of our own file
        self.assertEqual(self.quiet("--settings", path, "--remove")[0], 0)
        self.assertFalse(os.path.exists(path))
        with open(path, "w") as f:
            f.write('{\n    "a": 1\n}\n')
        self.quiet("--settings", path, "--install")
        with open(path) as f:
            now = json.load(f)
        now["theme"] = "dark"                                                                   # the agent's own change after we came
        with open(path, "w") as f:
            json.dump(now, f, indent=4)
        self.quiet("--settings", path, "--remove")
        with open(path) as f:
            self.assertEqual(f.read(), '{\n    "a": 1,\n    "theme": "dark"\n}')

    def test_a_change_the_agent_makes_meanwhile_is_kept(self):
        from kirx_cli import agentfile
        path = self.home + "/settings.json"
        for argv, other in ((["--ask", "--install"], '{"a": 1, "added": true}'), (["--remove"], None)):
            if other is None:
                with open(path) as f:
                    other = json.dumps(dict(json.load(f), added_again=True))
            else:
                with open(path, "w") as f:
                    f.write('{"a": 1}')
            real, calls = agentfile._dump, []

            def dump(data, like, other=other):
                calls.append(1)
                if len(calls) == 1:
                    with open(path, "w") as f:
                        f.write(other)
                return real(data, like)
            with mock.patch.object(agentfile, "_dump", dump), mock.patch.object(agentfile, "_original", return_value=None):
                self.assertEqual(self.quiet(*argv, "--settings", path)[0], 0)
            with open(path) as f:
                now = json.load(f)
            self.assertTrue(now["added"])
            self.assertEqual("mux-ask" in json.dumps(now), "--install" in argv)
        self.assertTrue(now["added_again"])

    def test_a_file_that_is_written_all_the_time_is_left_alone(self):
        from kirx_cli import agentfile
        path, n = self.home + "/settings.json", [0]
        with open(path, "w") as f:
            f.write("{}")

        def read(name, real=agentfile._read):
            n[0] += 1
            with open(path, "w") as f:
                f.write('{"n": %d}' % n[0])
            return real(name)
        with mock.patch.object(agentfile, "_read", read):
            rc, said = self.quiet("--settings", path, "--install")
        self.assertEqual((rc, "writing it" in said), (1, True))
        with open(path) as f:
            self.assertNotIn("mux-status", f.read())
        self.assertEqual([x for x in os.listdir(self.home) if x != "state"], ["settings.json"])

    def test_existing_temporary_symlink_cannot_redirect_hook_settings(self):
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, "settings.json")
            victim = Path(d, "unrelated")
            victim.write_text("original")
            Path(str(path) + ".tmp-kittymux").symlink_to(victim)
            self.assertEqual(self.m.hooks(["--install", "--settings", str(path)]), 0)
            self.assertEqual(victim.read_text(), "original")
            self.assertFalse(path.is_symlink())

    def test_codex_gets_context_and_ask(self):
        merged, added = self.m.merge_hooks({"hooks": {"SessionStart": [{"hooks": [{"command": "x"}]}]}}, "codex", status=False, ask=True)
        self.assertEqual(added, ["SessionStart", "PermissionRequest"])
        self.assertTrue(merged["hooks"]["PermissionRequest"][0]["hooks"][0]["command"].endswith("bin/mux-ask codex 570"))
        self.assertEqual(merged["hooks"]["SessionStart"][:1], [{"hooks": [{"command": "x"}]}])
        again, added2 = self.m.merge_hooks(merged, "codex", status=False, ask=True)
        self.assertEqual((again, added2), (merged, []))

    def test_asking_again_brings_an_older_permission_hook_up_to_date_and_leaves_others(self):
        old = {"hooks": {"PermissionRequest": [{"matcher": "Bash", "hooks": [{"type": "command", "command": self.other_kirx() + "/bin/mux-ask claude", "timeout": 60}, {"command": "echo mine"}]}]}}
        merged, added = self.m.merge_hooks(old, status=False, ask=True, context=False)
        group, = merged["hooks"]["PermissionRequest"]
        self.assertEqual((added, group["matcher"], group["hooks"][1]), (["PermissionRequest"], "Bash", {"command": "echo mine"}))
        self.assertEqual((group["hooks"][0]["timeout"], group["hooks"][0]["command"].split()[1:]), (600, ["claude", "570"]))

    def test_a_linked_settings_file_stays_a_link_and_the_file_it_names_changes(self):
        real, link = self.home + "/dotfiles.json", self.home + "/settings.json"
        with open(real, "w") as f:
            f.write('{"theme": "dark"}')
        os.symlink(real, link)
        self.assertEqual(self.m.hooks(["--install", "--ask", "--settings", link]), 0)
        self.assertTrue(os.path.islink(link))
        with open(real) as f:
            self.assertIn("PermissionRequest", json.load(f)["hooks"])

    def test_a_change_made_just_before_the_replace_is_never_lost(self):
        """The agent writes its settings between our last look and our replace: its words win, and ours are added to them."""
        path, late = self.home + "/settings.json", []
        for undo in (False, True):
            for swap in (agentfile._exchange, lambda a, b: False):                       # the second: a disk that cannot, where the words could be lost
                with open(path, "w") as f:
                    f.write('{"theme": "dark"}')
                if undo:
                    self.m._install_ask("claude", path)
                late.clear()

                def write(*names):
                    if not late and path in names:
                        late.append(1)
                        with open(path) as f:
                            now = json.load(f)
                        with open(path + ".agent", "w") as f:
                            json.dump({**now, "theme": "light"}, f)
                        real(path + ".agent", path)
                real = os.replace
                if swap is agentfile._exchange:
                    with mock.patch.object(agentfile, "_exchange", lambda a, b: (write(a, b), swap(a, b))[1]), mock.patch.object(os, "replace", lambda a, b, **k: (write(a, b), real(a, b, **k))[1]):
                        agentfile.edit(path, self.m.remove_hooks if undo else lambda s: self.m.merge_hooks(s, status=False, ask=True), undo=undo)
                    self.assertTrue(late)
                    with open(path) as f:
                        now = json.load(f)
                    self.assertEqual((now["theme"], "hooks" in now), ("light", not undo))
                else:
                    with open(path) as f:
                        before, backups = f.read(), sorted(os.listdir(self.home))
                    with mock.patch.object(agentfile, "_exchange", swap), self.assertRaises(agentfile.Unchanged):
                        agentfile.edit(path, self.m.remove_hooks if undo else lambda s: self.m.merge_hooks(s, status=False, ask=True), undo=undo)
                    with open(path) as f:
                        self.assertEqual((f.read(), sorted(os.listdir(self.home))), (before, backups))
                self.assertEqual([n for n in os.listdir(self.home) if n.startswith(".settings-")], [])
                for name in os.listdir(self.home):
                    if ".bak-" in name:
                        os.unlink(os.path.join(self.home, name))

    def test_the_newest_of_several_writes_in_a_row_wins_and_none_is_dropped_unseen(self):
        """The agent replaces its file before every one of our swaps, `n` times: whatever `n`, what it wrote last is what ours is added to."""
        path, swap = self.home + "/settings.json", agentfile._exchange
        for n in range(1, 7):
            with open(path, "w") as f:
                f.write('{"n": 0}')
            left = list(range(1, n + 1))

            def between(a, b):
                if left:
                    with open(path + ".agent", "w") as f:
                        json.dump({"n": left.pop(0)}, f)
                    os.replace(path + ".agent", path)
                return swap(a, b)
            with mock.patch.object(agentfile, "_exchange", between):
                agentfile.edit(path, lambda s: self.m.merge_hooks(s, status=False, ask=True))
            with open(path) as f:
                now = json.load(f)
            self.assertEqual((now["n"], "hooks" in now, left), (n, True, []))
            self.assertEqual([x for x in os.listdir(self.home) if x.startswith(".settings-")], [])

    def test_where_files_cannot_be_swapped_the_lines_to_add_are_shown(self):
        import contextlib
        path = self.home + "/settings.json"
        with open(path, "w") as f:
            f.write('{"theme": "dark"}')
        plan = self.m.ask_plan("claude", path)
        for argv, rc in ((["--install", "--ask", "--settings", path], 1), (["--for", "w1.2", "--install"], 5), (["--for", "w1.2", "--install", "--json"], 5), (["--remove", "--settings", path], 0)):
            out = io.StringIO()
            with mock.patch.object(agentfile, "_exchange", lambda a, b: False), mock.patch.object(self.m, "_pane_plan", lambda key: dict(plan)), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                self.assertEqual(self.m.hooks(argv), rc, out.getvalue())
            if rc:
                text = json.loads(out.getvalue().splitlines()[-1])["lines"] if "--json" in argv else out.getvalue()
                self.assertIn("mux-ask claude 570", text)
                self.assertEqual(json.loads(text[text.index("{"):])["hooks"]["PermissionRequest"], [self.m.ask_group("claude")])
            with open(path) as f:
                self.assertEqual(f.read(), '{"theme": "dark"}')
        self.assertTrue(os.path.isdir(os.path.join(self.m.kittymux_layout.state_dir(), "asks")))          # the lines work from the moment they are in

    def test_a_yes_holds_for_the_file_and_the_bytes_it_was_given_for(self):
        for name in ("one", "two"):
            with open(f"{self.home}/{name}.json", "w") as f:
                f.write("{}")
        link = self.home + "/settings.json"
        os.symlink(self.home + "/one.json", link)
        plan = self.m.ask_plan("claude", link)
        seen = (plan["file"], plan["was"])
        os.unlink(link)
        os.symlink(self.home + "/two.json", link)                                # the same words, in another file
        with self.assertRaises(agentfile.Unchanged):
            self.m._install_ask("claude", link, seen)
        os.unlink(link)
        os.symlink(self.home + "/one.json", link)
        with open(self.home + "/one.json", "w") as f:
            f.write('{"theme": "dark"}')                                          # the same file, other words
        with self.assertRaises(agentfile.Unchanged):
            self.m._install_ask("claude", link, seen)
        for name, text in (("one", '{"theme": "dark"}'), ("two", "{}")):
            with open(f"{self.home}/{name}.json") as f:
                self.assertEqual(f.read(), text)
        plan = self.m.ask_plan("claude", link)
        self.assertEqual(self.m._install_ask("claude", link, (plan["file"], plan["was"]))[1], ["PermissionRequest"])

    def test_a_read_only_file_or_folder_is_not_changed(self):
        os.mkdir(self.home + "/shut")
        for path, lock in ((self.home + "/settings.json", self.home + "/settings.json"), (self.home + "/shut/settings.json", self.home + "/shut")):
            with open(path, "w") as f:
                f.write("{}")
            os.chmod(lock, os.stat(lock).st_mode & 0o555)
            plan = self.m.ask_plan("claude", path)
            self.assertEqual((plan["state"], plan["why"]), ("blocked", "it is read-only"))
            with self.assertRaises(agentfile.Unchanged):
                self.m._install_ask("claude", path)
            with open(path) as f:
                self.assertEqual(f.read(), "{}")
            os.chmod(lock, 0o700)

    def pane(self, *argv, config="", agent="claude", before=()):
        """`kirx hooks --for w<pid>.7 …` with an agent in that pane whose own environment names its config folder."""
        import io
        from contextlib import redirect_stderr, redirect_stdout
        from kirx_cli import sockets
        child = subprocess.Popen(["sleep", "60"], env={"HOME": self.home, **({"CLAUDE_CONFIG_DIR": config} if config else {})})
        self.addCleanup(lambda: (child.kill(), child.wait()))
        for _ in range(100):                              # until exec: before it /proc shows this process's environment
            with open(f"/proc/{child.pid}/comm") as f:
                if f.read().strip() == "sleep":
                    break
            time.sleep(0.01)
        with open(self.home + "/state/agents.json", "w") as f:
            json.dump({"agents": [{"key": "w4242.7", "agent": agent, "state": "waiting", "published_at": time.time()}]}, f)
        listing = [{"tabs": [{"windows": [{"id": 7, "foreground_processes": [*before, {"pid": child.pid, "cmdline": [agent]}]}]}]}]
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sockets, "_inbox_socket", return_value="unix:/nonexistent"), mock.patch.object(sockets, "_ls", return_value=listing), \
             redirect_stdout(out), redirect_stderr(err):
            rc = self.m.hooks(["--for", "w4242.7", *argv])
        return rc, out.getvalue(), err.getvalue()

    def test_answers_for_one_pane_change_nothing_until_asked_then_that_agents_own_file(self):
        config = self.home + "/work-claude"
        os.mkdir(config)
        path = config + "/settings.json"
        with open(path, "w") as f:
            f.write('{"theme": "dark"}')
        rc, out, _ = self.pane("--json", config=config)
        plan = json.loads(out)
        self.assertEqual((rc, plan["state"], plan["path"], plan["exists"], plan["declined"]), (0, "off", path, True, False))
        self.assertIn("No restart", plan["starts"])
        with open(path) as f:
            self.assertEqual(f.read(), '{"theme": "dark"}')
        rc, out, _ = self.pane("--install", "--json", config=config)
        done = json.loads(out)
        with open(path) as f:
            now = json.load(f)
        self.assertEqual((rc, done["state"], done["changed"], list(now["hooks"]), now["theme"]), (0, "on", True, ["PermissionRequest"], "dark"))
        with open(done["backup"]) as f:
            self.assertEqual(f.read(), '{"theme": "dark"}')
        self.assertTrue(os.path.isdir(self.home + "/state/asks"))           # so the sidebar starts saying which pane you look at
        self.assertFalse(os.path.exists(self.home + "/.claude"))            # not the default account

    def test_the_file_comes_from_the_agents_own_process_not_from_a_shell_around_it(self):
        config = self.home + "/work-claude"
        shell = {"pid": os.getpid(), "cmdline": ["sh", "-c", "run it"]}
        self.assertEqual(json.loads(self.pane("--json", config=config, before=[shell])[1])["path"], config + "/settings.json")
        unreadable = {"pid": 2 ** 22 + 7, "cmdline": ["claude"]}                     # the agent ended: nobody else's environment stands in for it
        self.assertEqual(self.pane("--json", config=config, before=[unreadable])[0], 1)

    def test_a_missing_value_is_a_usage_error_and_nothing_is_looked_up(self):
        for argv in (["--for"], ["--for", "--install"], ["--for", "w4242.7", "--install", "--seen"], ["--for", "w4242.7", "--install", "--seen", "new"],
                     ["--for", "w4242.7", "--seen", "new", "--install"]):
            with mock.patch.object(self.m, "_pane_plan", side_effect=AssertionError(argv)), redirect_stderr(io.StringIO()) as err:
                self.assertEqual(dispatch.main(["hooks", *argv]), 2, argv)
            self.assertIn("needs a value", err.getvalue())

    def test_a_no_is_remembered_per_file_until_you_turn_it_on(self):
        self.assertEqual(self.pane("--no")[0], 0)
        self.assertTrue(json.loads(self.pane("--json")[1])["declined"])
        self.assertFalse(os.path.exists(self.home + "/.claude/settings.json"))
        self.assertEqual(self.pane("--install")[0], 0)
        self.assertEqual(self.m.declined(), [])

    def test_a_file_that_cannot_be_merged_is_named_and_left_alone(self):
        os.mkdir(self.home + "/.claude")
        path = self.home + "/.claude/settings.json"
        for text, why in (("{// mine\n}", "plain JSON"), ('{"disableAllHooks": true}', "switched off"), ('{"hooks": ["x"]}', "not in a form")):
            with open(path, "w") as f:
                f.write(text)
            rc, _out, err = self.pane("--install")
            self.assertEqual(rc, 1)
            self.assertIn(why, err)
            with open(path) as f:
                self.assertEqual(f.read(), text)

    def test_an_agent_without_such_a_hook_is_not_offered_one(self):
        self.assertEqual(self.pane("--json", agent="opencode")[0], 1)

    def test_remove_from_empty_or_foreign_is_noop(self):
        for cur in ({}, {"hooks": {}}, {"hooks": {"Stop": [{"hooks": [{"command": "echo x"}]}]}}, {"hooks": "junk"}):
            pruned, gone = self.m.remove_hooks(cur)
            self.assertEqual(gone, [])
            self.assertEqual(pruned, cur)

    def test_remove_keeps_a_group_that_mixes_ours_and_theirs(self):
        cur = {"hooks": {"Stop": [{"matcher": "x", "hooks": [{"command": self.other_kirx() + "/bin/mux-status done"},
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


class UninstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = uninstall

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


class DanglingValueTests(unittest.TestCase):
    """An option that ends the command line with no value used to be read as an empty string: `spawn claude --cwd` started claude in the current directory
    (or `/`), `sessions new x --cwd` saved a template for ''. Each is now a usage error (exit 2) and starts nothing."""

    @classmethod
    def setUpClass(cls):
        cls.m = dispatch

    def run_cmd(self, argv):
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("must not reach kitty")), \
             mock.patch.object(subprocess, "Popen", side_effect=AssertionError("must not start a process")), \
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
