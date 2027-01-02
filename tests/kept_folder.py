"""A private runtime folder with view files like the viewer's, for the tests of tabs kept in Rex that need neither kitty nor Rex."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(os.environ.get("KMX_TREE") or Path(__file__).resolve().parents[1])
sys.path[:0] = [str(ROOT / "python")]
import kittymux_kept as K  # noqa: E402
import kittymux_procs as P  # noqa: E402

ONE, TWO, THREE = (f"0a1b2c3d-0000-4000-8000-00000000000{n}" for n in (1, 2, 3))


@unittest.skipUnless(K.LINUX, "needs /proc")
class Folder(unittest.TestCase):
    """A private runtime folder with view files like the viewer's."""
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.env = {"XDG_RUNTIME_DIR": d.name, "KITTYMUX_SOCKET_DIRS": d.name}
        (self.dir / "kirx/views").mkdir(parents=True)
        self.addCleanup(mock.patch.stopall)
        mock.patch.dict(os.environ, self.env).start()
        os.environ.pop("KITTYMUX_REX_ENDPOINT", None)
        os.environ.pop("KITTYMUX_STATE", None)

    def start(self, *argv, **more):
        p = subprocess.Popen(argv, start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, **more)
        self.addCleanup(lambda: (p.poll() is None and os.killpg(p.pid, signal.SIGKILL), p.wait()))
        return p

    def view(self, ident, pid, start=None, kitty=0, **more):
        rows = {"BLOCK": "block:" + ident, "SESSION": "session:" + THREE, "SERVER": "unix:///nowhere", "PID": pid,
                "START": P.read(pid).start if start is None else start, "VIEWER": 1, "KITTY_PID": kitty, **more}
        path = self.dir / "kirx/views" / ident
        path.write_text("".join(f"{k}={v}\n" for k, v in rows.items()))
        return path

    def hold(self, path):
        """Show it: a viewer holds a record lock for as long as it lives."""
        p = subprocess.Popen([sys.executable, "-c", "import fcntl,sys\nf=open(sys.argv[1],'r+')\nfcntl.lockf(f,fcntl.LOCK_EX)\nprint(1,flush=True)\nsys.stdin.read()", str(path)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdin.close(), p.stdout.close()))
        p.stdout.readline()
        return p
