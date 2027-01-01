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
from kirx_cli import demo, dispatch, hooks, panes, uninstall  # noqa: E402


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
        self.assertEqual(sorted(added), ["Notification", "PostToolUse", "SessionEnd", "Stop", "UserPromptSubmit"])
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

    def test_codex_gets_only_the_ask_hook(self):
        merged, added = self.m.merge_hooks({"hooks": {"SessionStart": [{"hooks": [{"command": "x"}]}]}}, "codex", status=False, ask=True)
        self.assertEqual(added, ["PermissionRequest"])
        self.assertTrue(merged["hooks"]["PermissionRequest"][0]["hooks"][0]["command"].endswith("bin/mux-ask codex 570"))
        self.assertEqual(merged["hooks"]["SessionStart"], [{"hooks": [{"command": "x"}]}])
        again, added2 = self.m.merge_hooks(merged, "codex", status=False, ask=True)
        self.assertEqual((again, added2), (merged, []))

    def test_asking_again_brings_an_older_permission_hook_up_to_date_and_leaves_others(self):
        old = {"hooks": {"PermissionRequest": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "/old/bin/mux-ask claude", "timeout": 60}, {"command": "echo mine"}]}]}}
        merged, added = self.m.merge_hooks(old, status=False, ask=True)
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

    def pane(self, *argv, config="", agent="claude"):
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
        listing = [{"tabs": [{"windows": [{"id": 7, "foreground_processes": [{"pid": child.pid}]}]}]}]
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


class MuxAskTests(unittest.TestCase):
    """bin/mux-ask: a PermissionRequest hook answered by a desktop shell (asks/<pane>.answer)."""
    BIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "mux-ask")

    def run_ask(self, payload, env_extra, answer=None, wait="3", focused_pid=999, heartbeat=True, hypr=True, agent="claude", looking=None, broken=None):
        """bin/mux-ask, run from a temp bin beside a stub mux-status and a stub hyprctl: it must never reach a real kitty (the
        real mux-status writes to the terminal or to KITTY_LISTEN_ON) nor depend on the compositor running the tests."""
        import shutil, tempfile, threading, time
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
            for name, body in (("mux-status", f'printf "%s\\n" "$*" >> {shlex.quote(calls)}\n'),
                               ("hyprctl", f'echo x >> {shlex.quote(os.path.join(root, "hyprctl.calls"))}; printf \'{{"pid": %s}}\\n\' "$(cat {shlex.quote(os.path.join(root, "focused"))} 2>/dev/null || echo 0)"\n')):
                with open(os.path.join(bindir, name), "w") as f:
                    f.write("#!/usr/bin/env bash\n" + body)
                os.chmod(os.path.join(bindir, name), 0o755)
            with open(os.path.join(root, "focused"), "w") as f:
                f.write(str(focused_pid))
            env = {k: v for k, v in os.environ.items()
                   if k not in ("KITTY_WINDOW_ID", "KITTY_PID", "KITTY_LISTEN_ON", "KITTYMUX_STATE", "XDG_STATE_HOME", "HYPRLAND_INSTANCE_SIGNATURE")}
            if hypr:
                env["HYPRLAND_INSTANCE_SIGNATURE"] = "test"
            env.update({"KITTYMUX_STATE": state, "MUX_ASK_WAIT": wait, "PATH": bindir + ":/usr/bin:/bin"}, **env_extra)
            asks = os.path.join(state, "asks")
            if heartbeat:
                os.makedirs(asks)
                beat = os.path.join(asks, ".answerer")
                open(beat, "w").close()
                if heartbeat == "stale":
                    os.utime(beat, (1, 1))
            if looking is not None:
                os.makedirs(asks)
                with open(os.path.join(asks, ".looking-1"), "w") as f:
                    f.write(looking)
            if not hypr:
                os.unlink(os.path.join(bindir, "hyprctl"))
                for tool in "bash python3 dirname readlink jq timeout head stat date mkdir chmod od tr mv grep rm sleep".split():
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
                        reply = answer(req) if callable(answer) else f"{answer} {req['id']}"
                        if reply is not None:
                            with open(os.path.join(asks, reqs[0][:-5] + ".answer"), "w") as f:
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
            left = sorted(set(os.listdir(asks)) - {".answerer", ".looking-1"}) if os.path.isdir(asks) else []
            self.hyprctl_calls = os.path.getsize(os.path.join(root, "hyprctl.calls")) // 2 if os.path.exists(os.path.join(root, "hyprctl.calls")) else 0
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

    def test_hyprland_is_asked_once_a_second_at_most_and_only_where_it_runs(self):
        ask, pane = {"tool_name": "Bash", "tool_input": {"command": "ls"}}, {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}
        self.run_ask(ask, pane, wait="3")
        self.assertIn(self.hyprctl_calls, (2, 3, 4, 5))                         # one before the request, then one a second
        self.run_ask(ask, pane, wait="3", looking="9", heartbeat=False)         # the kitty itself says where you are
        self.assertEqual(self.hyprctl_calls, 0)
        r, _ = self.run_ask(ask, dict(pane, HYPRLAND_INSTANCE_SIGNATURE=""), wait="3")
        self.assertEqual((r.stdout, self.hyprctl_calls, self.status_calls), ("", 0, []))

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
        self.assertEqual(self.status_calls, ["--msg Allow Bash? waiting", "working"])      # the stub, not the real mux-status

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

    def test_the_card_holds_a_request_while_you_are_in_another_pane_and_lets_go_when_you_come_back(self):
        """No desktop shell and no compositor: the kitty itself says which pane has the focus (kittymux_requests.presence)."""
        def look(window):
            path = os.path.join(self.asks_root, "state", "asks", ".looking-1")
            with open(path, "w") as f:
                f.write(window)

        def elsewhere(req):
            look("9")
            return "allow " + req["id"]

        def come_back(req):
            look("7")
        ask = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
        pane = {"KITTY_WINDOW_ID": "7", "KITTY_PID": "1"}
        for looking, reply, decides in (("9", elsewhere, True), ("0", elsewhere, True), ("9", come_back, False), ("7", None, False)):
            start = time.monotonic()
            r, left = self.run_ask(ask, pane, answer=reply, wait="10", heartbeat=False, hypr=False, looking=looking)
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

    def test_replaced_request_rejects_even_an_answer_for_the_original_id(self):
        def replace(req):
            path = os.path.join(self.asks_root, "state", "asks", req["key"] + ".json")
            with open(path, "w") as f:
                json.dump(dict(req, id="b" * 16, what="Run: " + req["id"]), f)
            return "allow " + req["id"]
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
        self.run_ask(payload, env, answer=lambda req: (seen.update(req), "deny " + req["id"])[1])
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
