import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_palette as palette
import kittymux_projects as plans
import kittymux_setups as setups
import kittymux_forks as forks


class NamedPlans(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.plan = plans.capture(dict(windows=[dict(id=1, cwd=tmp.name, cmdline=["claude", "--token", "sbp_" + "x"*24])]))
        self.file = setups.save(self.state, "lake", self.plan)

    def test_changed_content_needs_review_and_launch_uses_reviewed_bytes(self):
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("token", self.file.read_text())
        self.assertEqual(setups.read(self.state, "lake").plan, self.plan)
        self.assertTrue(setups.read(self.state, "lake").approved)
        prompt = 'check "$HOME" $(id) ; echo hello'
        self.plan["panes"][0]["prompt"] = prompt
        self.file.write_text(json.dumps(self.plan))
        review = setups.read(self.state, "lake")
        self.assertFalse(review.approved)
        self.assertEqual(review.plan["panes"][0]["argv"], ["claude", prompt])
        review.approve()
        self.assertTrue(setups.read(self.state, "lake").approved)
        self.file.write_text(self.file.read_text().replace("hello", "else"))
        self.assertFalse(setups.read(self.state, "lake").approved)
        self.assertEqual(review.plan["panes"][0]["argv"][-1], prompt)

    def test_a_rex_pane_is_refused_and_not_saved_as_its_client(self):
        from types import SimpleNamespace
        from kirx_cli import projects
        import kittymux_rexclient as RC
        wins = [dict(id=1, cwd="/tmp", cmdline=["sh"]), dict(id=2, cwd="/tmp", cmdline=["python3", "kittymux", "rex", "attach"], user_vars={RC.VAR_BLOCK: "b1"})]
        with patch.object(projects, "STATE", str(self.state)), self.assertRaisesRegex(ValueError, "Pane 2 runs in Rex"):
            projects._save(SimpleNamespace(tab=dict(windows=wins, layout="grid"), window_id=1), "river", 9)
        self.assertEqual(setups.names(self.state), ["lake"])

    def test_unsafe_files(self):
        for name in ("../x", "-flag", "x/y", "a;b", "x\n", "a"*100):
            with self.assertRaises(ValueError):
                setups.save(self.state, name, self.plan)
            self.assertIsNone(palette.validate_action(dict(op="setup", name=name)))
        for patch_ in [dict(argv=["sh", "-c", "id"]), dict(argv=["sh"], prompt="hello"), dict(prompt="-p"),
                       dict(cwd="/a\n"), dict(anchor=True), dict(bias=101), dict(prompt="@selection"),
                       dict(argv=["../x"]), dict(argv=["--help"]), dict(env={}), dict(argv="sh"), dict(argv=[{}])]:
            self.file.write_text(json.dumps(dict(self.plan, panes=[dict(self.plan["panes"][0], **patch_)])))
            with self.assertRaises(ValueError, msg=str(patch_)):
                setups.read(self.state, "lake")
        self.file.write_text("["*2000)
        with self.assertRaises(ValueError):
            setups.read(self.state, "lake")
        self.file.unlink()
        self.file.symlink_to("/dev/null")
        with self.assertRaises((OSError, ValueError)):
            setups.read(self.state, "lake")

    def test_capture_runtime_agent_without_its_arguments(self):
        pane = dict(id=1, cwd=str(self.state), cmdline=["node", "/bin/codex", "--token", "private"])
        self.assertEqual(plans.capture(dict(windows=[pane]))["panes"][0]["argv"], ["codex"])

    def test_existing_names_oversize_and_duplicate_keys_are_refused(self):
        with self.assertRaisesRegex(ValueError, "already exists"):
            setups.save(self.state, "lake", self.plan)
        with self.assertRaisesRegex(ValueError, "No setup"):
            setups.read(self.state, "absent")
        self.file.write_bytes(b" " * (plans.MAX_BYTES + 1))
        with self.assertRaises(ValueError):
            setups.read(self.state, "lake")
        self.file.write_text('{"panes":[],"panes":' + json.dumps(self.plan["panes"]) + ',"layout":"splits"}')
        with self.assertRaises(ValueError):
            setups.read(self.state, "lake")


class Forks(unittest.TestCase):
    sid = "0a1b2c3d-0000-4000-8000-000000000001"

    def pane(self, agent):
        return dict(id=2, cwd="/tmp", foreground_processes=[dict(pid=55, cmdline=[agent, "do not repeat"])])

    def test_parent_id_is_not_the_session_to_restore(self):
        definitions = forks.resume.load_agents(Path(__file__).resolve().parents[1] / "assets/resume-agents.json")
        child = self.sid[:-1] + "2"
        for name, args, expected in (("claude", ["--resume", self.sid, "--fork-session"], ["--resume", child]),
                                     ("codex", ["fork", self.sid], ["resume", child])):
            with self.subTest(agent=name):
                argv = [name, *args]
                self.assertIsNone(forks.resume.argv_session_id(definitions[name], argv))
                self.assertEqual(forks.resume.resume_argv(definitions[name], argv, child, "exact"), [name, *expected])

    def test_exact_live_id_only(self):
        with patch.object(forks.resume, "claude_session", return_value=dict(id=self.sid)), \
                patch.object(forks.resume, "open_session_ids", return_value=[self.sid]), \
                patch.object(forks, "supported", return_value=True):
            self.assertEqual(forks.resolve(self.pane("claude")).args, ["--resume", self.sid, "--fork-session"])
            self.assertEqual(forks.resolve(self.pane("codex")).args, ["fork", self.sid])
            self.assertIsNone(forks.resolve(self.pane("gemini")))
            with patch.object(forks, "supported", return_value=False):
                self.assertIsNone(forks.resolve(self.pane("claude")))
            with patch.object(forks.resume, "open_session_ids", return_value=[self.sid, self.sid]):
                self.assertIsNone(forks.resolve(self.pane("codex")))
            with patch.object(forks.resume, "claude_session", return_value=None):
                pane = self.pane("claude")
                pane["foreground_processes"][0]["cmdline"] = ["claude", "--resume", self.sid, "--fork-session"]
                self.assertIsNone(forks.resolve(pane))

    def test_palette_uses_executable_cache_and_warns_about_busy_claude(self):
        import os
        import subprocess
        import kittymux_projectcard as card
        with tempfile.TemporaryDirectory() as state, patch.object(forks.resume, "claude_session", return_value=dict(id=self.sid, status="busy")):
            exe = Path(state, "claude")
            exe.touch(mode=0o700)
            pane = self.pane("claude")
            with patch.dict(os.environ, PATH=state), patch.object(forks.subprocess, "run") as run:
                run.return_value = subprocess.CompletedProcess([], 0, b"--resume --fork-session", b"")
                rows = card.context_rows([], pane, state)
                run.assert_not_called()
                self.assertIn("busy", palette.filter_items(rows, "fork")[0]["right"].lower())
                self.assertTrue(forks.resolve(pane, state))
                self.assertTrue(forks.resolve(pane, state))
                self.assertEqual(run.call_count, 1)
                os.utime(exe, ns=(1, 1))
                run.return_value = subprocess.CompletedProcess([], 0, b"no flags", b"")
                self.assertIsNone(forks.resolve(pane, state))
                self.assertIn("Fork conversation", str(card.context_rows([], pane, state)))
                self.assertEqual(run.call_count, 2)
                run.return_value = subprocess.CompletedProcess([], 0, b"--resume --fork-session", b"")
                self.assertTrue(forks.resolve(pane, state))  # changed CLI behind an unchanged shim
                self.assertEqual(run.call_count, 3)

    def test_unicode_input_is_not_truncated(self):
        from kirx_cli import projects
        import io
        value = "größe-" + "a"*130
        stream = io.BytesIO((value + "\n").encode())
        with patch.object(projects.sys, "stdin"), patch.object(projects.sys, "stdout"), \
                patch.object(projects.termios, "tcgetattr"), patch.object(projects.termios, "tcsetattr"), \
                patch.object(projects.tty, "setcbreak"), patch.object(projects.os, "read", side_effect=lambda fd,n: stream.read(n)):
            self.assertEqual(projects._ask("Name"), value)
