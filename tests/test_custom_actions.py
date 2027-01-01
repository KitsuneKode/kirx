"""No kitty needed. Never borrow a real config, approval or terminal."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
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
        for raw in ("[", "[null]", '[{"name":"../test"}]', "[" * 1500):
            index.write_text(raw)
            self.assertEqual(menu.items(index.parent), [])
        index.unlink()
        os.mkfifo(index)
        self.assertEqual(menu.items(index.parent), [])

    def test_clashes_with_template_user_and_another_action(self):
        self.cli("new", "sample")
        cfg = self.home / "kitty"
        cfg.mkdir(exist_ok=True)
        (cfg / "kitty.conf").write_text("map alt+ctrl+f8 quit\n")
        manifest = self.folder / "action.toml"
        text = manifest.read_text()
        for chord in ("ctrl+alt+f8", "alt+ctrl+t"):
            manifest.write_text(text + f'key = "{chord}"\n')
            self.assertIn("key unavailable", self.cli("check", code=1)["actions"][0]["error"])
        self.cli("new", "other")
        for folder in self.folder.parent.iterdir():
            (folder / "action.toml").write_text(text + 'key = "ctrl+alt+f9"\n')
        self.assertTrue(all(a.get("error") for a in self.cli("check", code=1)["actions"]))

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
        self.assertEqual(action_runner.execute(self.home, ["sleep", "10"], {}, timeout=.05)[0], 124)

    def test_review_covers_every_file_and_refuses_mid_prompt_changes(self):
        from kirx_cli import custom
        self.cli("new", "sample")
        other = self.folder / ".hidden"
        pane = {"id": 5, "cwd": str(self.home)}
        with patch.object(custom, "STATE", str(self.home / "state")), patch.object(custom.files, "STATE", str(self.home / "state")), \
                patch.object(custom, "_own_kitty_socket", return_value="unix:/example-42"), \
                patch.object(custom, "target", return_value=(3, pane)), patch.object(custom, "ask_card", return_value=(0, 1)) as ask:
            for _ in range(2):
                self.assertEqual(custom.invoke("sample", "script")[0], 0)
            ask.assert_called_once()
            self.assertIn("No sandbox", str(ask.call_args))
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

    def test_existing_hyprland_conflict_check(self):
        from kirx_cli import custom
        os.environ["HYPRLAND_INSTANCE_SIGNATURE"] = "fixture"
        binds = json.dumps([dict(modmask=5, key="F8")])
        with patch.object(custom, "CFG", str(self.home)), patch.object(custom, "_run", return_value=(0, binds)):
            self.assertIn("shift+ctrl+f8", custom.clashes([dict(key="shift+ctrl+f8")]))

    def test_native_executable_receives_json_and_literal_args(self):
        from kirx_cli import action_files, action_runner
        self.cli("new", "sample")
        (self.folder / "action.toml").write_text('title = "Script"\nrun = ["./run", "$(exit 1)"]')
        script = self.folder / "run"
        script.write_text('#!/bin/sh\ncat\necho "$1"\nexit 7\n')
        script.chmod(0o700)
        a, contents = action_files.inspect("sample")
        action_files.unpack(contents, self.home / "files")
        import io
        output = io.StringIO()
        with patch("sys.stdout", output):
            result = action_runner.execute(self.home, a["run"], {"tab_id": 42}, visible=True)
        self.assertEqual(result, (7, "$(exit 1)"))
        self.assertEqual(json.loads(output.getvalue().splitlines()[0]), {"tab_id": 42})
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

    def test_conditional_or_sequence_prefix_is_reserved(self):
        self.cli("new", "sample")
        cfg = self.home / "kitty"
        cfg.mkdir(exist_ok=True)
        with (self.folder / "action.toml").open("a") as f:
            f.write('key = "ctrl+shift+f8"\n')
        for prefix in ("--when-focus-on title:example shift+ctrl+f8", "ctrl+shift+f8>t"):
            (cfg / "kitty.conf").write_text(f"map {prefix} quit\n")
            self.cli("check", code=1)

    def test_approval_uses_the_cards_measured_width(self):
        import kittymux_question

        class Card:
            def __init__(self, page):
                self.page = page

            def _request_room(self):
                return 23, 10

        folder = self.home / "question-abcdefgh"
        folder.mkdir()
        command = '["/usr/bin/python3","hello.py"]'
        lines = ["Runs as you. No sandbox.", command]
        (folder / "request").write_text(json.dumps(dict(kind="approve", lines=lines)))
        rows = kittymux_question.dialog(Card, self.home, folder.name)._list()
        self.assertEqual(rows[0]["action"], {"choice": 0})
        self.assertEqual(rows[-1]["action"], {"choice": 1})
        self.assertNotIn(".", [r["title"] for r in rows])
        self.assertEqual("".join(r["title"] for r in rows[-3:-1]), command)
