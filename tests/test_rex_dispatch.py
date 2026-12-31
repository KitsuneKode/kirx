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
