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
            client = base / "native/rex-attach/target/release/kirx-rex-attach"
            client.parent.mkdir(parents=True)
            for mode in ("missing", "unexecutable", "broken", "forced"):
                if mode == "unexecutable":
                    client.write_bytes(b"broken")
                if mode == "broken":
                    client.chmod(0o700)
                if mode == "forced":
                    client.unlink()
                    client.symlink_to("/bin/false")
                env = dict(os.environ, KIRX_REX_ATTACH="python" if mode == "forced" else "")
                cmd = [link, "rex", "attach", "-S", "/test/lab", "--", "calm-otter"]
                with self.subTest(mode=mode):
                    self.assertEqual(subprocess.check_output(cmd, env=env, text=True).strip(), " ".join(cmd[1:]))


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
