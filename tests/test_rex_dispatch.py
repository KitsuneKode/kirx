"""The installed launcher must keep working with or without a native client."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class Dispatch(unittest.TestCase):
    def test_python_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "bin").mkdir()
            launch = base / "bin/kirx"
            shutil.copy(Path(__file__).resolve().parents[1] / "bin/kirx", launch)
            (base / "bin/kittymux").write_text("import sys\nprint(*sys.argv[1:])\n")
            link = base / "linked"
            link.symlink_to(launch)
            client = base / "native/target/release/kirx-rex-attach"
            client.parent.mkdir(parents=True)
            for mode in ("missing", "unexecutable", "broken", "forced", "older"):
                if mode == "unexecutable":
                    client.write_bytes(b"broken")
                if mode == "broken":
                    client.chmod(0o700)
                if mode == "forced":
                    client.unlink()
                    client.symlink_to("/bin/false")
                if mode == "older":                       # it would still take a remote address without encryption: it is never run with one
                    client.unlink()
                    source = base / "old.c"
                    source.write_text("int main(int c,char**v){return c>3?0:2;}")
                    if not shutil.which("cc") or subprocess.run(["cc", "-o", client, source]).returncode:
                        client.symlink_to("/bin/echo")    # also a real program; it does not know the question either
                env = dict(os.environ, KIRX_REX_ATTACH="python" if mode == "forced" else "")
                cmd = [link, "rex", "attach", "-S", "/test/lab", "--", "calm-otter"]
                with self.subTest(mode=mode):
                    self.assertEqual(subprocess.check_output(cmd, env=env, text=True).strip(), " ".join(cmd[1:]))

    def test_without_the_client_a_kept_tab_never_starts_what_still_runs(self):
        root = Path(__file__).resolve().parents[1]
        run = lambda *args: subprocess.run([root / "bin/kirx", "rex", "keep", *args], env=dict(os.environ, KIRX_REX_ATTACH="python", PATH=f"{self.bin}:{os.environ['PATH']}"),
                                           capture_output=True, text=True)
        with tempfile.TemporaryDirectory() as tmp:
            self.bin = Path(tmp)
            (self.bin / "kitten").write_text("#!/bin/sh\necho a shell\n")
            (self.bin / "kitten").chmod(0o700)
            with open(f"/proc/{os.getpid()}/stat") as f:
                start = f.read().rpartition(")")[2].split()[19]
            block = "0a1b2c3d-0000-4000-8000-000000000001"
            lives, over = f"{block}:{os.getpid()}:{start}", f"{block}:{os.getpid()}:{int(start) - 1}"
            goes_on = "What ran here goes on, and is listed under Still running.\na shell\n"
            for args, out in (((), "a shell\n"), (("-S", "/x", "--", "echo", "it runs"), "it runs\n"), (("--was", over, "--shell", "--", "echo", "it runs"), "it runs\n"),
                              (("-S", "/x", "--was", lives, "--", "echo", "it runs"), goes_on), (("--was", lives, "--only", "--shell"), goes_on)):
                with self.subTest(args=args):
                    got = run(*args)
                    self.assertEqual((got.stdout, got.returncode), (out, 0), got.stderr)
            for args in (("--help",), ("--was", "x", "--", "echo", "it runs"), ("--was",), ("echo", "it runs")):
                with self.subTest(args=args):
                    got = run(*args)
                    self.assertEqual((got.stdout, got.returncode), ("", 2), got.stderr)

    def test_a_client_that_knows_the_rules_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "bin").mkdir()
            launch, client = base / "bin/kirx", base / "native/target/release/kirx-rex-attach"
            shutil.copy(Path(__file__).resolve().parents[1] / "bin/kirx", launch)
            (base / "bin/kittymux").write_text("print('python')\n")
            client.parent.mkdir(parents=True)
            for version, runs in (("rex-attach-4", "native"), ("rex-attach-3", "python"), ("", "python")):
                client.write_text(f"#!/bin/sh\n[ \"$1\" = --kirx-abi ] && {{ echo {version}; exit; }}\necho native\n")
                client.chmod(0o700)
                out = subprocess.check_output([launch, "rex", "attach", "calm-otter"], env=dict(os.environ, KIRX_REX_ATTACH=""), text=True)
                self.assertEqual(out.strip(), runs, version)


class PaneDispatch(unittest.TestCase):
    def test_split_keeps_the_original_launcher_and_pane(self):
        import sys
        from unittest.mock import Mock, patch

        root = Path(__file__).resolve().parents[1]
        sys.path.insert(0, str(root / "python"))
        self.addCleanup(sys.path.remove, str(root / "python"))
        from kirx_cli import dispatch, rex_panes

        ctrl = Mock()
        ctx = dict(session_id="session", window_id="window", block_id="block", server="local")
        with patch.object(rex_panes, "_own_kitty_socket", return_value="private"), \
             patch.object(rex_panes, "_rex_pane_ctx", return_value=ctx) as context, \
             patch.object(rex_panes, "kittymux_rexclient") as client, patch("builtins.print"):
            client.connect_client.return_value = ctrl, "local"
            client.create_split.return_value = "new"
            client.launch_attached_pane.return_value = 9
            self.assertEqual(dispatch.main(["rex", "split", "--from-pane", "7", "--dir", "vertical"]), 0)
            context.assert_called_once_with("private", "7")
            client.launch_attached_pane.assert_called_once_with(
                "private", str(root / "bin/kittymux"), "local", "session", "window", "new",
                location="hsplit", pane_title="Rex", anchor_kitty_id=7)
            ctrl.ws.close.assert_called_once_with(graceful=True)
