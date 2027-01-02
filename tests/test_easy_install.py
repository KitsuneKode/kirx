import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Install(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        home = Path(t.name)
        self.cfg = home / ".config/kitty"
        self.cfg.mkdir(parents=True)
        self.conf = self.cfg / "kitty.conf"
        self.cmd = home / ".local/bin/kirx"
        for name, body in (("kitty", 'echo "kitty 0.51.1"'), ("cargo", "exit 1"), ("fc-cache", "exit 0")):
            path = home / name
            path.write_text("#!/bin/sh\n" + body + "\n")
            path.chmod(0o755)
        self.env = dict(HOME=t.name, KITTYMUX_SOCKET_DIRS=t.name, REX_AUTOSTART="0",
                        PATH=f"{home}:{self.cmd.parent}:{os.environ['PATH']}")

    def call(self, *cmd):
        return subprocess.check_output(cmd, env=self.env, text=True, timeout=5)

    def test_restore_symlink_and_exact_bytes(self):
        original = self.cfg.parent / "custom.conf"
        before = b"font_size 12\r\n\n\n# last line"
        original.write_bytes(before)
        self.conf.symlink_to(original)
        self.call(ROOT / "install.sh")
        self.assertTrue(self.conf.is_symlink())
        self.assertTrue(original.read_bytes().startswith(before))
        stamp = original.stat().st_mtime_ns
        self.call(ROOT / "install.sh")
        self.assertEqual(stamp, original.stat().st_mtime_ns)
        self.assertEqual(len(list(self.cfg.glob("kitty.conf.bak.*"))), 1)
        self.call(self.cmd, "uninstall", "--yes")
        self.assertEqual(original.read_bytes(), before)

    def test_defaults_doctor_and_later_edit(self):
        self.call(ROOT / "install.sh")
        self.assertIn("allow_remote_control socket-only", self.conf.read_text())
        self.assertIn("tab_bar_edge left", (self.cfg / "include-tab-edge.conf").read_text())
        report = self.call(self.cmd, "doctor")
        self.assertEqual(report.count("Next:"), 1)
        self.assertIn("cards", report)
        self.assertLess(len(report.splitlines()), 10)
        with self.conf.open("a") as f:
            f.write("font_size 13\n")
        self.call(self.cmd, "uninstall", "--yes")
        self.assertEqual(self.conf.read_text(), "font_size 13\n")

    def test_doctor_follows_includes(self):
        self.call(ROOT / "install.sh")
        (self.cfg / "active.conf").write_bytes(self.conf.read_bytes())
        self.conf.write_text("include active.conf\n")
        report = self.call(self.cmd, "doctor")
        self.assertIn("Keys and sidebar linked.", report)
        self.assertNotIn("check kitty.conf", report)
        (self.cfg / "active.conf").write_text("# include kittymux.conf, kittymux_layout.py\n"
                                              f"include {self.cfg}/kittymux-keys.conf\n")
        self.assertNotEqual(subprocess.run([self.cmd, "doctor"], env=self.env, capture_output=True).returncode, 0)

    def test_user_choices_and_config_edits_win(self):
        self.conf.write_text("allow_remote_control no\ntab_bar_edge top\n")
        self.call(ROOT / "install.sh")
        self.assertNotIn("socket-only", self.conf.read_text())
        self.assertEqual((self.cfg / "include-tab-edge.conf").read_text(), "tab_bar_edge top\n")
        import sys
        sys.path.insert(0, str(ROOT / "python"))
        self.addCleanup(sys.path.pop, 0)
        import kittymux_switches as switches
        state = self.cfg.parents[1] / ".local/state/kittymux"
        self.assertTrue(switches.enabled("cards", state, {}))
        switches.set_switch(state, "cards", False)
        self.call(ROOT / "install.sh")
        self.assertFalse(switches.enabled("cards", state, {}))
        changed = self.conf.read_text().replace("# END kirX", "# My own line\n# END kirX")
        self.conf.write_text(changed)
        for cmd in ((ROOT / "install.sh",), (self.cmd, "uninstall", "--yes")):
            self.assertNotEqual(subprocess.run(cmd, env=self.env, capture_output=True).returncode, 0)
            self.assertEqual(self.conf.read_text(), changed)

    def test_no_jq_on_either_status_path(self):
        import shutil
        tools = self.cfg / "tools"
        tools.mkdir()
        for tool in "bash timeout head sed tr cut base64 readlink python3".split():
            (tools / tool).symlink_to(shutil.which(tool))
        for mode in ("python", "native"):
            env = dict(self.env, KIRX_NATIVE_HOOKS=mode, PATH=str(tools))
            out = subprocess.check_output([ROOT / "bin/mux-status", "--print", "done"],
                                          input=b'{"last_assistant_message":"Done. Next?"}', env=env)
            self.assertIn(b"kittymux_msg=TmV4dD8=", out)
            self.assertIn(b"kittymux_status=d2FpdGluZw==", out)

    def test_migrated_checkout_uninstalls_without_dangling_directives(self):
        self.conf.write_text("font_size 12\ninclude /old/kittymux.conf\n"
                             f"include {self.cfg}/kittymux-keys.conf\n"
                             "geninclude /old/python/kittymux_layout.py\n")
        self.call(ROOT / "install.sh")
        self.assertNotIn("/old/", self.conf.read_text())
        self.call(self.cmd, "uninstall", "--yes")
        self.assertEqual(self.conf.read_text(), "font_size 12\n")
