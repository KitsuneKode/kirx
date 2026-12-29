"""Tests for kittymux_skill, `kittymux skill`, `kittymux tabs`, and `kittymux settings preset pixel`."""
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import kittymux_skill as SK  # noqa: E402


def load_cli():
    loader = importlib.machinery.SourceFileLoader("kittymux_skill_cli_test", str(ROOT / "bin" / "kittymux"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class SkillTests(unittest.TestCase):
    def test_profiles_project_and_conflicts(self):
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {"HOME": home,
                "CLAUDE_CONFIG_DIR": home + "/cc", "CODEX_HOME": home + "/cx"}, clear=True):
            cli = load_cli()
            def run(*args, expected=0):
                with redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(cli.skill_cmd([*args, "--json"]), expected)
                return json.loads(out.getvalue())

            root = Path(home)
            run("setup", "--dry-run")
            self.assertEqual(list(root.iterdir()), [])
            run("--install")
            for base in ("cc", "cx", ".agents", ".config/opencode"):
                path = root / base / "skills/kirx/SKILL.md"
                self.assertIn("kirx skill show", path.read_text())
            stamp = path.stat().st_mtime_ns
            run("setup")
            self.assertEqual(path.stat().st_mtime_ns, stamp)
            path.write_bytes(b"\xff")
            run("status", expected=1)
            run("--remove", expected=1)
            self.assertEqual(path.read_bytes(), b"\xff")
            run("setup", "--agent", "codex", "--project", home + "/project")
            self.assertTrue((root / "project/.agents/skills/kirx/SKILL.md").exists())
            self.assertFalse((root / "cx/skills/kirx/SKILL.md").exists())

    def test_migrate_only_after_successful_setup(self):
        import hashlib
        data = b"original managed body"
        with tempfile.TemporaryDirectory() as home, patch.object(SK, "LEGACY", hashlib.sha256(data).hexdigest()):
            project = Path(home)
            base = project / ".claude/skills"
            old = base / "kittymux/SKILL.md"
            new = base / "kirx/SKILL.md"
            old.parent.mkdir(parents=True)
            old.write_bytes(data)
            new.parent.mkdir()
            new.write_text("mine")
            SK.manage("setup", "claude", project, False)
            self.assertEqual(old.read_bytes(), data)
            self.assertEqual(new.read_text(), "mine")
            new.unlink()
            SK.manage("setup", "claude", project, True)
            self.assertTrue(old.exists())
            self.assertFalse(new.exists())
            SK.manage("setup", "claude", project, False)
            self.assertFalse(old.exists())
            self.assertEqual(new.read_text(), SK.SKILL_MD)
            new.write_text(SK.SKILL_MD + "local additions")
            self.assertEqual(SK.manage("remove", "claude", project, False)[0]["status"], "conflict")
            self.assertTrue(new.exists())

    def test_symlinks_and_custom_legacy_are_conflicts(self):
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            path = root / ".claude/skills"
            path.mkdir(parents=True)
            (path / "kirx").symlink_to(root)
            old = path / "kittymux/SKILL.md"
            old.parent.mkdir()
            old.write_text("mine")
            rows = SK.manage("setup", "claude", root, False)
            self.assertTrue(all(r["status"] == "conflict" for r in rows))
            self.assertFalse((root / "SKILL.md").exists())
            self.assertEqual(old.read_text(), "mine")

    def test_a_linked_home_profile_is_the_users_choice_but_a_linked_project_is_not(self):
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            (root / "dotfiles").mkdir()
            (root / ".codex").symlink_to(root / "dotfiles")
            with patch.dict(os.environ, {"HOME": home}, clear=True):
                self.assertEqual([r["status"] for r in SK.manage("setup", "codex", None, False)], ["installed"])
                self.assertEqual((root / "dotfiles/skills/kirx/SKILL.md").read_text(), SK.SKILL_MD)
                self.assertEqual([r["status"] for r in SK.manage("remove", "codex", None, False)], ["removed"])
            (root / ".claude").symlink_to(root / "dotfiles")
            self.assertEqual({r["status"] for r in SK.manage("setup", "claude", root, False)}, {"conflict"})
            self.assertFalse((root / "dotfiles/skills/kirx").exists())

    def test_load_live_tabs_drops_dead_pids(self):
        with tempfile.TemporaryDirectory() as sdir:
            doc = {
                "version": 1,
                "windows": [
                    {"kitty_pid": os.getpid(), "host": "devbox", "tabs": [{"title": "api", "state": "working"}]},
                    {"kitty_pid": 99999999, "host": "gone", "tabs": [{"title": "old", "state": "idle"}]},
                ],
            }
            (Path(sdir) / "tabs.json").write_text(json.dumps(doc), encoding="utf-8")
            live = SK.load_live_tabs(sdir)
            self.assertEqual(len(live), 1)
            self.assertEqual(live[0]["host"], "devbox")


class PixelPresetAndTabsCLITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = load_cli()

    def test_tabs_cmd_json_outputs_live_snapshot(self):
        with tempfile.TemporaryDirectory() as sdir, patch.dict(os.environ, {"KITTYMUX_STATE": sdir}, clear=False):
            doc = {"version": 1, "windows": [{"kitty_pid": os.getpid(), "host": "devbox", "tabs": [{"title": "web", "state": "waiting"}]}]}
            (Path(sdir) / "tabs.json").write_text(json.dumps(doc), encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = self.cli.tabs_cmd(["--json"])
            self.assertEqual(rc, 0)
            parsed = json.loads(buf.getvalue())
            self.assertEqual(parsed["windows"][0]["tabs"][0]["title"], "web")

    def test_skill_cmd_print_outputs_skill_markdown(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = self.cli.skill_cmd(["--print"])
        self.assertEqual(rc, 0)
        self.assertIn("kirx tabs --json", buf.getvalue())
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(self.cli.skill_cmd(["--bogus"]), 2)


class ContextTests(unittest.TestCase):
    def test_profile_hook_round_trip(self):
        cli = load_cli()
        for env, filename, flags in (("CODEX_HOME", "hooks.json", ["--codex"]),
                                     ("CLAUDE_CONFIG_DIR", "settings.json", [])):
            with self.subTest(env=env), tempfile.TemporaryDirectory() as home, \
                    patch.dict(os.environ, {env: home + "/profile", "HOME": home}, clear=True), \
                    redirect_stdout(io.StringIO()):
                path = Path(home) / "profile" / filename
                self.assertEqual(cli.hooks([*flags, "--install"]), 0)
                self.assertEqual(cli.hooks([*flags, "--install"]), 0)
                self.assertEqual(len(json.loads(path.read_text())["hooks"]["SessionStart"]), 1)
                self.assertEqual(cli.hooks([*flags, "--remove"]), 0)
                self.assertEqual(json.loads(path.read_text()), {})
                self.assertEqual(len(list(path.parent.glob("*.bak-kittymux-*"))), 1)

    def test_private_snapshot_only(self):
        import subprocess
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "KITTYMUX_STATE": home, "KITTY_PID": str(os.getpid()), "KITTY_WINDOW_ID": "4"}
            def context():
                return subprocess.check_output([ROOT / "bin/mux-context"], env=env, text=True)
            self.assertEqual(context(), "")
            path = Path(home) / "tabs.json"
            path.write_text(json.dumps({"windows": [{"kitty_pid": os.getpid(), "tabs": [
                {"tab_id": 3, "members": [{"window_id": 4}, {"window_id": 5, "title": "untrusted"},
                                          {"window_id": 6, "kind": "dock"}]}]}]}))
            message = context()
            self.assertIn(f"kitty:{os.getpid()}:4", message)
            self.assertIn(f"kitty:{os.getpid()}:5", message)
            self.assertIn("tab 3", message)
            self.assertNotIn("untrusted", message)
            self.assertNotIn(f"kitty:{os.getpid()}:6", message)
            path.write_text("{")
            self.assertEqual(context(), "")


if __name__ == "__main__":
    unittest.main()
