"""The hidden Hyprland must not be able to reach the real screens, seat, keyboard or session (tests/hyprland.sh)."""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SANDBOX = ROOT / "tests/hyprland.sh"
PRIVATE = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE")}


class HiddenScreen(unittest.TestCase):
    def test_the_sandbox_gives_one_render_node_and_nothing_of_the_session(self):
        code = "\n".join(line for line in SANDBOX.read_text().splitlines() if not line.lstrip().startswith("#"))
        self.assertEqual(re.findall(r"--dev-bind(?:-try)? (\S+)", code), ['"/dev/dri/$node"'])
        for needed in ("--unshare-all", "--die-with-parent", "--new-session", "--clearenv"):
            self.assertIn(needed, code)
        for way_out in ("--share-net", "/dev/input", "/dev/uinput", "/dev/dri/card", "/run/user", "/run/dbus", "seatd.sock", "--ro-bind / "):
            self.assertNotIn(way_out, code)

    def test_no_rig_uses_a_kernel_keyboard(self):
        for path in [*ROOT.glob("tests/*.sh"), *ROOT.glob("tests/hypr/*")]:
            if path.is_file():
                self.assertNotRegex(path.read_text(), r"(?m)^[^#\"/]*\bydotool\b", path.name)

    def test_the_parts_refuse_to_run_outside_it(self):
        env = {k: v for k, v in PRIVATE.items() if k != "KMX_INSIDE"}
        for command in (["python3", ROOT / "tests/hypr/hands.py", "key", "a"], ["bash", ROOT / "tests/hypr/inside.sh", "true"]):
            self.assertNotEqual(subprocess.run(command, env=env, capture_output=True).returncode, 0)

    def test_it_proves_its_isolation_before_hyprland_starts(self):
        with tempfile.TemporaryDirectory() as out:
            got = subprocess.run(["bash", SANDBOX, "-o", out, "--", "true"], env=PRIVATE | {"KMX_PROVE": "only"}, capture_output=True, text=True)
        self.assertEqual(got.returncode, 0, got.stdout + got.stderr)
        if got.stdout.startswith("SKIP"):
            self.skipTest(got.stdout.strip())
        self.assertIn("ok  isolated", got.stdout)
        self.assertNotRegex(got.stdout, r"input|card|nvidia")


if __name__ == "__main__":
    unittest.main()
