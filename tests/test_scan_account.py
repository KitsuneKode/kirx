"""The scanner reads which account an agent runs under from the agent process's own environment (/proc/<pid>/environ)."""
import os
import subprocess
import sys
import time
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_scan as S  # noqa: E402


class AccountFromProcessTests(unittest.TestCase):
    def run_with(self, env_extra):
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "CODEX_HOME")}
        env.update(env_extra)
        p = subprocess.Popen(["sleep", "30"], env=env)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        want = [f"{k}={v}".encode() for k, v in env_extra.items()]
        for _ in range(200):                      # the child's environment as /proc shows it (a CI runner can hide it); 10 s: a loaded runner execs slowly
            # until the child has exec'd `sleep`, /proc shows the TEST RUNNER's environment (fork copies it): a runner started
            # with CLAUDE_CONFIG_DIR set read as that account (flaky). Wait for the exec and for the exact values.
            try:
                with open(f"/proc/{p.pid}/cmdline", "rb") as f:
                    execd = f.read() == b"sleep\x0030\x00"
                with open(f"/proc/{p.pid}/environ", "rb") as f:
                    items = f.read().split(b"\0")
            except OSError:
                execd, items = False, []
            if execd and all(w in items for w in want):
                break
            time.sleep(0.05)
        else:
            self.skipTest("this machine's /proc does not show a child's environment")
        return types.SimpleNamespace(foreground_processes=[{"pid": p.pid, "cmdline": ["sleep", "30"]}])

    def test_account_lookup_is_cached_and_bounded(self):
        from unittest.mock import patch
        child = types.SimpleNamespace(foreground_processes=[{"pid": 1}], child_fd=1)
        with patch.object(S.os, "tcgetpgrp", side_effect=lambda fd: fd), patch.object(S, "_RT", types.SimpleNamespace()), patch.object(S, "_env_var", return_value="/srv/.claude_alt") as read:
            for _ in range(3):
                self.assertEqual(S._account(child, "claude"), "alt")
            read.assert_called_once()
            for pid in range(2, 400):
                child.child_fd = pid                            # another process group: another agent
                S._account(child, "claude")
            self.assertLessEqual(len(S._RT.accounts), 256)

    def test_without_a_terminal_to_ask_nothing_is_kept(self):
        from unittest.mock import patch
        child = types.SimpleNamespace(foreground_processes=[{"pid": 1}])
        with patch.object(S, "_RT", types.SimpleNamespace()), patch.object(S, "_env_var", side_effect=["/srv/.claude_alt", ""]):
            self.assertEqual([S._account(child, "claude"), S._account(child, "claude")], ["alt", ""])

    def test_a_pane_started_with_another_config_dir_names_its_account(self):
        child = self.run_with({"CLAUDE_CONFIG_DIR": "/srv/agents/.claude_alt"})
        self.assertEqual(S._account(child, "claude"), "alt")

    def test_the_default_or_no_variable_is_no_account(self):
        self.assertEqual(S._account(self.run_with({}), "claude"), "")
        child = self.run_with({"CLAUDE_CONFIG_DIR": os.path.expanduser("~/.claude")})
        self.assertEqual(S._account(child, "claude"), "")

    def test_another_agents_variable_or_a_gone_process_is_no_account(self):
        self.assertEqual(S._account(self.run_with({"CLAUDE_CONFIG_DIR": "/srv/.claude_alt"}), "codex"), "")
        gone = types.SimpleNamespace(foreground_processes=[{"pid": 2 ** 22 + 7}])
        self.assertEqual(S._account(gone, "claude"), "")
        self.assertEqual(S._account(None, "claude"), "")


if __name__ == "__main__":
    unittest.main()
