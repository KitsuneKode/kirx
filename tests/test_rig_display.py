"""A test screen must never take the display of the person's desktop (see tests/xvfb.sh)."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PICK = ROOT / "tests/xvfb.sh"


class Display(unittest.TestCase):
    def test_no_rig_lets_xvfb_choose(self):
        scripts = [*ROOT.glob("tests/*.sh"), *ROOT.glob("tests/*.bash"), *ROOT.glob("tests/*.py"), *ROOT.glob("tools/*.sh"), *ROOT.glob("tools/*.py")]
        loose = [p.name for p in scripts if "-displayfd" in p.read_text(errors="replace")
                 and p not in (PICK, Path(__file__).resolve())]
        self.assertEqual(loose, [])

    def test_picks_an_explicit_high_display(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp, "Xvfb")
            fake.write_text('#!/bin/sh\necho "$@"\n')
            fake.chmod(0o700)
            env = dict(os.environ, PATH=f"{tmp}:{os.environ['PATH']}")
            got = subprocess.check_output(["bash", PICK, "-noreset", "-screen", "0", "10x10x24"], env=env, text=True).split()
        self.assertRegex(got[0], r"^:[1-9]\d{3}$")
        self.assertEqual(got[1:], ["-displayfd", "3", "-noreset", "-screen", "0", "10x10x24"])


if __name__ == "__main__":
    unittest.main()
