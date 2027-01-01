import kmx_tmp  # noqa: F401  (temp dirs made here are removed at exit)
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "python"))
from kirx_cli import doctor, sockets  # noqa: E402


class LauncherTargetTests(unittest.TestCase):
    """A key inside a kitty acts on THAT kitty. (Once a test rig's key-launched spawn followed 'the focused kitty' into the author's real one.)"""

    @classmethod
    def setUpClass(cls):
        cls.m = sockets

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        for k in ("KITTYMUX_TARGET", "KITTY_LISTEN_ON", "KITTY_PID"):
            os.environ.pop(k, None)
        parent = mock.patch.object(os, "getppid", return_value=42)
        parent.start()
        self.addCleanup(parent.stop)
        self.owned = mock.patch.object(self.m, "_owned_socket", lambda p: p in ("/run/u/mykitty-1", "/run/u/mykitty-2"))        # exactly these two exist
        self.owned.start()
        self.dirs = mock.patch.object(self.m, "_socket_dirs", lambda: ["/run/u"])
        self.dirs.start()
        self.socks = mock.patch.object(self.m, "_sockets", lambda: ["unix:/run/u/mykitty-1", "unix:/run/u/mykitty-2"])
        self.socks.start()
        self.ls = mock.patch.object(self.m, "_ls", lambda s: [{"is_focused": s.endswith("-2")}])        # kitty 2 is the focused one
        self.ls.start()

    def tearDown(self):
        for p in (self.ls, self.socks, self.dirs, self.owned, self.env):
            p.stop()

    def test_started_inside_a_kitty_it_acts_on_that_kitty_even_when_another_has_focus(self):
        os.environ["KITTY_LISTEN_ON"] = "unix:/run/u/mykitty-1"
        self.assertEqual(self.m._focused_socket(), "unix:/run/u/mykitty-1")

    def test_started_from_outside_every_kitty_it_follows_the_focus(self):
        self.assertEqual(self.m._focused_socket(), "unix:/run/u/mykitty-2")

    def test_an_explicit_target_always_wins(self):
        os.environ["KITTYMUX_TARGET"] = "unix:/run/u/mykitty-1"
        os.environ["KITTY_LISTEN_ON"] = "unix:/run/u/mykitty-2"
        self.assertEqual(self.m._focused_socket(), "unix:/run/u/mykitty-1")

    def test_a_foreign_socket_in_the_environment_is_not_trusted(self):
        os.environ["KITTY_LISTEN_ON"] = "unix:/tmp/someone-elses"
        self.assertEqual(self.m._focused_socket(), "unix:/run/u/mykitty-2")


class SocketListTests(unittest.TestCase):
    def test_a_dead_kittys_left_over_socket_is_not_a_kitty(self):
        # doctor warned "agent scanner is not running in kitty <pid>" and upgrade tried to reload a kitty that had exited
        import socket, tempfile
        m = sockets
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        live, dead = os.path.join(d, f"mykitty-{os.getpid()}"), os.path.join(d, f"mykitty-{2 ** 22 + 777}")
        servers = []
        for path in (live, dead):
            srv = socket.socket(socket.AF_UNIX)
            srv.bind(path)
            servers.append(srv)
        self.addCleanup(lambda: [s.close() for s in servers])
        with mock.patch.object(m, "_socket_dirs", return_value=[d]), mock.patch.dict(os.environ, {"KITTY_LISTEN_ON": ""}):
            self.assertEqual(m._sockets(), ["unix:" + live])

    def test_a_socket_name_without_a_pid_is_no_claim(self):
        # `kitty --listen-on unix:…/mykitty-work` keeps the name as given: no pid to check, so the kitty is not dropped
        import kittymux_sockets as KS
        for name in ("mykitty-work", "mykitty-main-kitty", "mykitty"):
            self.assertTrue(KS.pid_alive(name), name)
        self.assertFalse(KS.pid_alive(f"mykitty-{2 ** 22 + 777}"))

    def test_no_claim_when_proc_cannot_see_this_process(self):
        import kittymux_sockets as KS
        real = os.path.exists
        with mock.patch.object(KS.os.path, "exists", side_effect=lambda p: False if str(p).startswith("/proc/") else real(p)):
            self.assertTrue(KS.pid_alive(f"mykitty-{2 ** 22 + 777}"))      # macOS, a container: every kitty would look dead

    def test_a_socket_named_by_env_and_found_by_glob_is_listed_once(self):
        import socket, tempfile
        m = sockets
        d = tempfile.mkdtemp(dir="/tmp")
        path = os.path.join(d, "mykitty-777")
        srv = socket.socket(socket.AF_UNIX)
        srv.bind(path)
        old = (m._socket_dirs, os.environ.get("KITTY_LISTEN_ON"))
        try:
            m._socket_dirs = lambda: [d]
            os.environ["KITTY_LISTEN_ON"] = "unix:" + path
            self.assertEqual(m._sockets(), ["unix:" + path])
        finally:
            m._socket_dirs = old[0]
            if old[1] is None:
                os.environ.pop("KITTY_LISTEN_ON", None)
            else:
                os.environ["KITTY_LISTEN_ON"] = old[1]
            srv.close()
            os.unlink(path)
            os.rmdir(d)


class BinaryReplacedTests(unittest.TestCase):
    def test_a_replaced_binary_is_detected_and_a_normal_one_is_not(self):
        m = doctor
        with mock.patch.object(m.os, "readlink", return_value="/usr/bin/kitty (deleted)"):
            self.assertTrue(m.binary_replaced(123))
        with mock.patch.object(m.os, "readlink", return_value="/usr/bin/kitty"):
            self.assertFalse(m.binary_replaced(123))
        with mock.patch.object(m.os, "readlink", side_effect=OSError):
            self.assertFalse(m.binary_replaced(123))                  # gone or not ours: no claim


class ScannerAgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = doctor

    def test_missing_file_means_not_running(self):
        import tempfile
        self.assertIsNone(self.m.scanner_age(tempfile.mkdtemp(), 4242))

    def test_age_is_seconds_since_last_write(self):
        import tempfile, time
        d = tempfile.mkdtemp()
        path = os.path.join(d, "scan-4242.json")
        open(path, "w").write("{}")
        mtime = os.stat(path).st_mtime
        self.assertAlmostEqual(self.m.scanner_age(d, 4242, now=mtime + 7.5), 7.5, places=3)
        self.assertEqual(self.m.scanner_age(d, 4242, now=mtime - 100), 0.0)          # never negative


class TargetSocketTests(unittest.TestCase):
    """The layout command must act on the kitty that launched it — never a stale env hint."""

    def setUp(self):
        self.m = sockets
        self.saved = (self.m._owned_socket, os.getppid, dict(os.environ))
        os.environ.pop("KITTYMUX_SOCKET_DIRS", None)
        self.addCleanup(setattr, self.m, "_socket_dirs", self.m._socket_dirs)
        self.m._socket_dirs = lambda: ["/tmp"]  # synthetic paths checked by the stub below
        for k in ("KITTYMUX_TARGET", "KITTY_LISTEN_ON", "KITTY_PID"):
            os.environ.pop(k, None)

    def tearDown(self):
        self.m._owned_socket, os.getppid = self.saved[0], self.saved[1]
        os.environ.clear(); os.environ.update(self.saved[2])

    def owned(self, *paths):
        self.m._owned_socket = lambda p: p in paths

    def test_parent_kitty_beats_stale_env(self):
        os.getppid = lambda: 111
        os.environ["KITTY_PID"] = "999"                       # stale (inherited from another kitty)
        os.environ["KITTY_LISTEN_ON"] = "unix:/tmp/mykitty-999"
        self.owned("/tmp/mykitty-111", "/tmp/mykitty-999")
        self.assertEqual(self.m._target_socket(), "unix:/tmp/mykitty-111")

    def test_explicit_target_wins(self):
        os.getppid = lambda: 111
        os.environ["KITTYMUX_TARGET"] = "unix:/tmp/mykitty-555"
        self.owned("/tmp/mykitty-111", "/tmp/mykitty-555")
        self.assertEqual(self.m._target_socket(), "unix:/tmp/mykitty-555")

    def test_env_used_when_parent_is_not_kitty(self):
        os.getppid = lambda: 42                               # e.g. launched from a shell
        os.environ["KITTY_PID"] = "999"
        self.owned("/tmp/mykitty-999")
        self.assertEqual(self.m._target_socket(), "unix:/tmp/mykitty-999")

    def test_unowned_sockets_are_never_trusted(self):
        os.getppid = lambda: 111
        os.environ["KITTY_LISTEN_ON"] = "unix:/tmp/mykitty-111"
        self.owned()                                          # someone else planted them
        self.m._owned_socket = lambda p: False
        import glob
        real_glob = glob.glob
        glob.glob = lambda pattern: ["/tmp/mykitty-666"]
        try:
            self.assertIsNone(self.m._target_socket())
        finally:
            glob.glob = real_glob

    def test_socket_pid_parse(self):
        self.assertEqual(self.m._socket_pid("unix:/tmp/mykitty-2165171"), 2165171)
        self.assertIsNone(self.m._socket_pid("unix:/tmp/kitty-abc"))


class FocusedBeatsNewestTests(unittest.TestCase):
    """Started from outside every kitty (a window-manager bind): two kitties, the OLDER one has the keyboard focus. The commands below must act on it."""

    @classmethod
    def setUpClass(cls):
        cls.m = sockets

    def test_the_focused_kitty_wins_over_the_newest(self):
        older, newer = "unix:/run/user/1000/mykitty-100", "unix:/run/user/1000/mykitty-200"
        data = {older: [{"is_focused": True, "tabs": []}], newer: [{"is_focused": False, "tabs": []}]}
        with mock.patch.object(self.m, "_own_kitty_socket", return_value=None), \
             mock.patch.object(self.m, "_sockets", return_value=[newer, older]), \
             mock.patch.object(self.m, "_ls", side_effect=lambda s: data[s]), \
             mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KITTYMUX_TARGET", None)
            self.assertEqual(self.m._focused_socket(), older)

    def test_the_kitty_we_were_started_in_wins_over_the_focused_one(self):
        mine, other = "unix:/run/user/1000/mykitty-100", "unix:/run/user/1000/mykitty-200"
        with mock.patch.object(self.m, "_own_kitty_socket", return_value=mine), \
             mock.patch.object(self.m, "_sockets", return_value=[other, mine]), \
             mock.patch.object(self.m, "_ls", side_effect=lambda s: [{"is_focused": s == other, "tabs": []}]), \
             mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KITTYMUX_TARGET", None)
            self.assertEqual(self.m._focused_socket(), mine)


class GuessIsSaidTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = sockets

    def said(self, tty, run):
        with mock.patch("sys.stderr") as err:
            err.isatty.return_value = tty
            run()
        return "".join(c.args[0] for c in err.write.call_args_list)

    def test_a_guessed_kitty_is_named_for_a_person_at_a_terminal(self):
        sock = "unix:/run/user/1000/mykitty-200"
        with mock.patch.object(self.m, "_own_kitty_socket", return_value=None), mock.patch.object(self.m, "_socket_dirs", return_value=["/x"]), \
             mock.patch.object(__import__("kittymux_sockets"), "target_how", return_value=(sock, "newest")), \
             mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KITTYMUX_TARGET", None)
            self.assertIn("kitty 200 (the newest one", self.said(True, lambda: self.m._target_socket()))
            self.assertEqual(self.said(False, lambda: self.m._target_socket()), "")

    def test_the_kitty_we_were_started_in_is_never_called_a_guess(self):
        with mock.patch.object(self.m, "_own_kitty_socket", return_value="unix:/run/user/1000/mykitty-100"), mock.patch.object(self.m, "_socket_dirs", return_value=["/x"]), \
             mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KITTYMUX_TARGET", None)
            self.assertEqual(self.said(True, lambda: self.m._target_socket()), "")


class OneNoSocketMessageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = sockets

    def test_the_wording_lives_in_kittymux_diag_only(self):
        from pathlib import Path
        src = "\n".join(p.read_text() for p in Path(ROOT, "python/kirx_cli").glob("*.py"))
        self.assertEqual(src.count("no kitty remote-control socket found"), 1, "only doctor's warning title may carry the phrase; use _no_socket()")
        self.assertNotIn("no trusted kitty socket", src)

    def test_no_socket_says_it_in_one_line_and_returns_1(self):
        with mock.patch.object(self.m, "_socket_dirs", return_value=["/x", "/y"]), mock.patch("sys.stderr") as err:
            err.isatty.return_value = True
            self.assertEqual(self.m._no_socket("spawn"), 1)
        said = "".join(c.args[0] for c in err.write.call_args_list)
        self.assertIn("kirx spawn: no kitty remote-control socket found (looked in /x, /y)", said)

    def test_a_command_without_a_terminal_leaves_a_line_doctor_can_show(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(self.m.kittymux_layout, "state_dir", return_value=d), \
             mock.patch.object(self.m, "_socket_dirs", return_value=["/x"]), mock.patch("sys.stderr") as err:
            err.isatty.return_value = False
            self.m._no_socket("workflow nav")
            import kittymux_diag
            self.assertEqual(len(kittymux_diag.recent_failures(d)), 1)
            self.assertIn("workflow nav: no kitty socket", kittymux_diag.recent_failures(d)[0])


class LsMemoTests(unittest.TestCase):
    def test_a_fresh_read_skips_the_two_second_memo(self):
        m = sockets
        m._LS_MEMO.clear()
        answers = iter([(0, '[{"id": 1}]'), (0, '[{"id": 2}]')])
        with mock.patch.object(m, "_run", side_effect=lambda *a, **k: next(answers)) as run:
            self.assertEqual(m._ls("unix:/s"), [{"id": 1}])
            self.assertEqual(m._ls("unix:/s"), [{"id": 1}])
            self.assertEqual(run.call_count, 1)
            self.assertEqual(m._ls("unix:/s", fresh=True), [{"id": 2}])
            self.assertEqual(run.call_count, 2)

    def test_focus_wm_asks_for_a_fresh_listing(self):
        m = sockets
        with mock.patch.object(m, "_ls", return_value=[]) as ls:
            m._focus_wm(42, "unix:/s")
        ls.assert_called_once_with("unix:/s", fresh=True)
