"""One list of hook payloads for both status helpers: the shell fallback always, the Rust one wherever it is built."""
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT / "tests/fixtures/status-payloads.json").read_text())
SHELL = ["bash", str(ROOT / "lib/mux-status.sh")]
RUST = ROOT / "native/target/release/kirx-status"


def report(cmd, case, stdin):
    """(status, msg) the helper would send, or ("", "") for a payload that says nothing about the pane."""
    data = json.dumps(case["payload"])
    args = [*cmd, "--print", case["state"], *([] if stdin else [data])]
    p = subprocess.run(args, input=data if stdin else "", capture_output=True, text=True, timeout=5)
    sent = {k: base64.b64decode(v).decode() for k, v in re.findall(r"SetUserVar=(\w+)=([^\a]*)\a", p.stdout)}
    return p.returncode, sent.get("kittymux_status", ""), sent.get("kittymux_msg", "")


def abi():
    guard = re.search(r"\$abi == (status-\d+)", (ROOT / "bin/mux-status").read_text())
    return guard[1]


class StatusPayloads(unittest.TestCase):
    def check(self, cmd):
        for case in CASES:
            # A payload argument must start with "{" (Codex notify); anything else arrives on stdin.
            for stdin in (True, False) if isinstance(case["payload"], dict) else (True,):
                with self.subTest(case=case["name"], stdin=stdin):
                    self.assertEqual(report(cmd, case, stdin), (0, case.get("status", ""), case.get("msg", "")))

    def test_shell(self):
        # Model the minimal install even on CI machines with jq on PATH.
        with tempfile.TemporaryDirectory() as tools:
            for name in ("bash", "python3", "timeout", "head", "sed", "tr", "cut", "base64"):
                Path(tools, name).symlink_to(shutil.which(name))
            with mock.patch.dict(os.environ, PATH=tools):
                self.check(SHELL)

    def test_rust(self):
        if not RUST.is_file():
            self.skipTest("the Rust helper is not built")
        if subprocess.check_output([RUST, "--kirx-abi"], text=True, env=dict(os.environ)).strip() != abi():
            self.skipTest("the built Rust helper is older than this checkout, and bin/mux-status does not use it: rebuild it")
        self.check([str(RUST)])


if __name__ == "__main__":
    unittest.main()
