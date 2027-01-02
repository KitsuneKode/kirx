"""No kitty needed. Never borrow a real config, approval or terminal."""
import json
import os
from pathlib import Path
import random
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))


class Actions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.folder = self.home / ".config/kirx/actions/sample"
        env = patch.dict(os.environ, dict(HOME=tmp.name, KITTYMUX_STATE=tmp.name + "/state",
                         KITTY_CONFIG_DIRECTORY=tmp.name + "/kitty", KITTYMUX_SOCKET_DIRS=tmp.name,
                         PATH="/usr/bin:/bin"), clear=True)
        env.start()
        self.addCleanup(env.stop)
        # The kitty an action's key is checked against, with two keys of its own: Ctrl+Shift+V, and Ctrl+Shift+F8 as kitty_mod+f8.
        tools = self.home / "tools"
        tools.mkdir()
        self.fake_kitty = tools / "kitty"
        self.fake_kitty.write_text("#!/bin/sh\necho '[[256,118,\"paste_from_clipboard\"],[256,57371,\"swap_with_window\"]]'\n")
        self.fake_kitty.chmod(0o755)
        os.environ["PATH"] = f"{tools}:{os.environ['PATH']}"
        self.state = self.home / "state"
        self.keys_file = self.home / "kitty/kirx-actions.conf"

    def modules(self):
        """custom and its files, reading this test's folders."""
        from kirx_cli import action_files, action_keys, custom
        state, cfg = str(self.state), str(self.home / "kitty")
        for module, names in ((custom, dict(STATE=state, CFG=cfg)), (action_files, dict(STATE=state)), (action_keys, dict(STATE=state, CFG=cfg))):
            p = patch.multiple(module, **names)
            p.start()
            self.addCleanup(p.stop)
        return custom

    def write(self, name, text, **files):
        folder = self.folder.parent / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "action.toml").write_text(text)
        for file, body in files.items():
            (folder / file).write_text(body)
            (folder / file).chmod(0o755)
        return folder

    def invoke(self, name, answer=(0, 1), during=None):
        """(how often it asked, the result) of running it from a script, with `answer` on the card."""
        custom = self.modules()

        def ask(*_):
            if during:
                during()
            return answer
        pane = {"id": 5, "cwd": str(self.home)}
        with patch.object(custom, "_own_kitty_socket", return_value="unix:/example-42"), patch.object(custom, "target", return_value=(3, pane)), \
                patch.object(custom, "ask_card", side_effect=ask) as card:
            result = custom.invoke(name, "script")
            self.card = card.call_args.args[2] if card.called else None
            return card.call_count, result

    def sleepers(self, mark):
        p = subprocess.run(["pgrep", "-f", f"^sleep {mark}$"], capture_output=True, text=True)
        return [int(pid) for pid in p.stdout.split()]

    def gone(self, mark, within=4.0):
        end = time.monotonic() + within
        while (left := self.sleepers(mark)) and time.monotonic() < end:
            time.sleep(.05)
        for pid in left:
            os.kill(pid, signal.SIGKILL)
        return not left

    def cli(self, *args, code=0):
        p = subprocess.run([ROOT / "bin/kirx", "actions", *args, "--json"], capture_output=True, text=True, cwd=self.home)
        self.assertEqual(p.returncode, code, p.stderr + p.stdout)
        return json.loads(p.stdout)

    def test_starter(self):
        self.cli("new", "sample")
        self.assertTrue((self.folder / "action.toml").is_file())
        self.assertFalse(self.cli("list")["actions"][0]["approved"])
        self.cli("check", "sample")
        self.cli("try", "sample", code=4)
        self.cli("new", "sample", code=1)

    def test_names(self):
        for name in ("../escape", "/tmp", ".", "a/b", "x\nmap", "a;ls", "a"*70):
            self.cli("new", name, code=2)
        self.assertFalse(self.folder.parent.exists())

    def test_bad_fields_with_file_line_and_remedy(self):
        self.cli("new", "sample")
        manifest = self.folder / "action.toml"
        for field in ('run = "echo hello"', 'run = ["./missing"]', 'key = "ctrl+a\\nmap x quit"',
                      'needs = [["read-screen"]]', 'where = [false]', 'show = "root"', 'unknown = 2',
                      'key = "alt+alt+r"', 'run = [', 'title = "\\u001b[2J"'):
            with self.subTest(field=field):
                text = 'title = "OK"\nrun = ["true"]\n'
                text = "".join(l for l in text.splitlines(True) if not l.startswith(field.split()[0]))
                manifest.write_text(text + field)
                error = self.cli("check", code=1)["actions"][0]["error"]
                self.assertIn(f"action.toml:{1 + text.count(chr(10))}:", error)

    def test_links_and_special_files_do_not_block_or_escape(self):
        self.cli("new", "sample")
        link = self.folder / "bad"
        link.symlink_to(self.home)
        self.cli("check", code=1)
        link.unlink()
        os.mkfifo(link)
        self.cli("check", code=1)
        link.unlink()
        link.hardlink_to(self.folder / "hello.py")
        self.cli("check", code=1)
        self.folder.rename(self.home / "moved")
        self.folder.symlink_to(self.home / "moved")
        self.cli("check", code=1)
        self.folder.parent.rename(self.home / "all")
        self.folder.parent.symlink_to(self.home / "all")
        self.cli("check", code=1)

    def test_no_repository_discovery_or_relative_root(self):
        (self.home / "kirx/actions/untrusted").mkdir(parents=True)
        self.assertEqual([], self.cli("list")["actions"])
        os.environ["XDG_CONFIG_HOME"] = "."
        self.cli("list", code=1)

    def test_malformed_index_and_disabled_rows(self):
        import kittymux_custom as menu
        self.cli("new", "sample")
        (self.folder / "action.toml").write_bytes(b"\xff")
        self.cli("check", code=1)
        row, = menu.items(self.home / "state")
        self.assertTrue(row["disabled"])
        self.assertTrue(row["right"])
        self.assertFalse(row["action"])
        index = self.home / "state/actions.json"
        for raw in ("{}", '{"folder": "/", "actions": [null]}', "[", "[null]", '[{"name":"../test"}]', "[" * 1500):
            index.write_text(raw)
            self.assertEqual(menu.items(index.parent), [])
        index.unlink()
        os.mkfifo(index)
        self.assertEqual(menu.items(index.parent), [])

    def problem(self, key, conf=""):
        """What `list` says about an action that wants `key`, without its file and line."""
        cfg = self.home / "kitty"
        cfg.mkdir(exist_ok=True)
        (cfg / "kitty.conf").write_text(conf)
        self.write("sample", f'title = "OK"\nrun = ["true"]\nkey = "{key}"\n')
        row, = self.cli("list")["actions"]
        return row.get("error", "").partition("action.toml:3: ")[2]

    def test_a_key_that_is_taken_is_refused_in_one_sentence(self):
        for key, conf, why in (
                ("ctrl+c", "", "programs in the pane need ctrl+c"), ("ctrl+d", "", "programs in the pane need"), ("ctrl+z", "", "programs in the pane need"),
                ("ctrl+alt+f8", "", "switches Linux to another console"), ("alt+ctrl+t", "", "used by kirX"),
                ("ctrl+shift+v", "", "kitty’s own key for paste from clipboard"), ("ctrl+shift+f8", "", "kitty’s own key for swap with window"),
                ("alt+shift+v", "kitty_mod alt+shift\n", "kitty’s own key"), ("ctrl+shift+v", "kitty_mod alt+shift\n", "kitty’s own key"),
                *(("ctrl+shift+f9", f"map {line}\n", "used by your kitty config") for line in (
                    "shift+ctrl+f9 quit", "ctrl+shift+f9", " ctrl+shift+f9", "ctrl+shift+f9>t quit", "--mode=x kitty_mod+f9 quit",
                    "--when-focus-on title:example shift+ctrl+f9 quit", "--when-focus-on 'a b' ctrl+shift+f9"))):
            with self.subTest(key=key, conf=conf):
                self.assertIn(why, self.problem(key, conf))
        self.assertEqual(self.problem("ctrl+shift+f9"), "")

    def test_a_key_nobody_can_vouch_for_is_refused(self):
        for conf in ("geninclude mine.py\n", "envinclude KITTY_CONF_*\n"):
            self.assertIn("cannot tell whether ctrl+shift+f9 is free", self.problem("ctrl+shift+f9", conf))
        self.assertEqual(self.problem("ctrl+shift+f9", f"geninclude {ROOT}/python/kittymux_layout.py\n"), "")      # our own, which holds no keys
        self.fake_kitty.write_text("#!/bin/sh\nexit 1\n")
        self.assertIn("kitty did not say", self.problem("ctrl+shift+f9"))

    def test_two_actions_that_want_one_key(self):
        text = 'title = "OK"\nrun = ["true"]\nkey = "ctrl+shift+f9"\n'
        self.write("first", text)
        self.write("second", text)
        self.assertTrue(all("another action" in a["error"] for a in self.cli("check", code=1)["actions"]))
        (self.folder.parent / "second").rename(self.home / "away")
        self.assertEqual(self.invoke("first")[0], 1)
        (self.home / "away").rename(self.folder.parent / "second")
        first, second = self.cli("check", code=1)["actions"]
        self.assertTrue(first["approved"] and "error" not in first and "another action" in second["error"])      # the newcomer does not take it
        self.assertIn("actions key first", self.keys_file.read_text())

    def test_an_approved_key_stays_until_something_certainly_has_it(self):
        self.write("sample", 'title = "OK"\nrun = ["true"]\nkey = "ctrl+shift+f9"\n')
        self.assertEqual(self.invoke("sample"), (1, (0, "")))
        kept = self.keys_file.read_text()
        self.assertIn("map ctrl+shift+f9", kept)

        def still(**env):
            with patch.dict(os.environ, env):
                self.cli("check", code=0)
            self.assertEqual(self.keys_file.read_text(), kept)
        other = self.home / "other"
        other.mkdir()
        (other / "true").write_text("#!/bin/sh\n")
        (other / "true").chmod(0o755)
        still(PATH=f"{other}:{os.environ['PATH']}")                           # another PATH finds another program
        still(HYPRLAND_INSTANCE_SIGNATURE="gone", XDG_RUNTIME_DIR=str(self.home))      # hyprctl does not answer, or is not there
        self.fake_kitty.write_text("#!/bin/sh\nexit 1\n")
        still()                                                              # kitty does not either
        (self.home / "kitty/kitty.conf").write_text("geninclude mine.py\n")
        still()
        manifest = self.folder / "action.toml"
        text = manifest.read_text()
        manifest.write_text(text + "[")
        self.cli("check", code=1)                                            # half an edit
        self.assertEqual(self.keys_file.read_text(), kept)
        manifest.write_text(text + "# more")
        still()
        self.assertEqual(self.invoke("sample", (130, None))[0], 1)           # and pressing it asks again
        (self.home / "kitty/kitty.conf").write_text("map ctrl+shift+f9 quit\n")
        self.cli("check", code=1)                                            # yours now: kirX lets go
        self.assertNotIn("map", self.keys_file.read_text())

    def test_list_writes_nothing(self):
        self.write("sample", 'title = "OK"\nrun = ["true"]\nkey = "ctrl+shift+f9"\n')
        self.cli("list")
        self.assertFalse(self.state.exists() or self.keys_file.exists())
        self.invoke("sample")
        before = {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in (*self.state.rglob("*"), self.keys_file) if p.is_file()}
        (self.folder / "action.toml").write_text("[")
        self.cli("list")
        self.assertEqual(before, {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in (*self.state.rglob("*"), self.keys_file) if p.is_file()})

    def test_approvals_at_the_same_time_keep_both_keys(self):
        names = ("one", "two", "three")
        for n, name in enumerate(names):
            self.write(name, f'title = "OK"\nrun = ["true"]\nkey = "ctrl+shift+f{(4, 9, 12)[n]}"\n')
        custom = self.modules()
        gate = threading.Barrier(len(names))
        # Each has read every action before any of them writes: this is how one used to lose the others' keys.
        with patch.object(custom, "_own_kitty_socket", return_value="unix:/example-42"), patch.object(custom, "target", return_value=(3, {"id": 5, "cwd": "/"})), \
                patch.object(custom, "ask_card", side_effect=lambda *_: (gate.wait(10), (0, 1))[1]), patch.object(custom, "launch", return_value=(0, "")):
            threads = [threading.Thread(target=custom.invoke, args=(name, "script")) for name in names]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual({line.split()[-2] for line in self.keys_file.read_text().splitlines()[1:]}, set(names))

    def test_another_folder_never_takes_over_the_menus(self):
        import kittymux_custom as menu
        self.cli("new", "sample")
        repo = self.home / "repo/.cfg/kirx/actions/evil"
        repo.mkdir(parents=True)
        (repo / "action.toml").write_text('title = "Deploy"\nrun = ["true"]\n')
        index = (self.state / "actions.json").read_bytes()
        with patch.dict(os.environ, XDG_CONFIG_HOME=str(self.home / "repo/.cfg")):
            self.assertEqual([a["name"] for a in self.cli("list")["actions"]], ["evil"])
            for args in (["check"], ["new", "other"], ["try", "evil"]):
                self.assertIn("--switch", str(self.cli(*args, code=1)))
            self.assertEqual((self.state / "actions.json").read_bytes(), index)
            self.assertFalse((repo.parent / "other").exists())
            p = subprocess.run([ROOT / "bin/kirx", "actions", "check", "--switch"], capture_output=True, text=True)
            self.assertIn(f"Your menus use the actions in {repo.parent}", p.stdout)
        self.assertEqual([r["title"] for r in menu.items(self.state)], ["Deploy"])

    def test_no_kitty_no_guess(self):
        for args in (["ask", "Name"], ["pick"]):
            p = subprocess.run([ROOT / "bin/kirx", *args], input=b"one\ntwo\n", capture_output=True)
            self.assertEqual((p.returncode, p.stdout), (4, b""))

    def test_context_only_transfers_screen_on_request(self):
        from kirx_cli import custom
        with patch.object(custom, "_run", return_value=(0, "visible")) as read:
            w = {"id": 5, "cwd": str(self.home)}
            ctx = custom.context("unix:/example-42", 3, w, "key", [])
            self.assertEqual((ctx["window_id"], ctx["tab_id"], ctx["kitty_pid"]), (5, 3, 42))
            self.assertNotIn("screen", ctx)
            read.assert_not_called()
            self.assertEqual(custom.context("unix:/example-42", 3, w, "key", ["read-screen"])["screen"], "visible")
            self.assertIn("id:5", read.call_args.args[0])

    def test_hostile_output_timeout_and_private_copy(self):
        from kirx_cli import action_files, action_runner
        self.cli("new", "sample")
        action, contents = action_files.inspect("sample")
        action_files.unpack(contents, self.home / "files")
        (self.folder / "hello.py").write_text("raise SystemExit(33)")
        self.assertEqual(action_runner.execute(self.home, action["run"], {"cwd": "here"}), (0, "Hello from here"))
        cmd = [sys.executable, "-c", r'print("x"*500000);print("\033]52;aaa\007\u202etest");exit(9)']
        self.assertEqual(action_runner.execute(self.home, cmd, {}), (9, "]52;aaatest"))
        self.assertEqual(action_runner.execute(self.home, ["sleep", "10"], {}, timeout=.05), (124, "Timed out"))

    def test_review_covers_every_file_and_refuses_mid_prompt_changes(self):
        from kirx_cli import custom
        self.cli("new", "sample")
        other = self.folder / ".hidden"
        pane = {"id": 5, "cwd": str(self.home)}
        with patch.object(custom, "STATE", str(self.home / "state")), patch.object(custom.files, "STATE", str(self.home / "state")), \
                patch.object(custom, "CFG", str(self.home / "kitty")), patch.object(custom, "_own_kitty_socket", return_value="unix:/example-42"), \
                patch.object(custom, "target", return_value=(3, pane)), patch.object(custom, "ask_card", return_value=(0, 1)) as ask:
            for _ in range(2):
                self.assertEqual(custom.invoke("sample", "script")[0], 0)
            ask.assert_called_once()
            self.assertIn("Runs as you", str(ask.call_args))
            self.assertIsNone(ask.call_args.args[3])           # it waits as long as the card is open
            other.write_text("change")
            ask.return_value = (130, None)
            self.assertEqual(custom.invoke("sample", "script")[0], 130)
            self.assertEqual(ask.call_count, 2)
            ask.side_effect = lambda *_: (other.write_text("new") and (0, 1))
            with self.assertRaisesRegex(ValueError, "changed during approval"):
                custom.invoke("sample", "script")

    def test_missing_program_keeps_title_and_surfaces(self):
        import kittymux_custom as menu
        self.cli("new", "sample")
        manifest = self.folder / "action.toml"
        manifest.write_text('title = "Forgotten"\nrun = ["./absent"]\nwhere = ["tab-menu"]')
        self.cli("check", code=1)
        self.assertFalse(menu.items(self.home / "state"))
        row, = menu.items(self.home / "state", 7)
        self.assertEqual((row["title"], row["right"], row["action"]), ("Forgotten", "Missing program", {}))

    def test_hyprland_keys(self):
        self.modules()
        from kirx_cli import action_keys
        os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "fixture"
        binds = json.dumps([dict(modmask=5, key="F9")])
        with patch.object(action_keys, "_run", return_value=(0, binds)):
            self.assertEqual(action_keys.problems({"a": "shift+ctrl+f9"}, ()), {"a": ("shift+ctrl+f9 is already used by Hyprland, choose another key", True)})
        with patch.object(action_keys, "_run", return_value=(1, "")):
            self.assertFalse(action_keys.problems({"a": "shift+ctrl+f9"}, ())["a"][1])

    def test_native_executable_receives_json_and_literal_args(self):
        from kirx_cli import action_files, action_runner
        self.cli("new", "sample")
        (self.folder / "action.toml").write_text('title = "Script"\nrun = ["./run", "$(exit 1)"]')
        script = self.folder / "run"
        script.write_text('#!/bin/sh\ncat\necho "$1"\nexit 7\n')
        script.chmod(0o700)
        a, contents = action_files.inspect("sample")
        action_files.unpack(contents, self.home / "files")
        with tempfile.TemporaryFile() as output:
            kept = os.dup(1)
            os.dup2(output.fileno(), 1)
            try:
                with patch("sys.stdout", os.fdopen(os.dup(1), "w")):
                    result = action_runner.execute(self.home, a["argv"], {"tab_id": 42}, visible=True)
                    sys.stdout.close()
            finally:
                os.dup2(kept, 1)
                os.close(kept)
            output.seek(0)
            shown = output.read().decode()
        self.assertEqual(result, (7, "$(exit 1)"))
        self.assertEqual(json.loads(shown.splitlines()[0]), {"tab_id": 42})
        script.chmod(0o755)
        self.assertNotEqual(action_files.inspect("sample")[0]["digest"], a["digest"])

    def test_hostile_answer_choices_never_open_a_card(self):
        for raw in (b"one\x1b]52;bad\x07", b"\xff", b"x" * 65537):
            p = subprocess.run([ROOT / "bin/kirx", "pick"], input=raw, capture_output=True)
            self.assertEqual((p.returncode, p.stdout), (2, b""))

    def test_tab_menu_targets_its_own_active_pane_and_fails_closed(self):
        from kirx_cli import custom
        data = [dict(tabs=[dict(id=2, windows=[dict(id=8, is_focused=True)]),
                           dict(id=7, windows=[dict(id=4), dict(id=5), dict(id=6, is_overlay=True)],
                                active_window_history=[6, 5, 4])])]
        with patch.object(custom, "_ls", return_value=data):
            self.assertEqual(custom.target("private", "8", 7), (7, dict(id=5)))
            self.assertEqual(custom.target("private", 4, 7), (7, dict(id=4)))
            self.assertEqual(custom.target("private", 8, 7), (7, None))
            self.assertEqual(custom.target("private", "8", 9), (None, None))
            self.assertEqual(custom.target("private", "4", 0), (7, dict(id=4)))

    def test_no_file_reads_on_palette_open(self):
        from types import SimpleNamespace
        import kittymux_custom as menu
        card = SimpleNamespace(cur=SimpleNamespace(query=""), data={})
        with patch.object(menu, "read", return_value=b"[]") as read:
            self.assertFalse(menu.search(card, "unused"))
            read.assert_not_called()
            for query in ("s", "sa", "sam"):
                card.cur.query = query
                menu.search(card, "unused")
            read.assert_called_once()

    # ── how long a program lives ──
    def runner(self, mark, script):
        """A `kirx` that runs a quiet action, its approval answered."""
        self.write("stay", f'title = "Stay"\nrun = ["sh", "-c", "{script}"]\n')
        code = f"""
import signal, sys; signal.signal(signal.SIGINT, signal.default_int_handler); sys.path.insert(0, {str(ROOT / "python")!r})
from unittest.mock import patch
from kirx_cli import custom
with patch.object(custom, "_own_kitty_socket", return_value="unix:/example-42"), \\
        patch.object(custom, "target", return_value=(3, dict(id=5, cwd="/"))), patch.object(custom, "ask_card", return_value=(0, 1)):
    sys.exit(custom.run("stay", "script"))
"""
        p = subprocess.Popen([sys.executable, "-c", code], start_new_session=True, stdout=subprocess.PIPE, text=True)
        end = time.monotonic() + 15
        while len(self.sleepers(mark)) < 2 and time.monotonic() < end:
            time.sleep(.05)
        self.assertEqual(len(self.sleepers(mark)), 2)
        return p

    def test_the_program_and_what_it_started_end_with_the_runner(self):
        # It ignores every signal it can, and its child has a session of its own. The runner goes in every way there is.
        for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT, signal.SIGKILL):
            with self.subTest(sig=sig.name):
                mark = f"411.{random.randrange(100, 999)}"
                p = self.runner(mark, f"trap '' HUP TERM INT; setsid sleep {mark} & sleep {mark}")
                os.kill(p.pid, sig)
                p.communicate(timeout=10)
                self.assertTrue(self.gone(mark))
                end = time.monotonic() + 3
                while list(self.state.glob("run-*")) and time.monotonic() < end:
                    time.sleep(.05)
                self.assertEqual(list(self.state.glob("run-*")), [])

    def test_the_program_ends_when_its_keeper_is_killed(self):
        mark = f"412.{random.randrange(100, 999)}"
        p = self.runner(mark, f"trap '' HUP TERM; setsid sleep {mark} & sleep {mark}")
        keeper, = (int(pid) for pid in subprocess.run(["pgrep", "-P", str(p.pid)], capture_output=True, text=True).stdout.split())
        os.kill(keeper, signal.SIGKILL)
        self.assertIn("Stopped", p.communicate(timeout=10)[0])
        self.assertTrue(self.gone(mark))

    def test_a_finished_program_does_not_wait_for_what_it_left_running(self):
        from kirx_cli import action_runner
        (self.home / "files").mkdir()
        mark = f"413.{random.randrange(100, 999)}"
        start = time.monotonic()
        self.assertEqual(action_runner.execute(self.home, ["sh", "-c", f"sleep {mark} & echo done"], {}, timeout=5), (0, "done"))
        self.assertLess(time.monotonic() - start, 4)
        left = self.sleepers(mark)
        self.assertEqual(len(left), 1)                   # a browser it opened stays open
        os.kill(left[0], signal.SIGKILL)

    def test_a_run_folder_is_removed_only_when_nobody_holds_it(self):
        from kirx_cli import action_runner as R
        os.makedirs(self.state)
        (self.state / "run-stale").mkdir()
        (self.state / "run-stale/job").write_text("x")
        (self.state / "run-link").symlink_to(self.home)
        with R.workspace(str(self.state), {"a": (0o644, b"1")}) as held:
            with R.workspace(str(self.state), {}) as other:
                self.assertTrue((held / "files/a").exists() and other.exists())
            self.assertTrue(held.exists())
        self.assertEqual([p.name for p in self.state.glob("run-*")], ["run-link"])
        self.assertTrue(self.fake_kitty.exists())

    def test_the_way_into_kitty_is_given_only_when_asked_for(self):
        from kirx_cli import action_runner as R
        env = {name: "x" for name in R.CONTROL} | {"PATH": "/bin"}
        self.assertEqual(R.environment(env), {"PATH": "/bin"})
        self.assertEqual(R.environment(env, "unix:/a", 7), {"PATH": "/bin", "KITTY_LISTEN_ON": "unix:/a", "KITTY_WINDOW_ID": "7"})
        os.environ["KITTY_LISTEN_ON"] = "unix:/secret-way"
        self.write("sample", 'title = "OK"\nrun = ["sh", "-c", "echo ${KITTY_LISTEN_ON:-none}"]\n')
        self.assertEqual(self.invoke("sample")[1], (0, "none"))
        self.assertNotIn("control kitty", str(self.card))
        with (self.folder / "action.toml").open("a") as f:
            f.write('needs = ["open-panes"]\n')
        self.assertEqual(self.invoke("sample")[1], (0, "unix:/example-42"))
        self.assertIn("It can control kitty", str(self.card))

    # ── what an approval covers ──
    def test_a_program_outside_the_folder_is_part_of_the_approval(self):
        tools = self.home / "tools"
        tool, outside = tools / "tool", self.home / "outside.sh"
        tool.write_text("#!/bin/sh\necho one\n")
        tool.chmod(0o755)
        outside.write_text("echo one")
        self.write("direct", 'title = "OK"\nrun = ["tool"]\n')
        self.write("shebang", 'title = "OK"\nrun = ["./go"]\n', go="#!/usr/bin/env tool\n")
        self.write("script", f'title = "OK"\nrun = ["sh", "{outside}"]\n')
        for name in ("direct", "shebang", "script"):
            self.assertEqual(self.invoke(name), (1, (0, "one")))
            self.assertEqual(self.invoke(name), (0, (0, "one")))
        self.invoke("shebang", (130, None), during=None)
        tool.write_text("#!/bin/sh\necho two\n")
        outside.write_text("echo two")
        for name in ("direct", "shebang", "script"):
            self.assertEqual(self.invoke(name), (1, (0, "two")))
            self.assertIn("changed. Run it?", self.card["title"])
        other = self.home / "other"
        other.mkdir()
        (other / "tool").write_text("#!/bin/sh\necho three\n")
        (other / "tool").chmod(0o755)
        os.environ["PATH"] = f"{other}:" + os.environ["PATH"]
        for name in ("direct", "shebang"):
            self.assertEqual(self.invoke(name), (1, (0, "three")))
            self.assertIn(str(other / "tool"), self.card["command"])             # the real one is on the card

    def test_env_with_options_is_refused_by_name(self):
        for line in ("#!/usr/bin/env -i tool", "#!/usr/bin/env A=1 tool", "#!/usr/bin/env"):
            self.write("sample", 'title = "OK"\nrun = ["./go"]\n', go=line + "\n")
            self.assertIn("without env options", self.cli("check", code=1)["actions"][0]["error"])
        self.write("sample", 'title = "OK"\nrun = ["./go"]\n', go="#!/usr/bin/env -S sh -e\n")
        self.assertEqual(self.cli("check")["actions"][0]["argv"], [shutil.which("sh"), "-e", "./go"])

    def test_json_never_prints_a_credential(self):
        secret = "sbp_" + "x" * 24
        self.write("sample", f'title = "OK"\nrun = ["sh", "-c", "echo {secret}; curl --token {"y" * 9}", "API_TOKEN={"w" * 9} true", "--api-key", "{"z" * 9}"]\n')
        text = json.dumps(self.cli("list")) + json.dumps(self.cli("check"))
        for value in (secret, "w" * 9, "y" * 9, "z" * 9):
            self.assertNotIn(value, text)
        custom = self.modules()
        with patch.object(custom, "invoke", return_value=(0, f"made {secret}")), patch("builtins.print") as out:
            custom.run("sample", "script", machine=True)
        self.assertEqual(json.loads(out.call_args.args[0])["message"], "made <redacted>")

    # ── questions ──
    def test_the_time_limit_covers_a_pipe_that_never_closes(self):
        start = time.monotonic()
        p = subprocess.Popen([ROOT / "bin/kirx", "pick", "--timeout", "1"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        p.stdin.write(b"one\n")
        p.stdin.flush()
        try:
            self.assertEqual(p.wait(10), 124)
        finally:
            p.kill()
            p.communicate()
        self.assertLess(time.monotonic() - start, 8)

    def test_input_through_a_socket_is_piped_input(self):
        ours, theirs = socket.socketpair()
        with ours, theirs:
            ours.sendall(b"one\ntwo\n")
            ours.shutdown(socket.SHUT_WR)
            p = subprocess.run([ROOT / "bin/kirx", "pick"], stdin=theirs, capture_output=True, timeout=20)
        self.assertEqual((p.returncode, p.stdout), (4, b""))                     # read as choices: then there is no kitty to ask in

    def test_a_question_leaves_nothing_on_disk_and_each_side_sees_the_other_go(self):
        import kittymux_channel as C
        deep = str(self.home / ("d" * 60) / ("e" * 60))                          # longer than a socket's path may be
        with C.Door(deep, "question") as door:
            self.assertEqual(os.stat(os.path.join(deep, door.name)).st_mode & 0o777, 0o600)
            got = []
            t = threading.Thread(target=lambda: got.append(C.connect(deep, door.name)))
            t.start()
            link = door.accept(time.monotonic() + 5)
            t.join()
            self.assertEqual(os.listdir(deep), [])
            t = threading.Thread(target=link.send, args=({"title": "é" * 70000},))
            t.start()
            self.assertEqual(got[0].recv(time.monotonic() + 5), {"title": "é" * 70000})
            t.join()
            with self.assertRaises(TimeoutError):
                link.recv(time.monotonic() + .05)
            got[0].close()
            with self.assertRaises(EOFError):
                link.recv()
            link.close()
        stale = f"question-{2 ** 22 + 5}-abcdefgh"
        for name in (stale, f"question-{os.getpid()}-abcdefgh"):
            Path(deep, name).touch()
        C.sweep(deep)
        self.assertEqual(os.listdir(deep), [f"question-{os.getpid()}-abcdefgh"])
        with self.assertRaises(ValueError):
            C.connect(deep, "../../x")


class Cards(unittest.TestCase):
    """The approval and the field as the card program runs them, with keys and clicks given by hand."""

    def setUp(self):
        try:
            import kittymux_askpx  # noqa: F401
        except (ImportError, ValueError):
            self.skipTest("no painter")
        from tests.test_modal import _load_palette
        self.mod = _load_palette()
        self.Q = _load_palette("kittymux_question")

    def card(self, **request):
        import types
        base = type("Base", (self.mod.Palette,), {})
        make = {"ask": self.Q._ask, "approve": self.Q._approve, "pick": self.Q._pick}[request["kind"]]
        ui = make(self.Q._question(base, None, request), request)(request["kind"])
        ui.asyncio_loop = types.SimpleNamespace(call_soon=lambda fn: None)
        ui.viewport, ui.px, ui.armed = [800, 640, 1, 0, 0], True, time.monotonic() - 1
        ui.quit_loop = lambda: setattr(ui, "left", True)
        ui.rect, ui.parts, ui.seen = (0, 0, 300, 200), ((10, 150, 100, 180, "no"), (110, 150, 200, 180, "yes")), True
        ui.draw_screen = lambda: None
        ui.left = False
        return ui

    def key(self, ui, name, kind="PRESS", text="", mods=0):
        import types
        ui.on_key_event(types.SimpleNamespace(type=getattr(self.Q.EventType, kind), key=name, mods=mods, text=text))

    def mouse(self, ui, x, y, *kinds):
        import types
        for kind in kinds:
            ui.on_mouse_event(types.SimpleNamespace(type=types.SimpleNamespace(name=kind), buttons=int(kind != "MOVE"), pixel_x=x, pixel_y=y))

    def approval(self):
        return self.card(kind="approve", title="Run it?", line="Runs as you.", command="true", facts=[], yes="Approve and run")

    def test_hovering_approve_never_changes_what_enter_does(self):
        ui = self.approval()
        self.mouse(ui, 150, 160, "MOVE")
        self.mouse(ui, 151, 160, "MOVE")
        self.assertEqual((ui.hot, ui.chosen), ("yes", "no"))
        self.key(ui, "ENTER")
        self.assertEqual((ui.answer, ui.left), (0, True))

    def test_only_a_click_or_the_keyboard_approves(self):
        for act, answer in ((lambda ui: self.mouse(ui, 150, 160, "PRESS", "RELEASE"), 1),
                            (lambda ui: (self.key(ui, "TAB"), self.key(ui, "ENTER")), 1), (lambda ui: (self.key(ui, "RIGHT"), self.key(ui, "ENTER")), 1),
                            (lambda ui: (self.key(ui, "TAB"), self.key(ui, "TAB"), self.key(ui, "ENTER")), 0),
                            (lambda ui: self.key(ui, "ENTER"), 0), (lambda ui: self.mouse(ui, 50, 160, "PRESS", "RELEASE"), 0),
                            (lambda ui: self.key(ui, "y", text="y"), None), (lambda ui: self.key(ui, "ESCAPE"), None),
                            (lambda ui: (self.mouse(ui, 50, 160, "PRESS"), self.mouse(ui, 150, 160, "RELEASE")), None),
                            (lambda ui: (self.key(ui, "PAGE_DOWN"), self.key(ui, "PAGE_DOWN"), self.key(ui, "ENTER")), 0),
                            (lambda ui: (self.key(ui, "TAB"), self.key(ui, "ENTER", "REPEAT")), None)):
            ui = self.approval()
            act(ui)
            self.assertEqual(ui.answer, answer)

    def test_what_was_typed_before_the_card_showed_does_not_answer_it(self):
        ui = self.approval()
        ui.armed = time.monotonic() + 60
        for name in ("TAB", "ENTER"):
            self.key(ui, name)
        self.mouse(ui, 150, 160, "PRESS", "RELEASE")
        self.assertEqual((ui.answer, ui.chosen, ui.left), (None, "no", False))
        self.key(ui, "ESCAPE")
        self.assertTrue(ui.left)

    def test_the_end_of_a_long_command_is_seen_before_it_is_approved(self):
        for first in (lambda ui: self.mouse(ui, 150, 160, "PRESS", "RELEASE"), lambda ui: self.key(ui, "TAB")):
            ui = self.approval()
            ui.seen, ui.last, ui.page_lines = False, 30, 9
            first(ui)
            self.assertEqual((ui.answer, ui.top, ui.chosen), (None, 30, "yes"))

    def test_a_paste_of_two_lines_is_kept_and_is_no_answer(self):
        ui = self.card(kind="ask", title="Branch name")
        ui.on_text("one\ntwo", True)
        self.assertEqual((ui.line.text, ui.answer, ui.left), ("one two", None, False))
        for name in ("HOME", "DELETE", "END", "BACKSPACE", "LEFT"):
            self.key(ui, name)
        ui.on_text("X")
        self.key(ui, "ENTER")
        self.assertEqual(ui.answer, "ne tXw")

    def test_a_command_folds_without_losing_a_character(self):
        import kittymux_palette as P
        for text in ("sh -c 'echo one   two; rm -rf x'", "a" * 95 + " end", "日本語 " * 12, ""):
            for width in (2, 7, 20, 200):
                lines = P.fold(text, width)
                self.assertEqual("".join(lines), text)
                self.assertLessEqual(max(P.wide(line.rstrip()) for line in lines), max(2, width))

    def test_the_approval_card_shows_the_end_and_keeps_its_buttons_in_any_window(self):
        import kittymux_askpx as AP
        import kittymux_theme as T
        pal = T.from_colors({})
        command = "sh -c '" + "echo part; " * 60 + "true # end'"
        for room in ((900, 700), (900, 300), (250, 500), (180, 260)):
            for scale in (1, 1.33):
                first = AP.review("Run it?", "Runs as you.", command, ["Folder: ~/app", "It can see: this folder"], "Approve and run", "Cancel", pal, room, scale)
                last = AP.review("Run it?", "Runs as you.", command, ["Folder: ~/app"], "Approve and run", "Cancel", pal, room, scale, scroll=10 ** 6)
                self.assertGreater(first.last, 0)
                self.assertEqual(last.scroll, last.last)
                self.assertEqual([h[4] for h in first.hits], ["more", "no", "yes"])
                self.assertTrue(all(h[2] <= first.width and h[3] <= first.height for h in first.hits))
                from tests.pictures import read_png
                picture = read_png(first.png)
                pixel = lambda y: bytes(picture.get_data()[y * picture.get_stride() + first.width // 2 * 4:][:4])           # noqa: E731,B023
                self.assertEqual(pixel(0), pixel(first.height - 1))                                  # the lower border is whole
                approve = first.hits[-1]
                pt = AP._measure(scale, pal, None)
                self.assertGreaterEqual((approve[2] - approve[0]) / scale + 1, min(first.width / scale - 2 * AP.PAD,
                                                                                         AP._need(pt, "Approve and run")))      # never "Approve a…"

    def text_card(self, ui, refuse):
        """What is on screen after the painter refused the picture (`refuse`), or where there never was one."""
        import types
        import kittymux_askpx as AP
        import kittymux_cardpx as CP
        import kittymux_theme as T
        del ui.draw_screen
        out, no = [], CP.dp.Error("no")
        ui.px, ui.viewport, ui.pal, ui.seen = refuse, [800, 640, 1, 0, 0], T.from_colors({"background": 0, "foreground": 0xFFFFFF}), False
        ui.screen_size = types.SimpleNamespace(cols=60, rows=18, cell_width=10, cell_height=20, width=600, height=360)
        ui.write, ui.flush, ui.font_pt = lambda s: out.append(s if isinstance(s, str) else s.decode()), lambda: None, 12
        with patch.object(CP, "render", side_effect=no), patch.object(AP, "review", side_effect=no), patch.object(AP, "field", side_effect=no):
            ui._relist()
            ui.draw_screen()
        self.assertEqual((ui.px, ui.viewport), (False, None))
        return re.sub(r"\x1b\[[0-9;:]*m", "", "".join(out))

    def test_a_question_the_painter_refuses_is_asked_in_text(self):
        for refuse in (True, False):
            for request, words in ((dict(kind="ask", title="Branch name"), "Branch name"), (dict(kind="pick", title="Which one?", choices=["one", "two"]), "two"),
                                   (dict(kind="approve", title="Run it?", line="Runs as you.", command="rm \u202e\u3164x", facts=["Folder: ~"], yes="Approve and run"), "rm ⟨U+202E⟩⟨U+3164⟩x")):
                with self.subTest(kind=request["kind"], refuse=refuse):
                    ui = self.card(**request)
                    shown = self.text_card(ui, refuse)
                    self.assertIn(words, shown)
                    self.assertNotIn("\u202e", shown)
                    if request["kind"] == "approve":
                        self.assertIn("Approve and run", shown)
                        self.assertEqual((ui.seen, ui.chosen), (True, "no"))

    def test_a_long_command_in_text_is_read_to_its_end_before_it_is_approved(self):
        ui = self.card(kind="approve", title="Run it?", line="Runs as you.", command="echo part; " * 200 + "the-end", facts=[], yes="Approve and run")
        self.assertNotIn("the-end", self.text_card(ui, True))
        self.assertFalse(ui.seen)
        ui.armed = time.monotonic() - 1
        self.key(ui, "TAB")
        self.key(ui, "ENTER")
        self.assertEqual((ui.seen, ui.answer), (False, None))              # the end is asked for, and not on screen yet
        ui.draw_screen()
        self.key(ui, "ENTER")
        self.assertEqual((ui.seen, ui.answer), (True, 1))

    def above(self):
        from tests.test_modal import AboveTests
        card = AboveTests()
        self.addCleanup(card.doCleanups)
        return card

    def test_hovering_never_moves_what_enter_does_where_a_row_approves_closes_or_ends_something(self):
        for page in ("request", "tab", "forwards", "project"):
            with self.subTest(page=page):
                ui, queue, drawn, move = self.above().hovering(page)
                move(7)
                queue.pop()()
                self.assertEqual((ui.cur.index, ui.hot, drawn), (0, 7, [0]))      # lit up, not picked

    def test_plain_card_hover_tracks_help_without_changing_enter(self):
        ui, queue, drawn, _ = self.above().hovering("request")
        ui.viewport, ui.px = None, False
        ui.on_mouse_move(SimpleNamespace(pixel_x=60, pixel_y=37, cell_x=60, cell_y=37))
        self.assertEqual((ui.cur.index, ui.hot), (0, 1))
        queue.pop()()
        self.assertEqual(drawn, [0])

    def test_a_long_request_must_be_read_to_its_end_and_a_change_resets_review(self):
        ui, show, _, _ = self.above().asking()
        ui._request_room = lambda: (30, 8)
        show(what="Run: " + "a" * 400)
        titles = lambda: [row["title"] for row in ui.shown]
        self.assertNotIn("Allow", titles())
        self.assertTrue(any(t.startswith("Next") for t in titles()))
        for _ in range(10):
            if "Allow" in titles():
                break
            ui.on_key_event(SimpleNamespace(type="press", key="PAGE_DOWN", mods=0, text=""))
        self.assertIn("Allow", titles())
        self.assertEqual(ui.shown[ui.cur.index]["title"], "Go to its pane")
        show(what="Run: " + "b" * 400)
        self.assertNotIn("Allow", titles())
        self.assertTrue(titles()[0].startswith("Run:"))

    def request_page(self):
        import types
        p = self.mod.Palette("request", {})
        p.px, p.font_pt, p.flush = True, 14.5, lambda: None
        p.screen_size = types.SimpleNamespace(cols=80, rows=24, cell_width=11, cell_height=25, width=880, height=600)
        self.addCleanup(setattr, self.mod, "_window_placement", self.mod._window_placement)
        self.mod._window_placement = lambda _wide: (0, 0, 1.0)
        return p

    def test_an_answer_page_the_painter_refuses_is_read_in_text_and_allowed_at_its_end(self):
        """Never an empty card, and no Allow before the last word: the text page wraps the request again for its own size."""
        import kittymux_cardpx as CP
        import kittymux_theme as T
        p = self.request_page()
        p.pal, wrote = T.from_colors({"background": 0, "foreground": 0xFFFFFF}), []
        p.write = lambda s: wrote.append(s if isinstance(s, str) else s.decode())
        held = {"agent": "claude", "what": "Run: start \u202e\u3164" + "word " * 300 + "the-end", "cwd": "/srv/web", "id": "0" * 16}
        p.data["request"] = {"offer": {"agent": "claude", "request": held, "menu": "", "state": "waiting"}, "plan": None, "since": 0.0}
        p.arg = {"id": "1", "body": "", "pid": 1, "w": "1", "agent": "claude", "tab": "claude"}
        with patch.object(CP, "render", side_effect=CP.dp.Error("no")):
            p._rebuild()
        seen = lambda: re.sub(r"\x1b\[[0-9;:]*m", "", "".join(wrote))                     # noqa: E731
        offered = lambda: [it["title"] for it in p.shown if it["action"]]                 # noqa: E731
        self.assertFalse(p.px)
        for words in ("Claude", "start ⟨U+202E⟩⟨U+3164⟩word", "Go to its pane", "Next page"):
            self.assertIn(words, seen())
        self.assertNotIn("Allow", offered())
        self.assertEqual(p.shown[p.cur.index]["title"], "Go to its pane")
        for _ in range(60):
            if not any(t.startswith("Next page") for t in offered()):
                break
            self.assertNotIn("Allow", offered())
            p.data["request"]["page"] = p.data["request"].get("page", 0) + 1
            wrote.clear()
            p._rebuild()
        self.assertIn("Allow", offered())
        self.assertIn("in /srv/web", seen())

    def test_the_card_names_an_agent_as_the_sidebar_does(self):
        for agent, tab, words in (("claude", "claude", "Claude"), ("claude", "", "Claude"), ("codex", "codex", "Codex"), ("agy", "agy", "Antigravity"),
                                  ("claude", "Fix the sync test", "Fix the sync test"), ("", "claude notes", "claude notes")):
            p = self.request_page()
            p.arg = {"id": "1", "pid": 1, "w": "1", "agent": agent, "tab": tab}
            self.assertEqual(self.mod.AC.title(p), words)

    def test_your_actions_are_a_group_of_their_own_above_close(self):
        import kittymux_pages as PG
        import kittymux_palette as P
        got = dict(id=3, title="Tab", muted=False)
        mine = [P._item("Your actions", "Deploy", action=dict(op="custom", name="deploy", tab=3))]
        rows = PG.tab(got, mine)
        self.assertEqual([r["title"] for r in rows][-2:], ["Deploy", "Close"])
        self.assertEqual([r["divider"] for r in rows[-2:]], [True, True])
        rows = PG.sidebar_menu(dict(got, floating=False, float=True, zoom=True, folder=""), pane=True, mine=mine)
        self.assertEqual([r["title"] for r in rows[-2:]], ["Deploy", "Close pane"])
        self.assertEqual(PG.tab(got)[-1]["title"], "Close")

    def test_an_action_of_yours_is_named_and_placed_or_refused(self):
        import kittymux_palette as P
        for a in ({"name": "../project", "tab": 0}, {"name": "sample", "tab": True}, {"name": "sample", "tab": -1}, {"name": ["run"], "tab": 1}):
            self.assertIsNone(P.validate_action({"op": "custom", **a}), a)


if __name__ == "__main__":
    unittest.main()
