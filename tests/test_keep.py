"""`kirx rex keep`, the program of a kept pane, without kitty: a server that is missing, hung, broken, new, or the real one in private."""
import fcntl
import json
import os
from pathlib import Path
import pty
import select
import shutil
import signal
import socket
import struct
import subprocess
import tempfile
import termios
import threading
import time
import unittest

from kept_lab import Lab, until

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "native/target/release/kirx-rex-attach"


class Pane:
    """What kitty would start, on a terminal of its own."""
    def __init__(self, env, *args, cwd=None):
        self.out, size = b"", struct.pack("HHHH", 24, 80, 800, 480)
        self.t = time.monotonic()
        self.pid, self.fd = pty.fork()
        if not self.pid:
            fcntl.ioctl(0, termios.TIOCSWINSZ, size)
            os.chdir(cwd or "/")
            os.execve(CLIENT, [str(CLIENT), str(ROOT / "bin/kittymux"), "rex", "keep", *args], env)

    def read(self, until_=b"", wait=5.0):
        end = time.monotonic() + wait
        while time.monotonic() < end and (not until_ or until_ not in self.out):
            if select.select([self.fd], [], [], .02)[0]:
                try:
                    self.out += os.read(self.fd, 65536)
                except OSError:
                    break
        return self.out

    def close(self):
        try:
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)
        except (ProcessLookupError, ChildProcessError):
            pass
        os.close(self.fd)


@unittest.skipUnless(CLIENT.exists(), "the native client is not built")
class Keep(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.dir), "XDG_RUNTIME_DIR": str(self.dir), "TERM": "xterm-kitty", "SHELL": "/bin/sh"}

    def pane(self, *args, **more):
        p = Pane({**self.env, **more.pop("env", {})}, *args, **more)
        self.addCleanup(p.close)
        return p


class WithoutRex(Keep):
    SAY = ("--", "sh", "-c", "echo it-runs $KITTY_WINDOW_ID; sleep 60")

    def runs(self, server, limit):
        p = self.pane("-S", str(server), *self.SAY, env={"KITTY_WINDOW_ID": "7"})
        out = p.read(b"it-runs 7")
        took = time.monotonic() - p.t
        self.assertEqual(out.strip(), b"it-runs 7")            # not a word about Rex
        self.assertLess(took, limit)
        with open(f"/proc/{p.pid}/comm") as f:
            self.assertIn(f.read().strip(), ("sh", "sleep"))   # the pane is the program, not a client around it
        return took

    def unwell(self):
        return [(f.read_text(), oct(f.stat().st_mode & 0o777)) for f in (self.dir / "kirx/unwell").glob("*")]

    def listen(self, answer=None):
        path = self.dir / "s"
        s = socket.socket(socket.AF_UNIX)
        s.bind(str(path))
        s.listen()
        seen = []

        def serve():
            while True:
                try:
                    got, _ = s.accept()
                except OSError:
                    return
                seen.append(got)
                if answer:
                    got.recv(4096)
                    got.sendall(answer)
                    got.close()
        threading.Thread(target=serve, daemon=True).start()
        self.addCleanup(lambda: (s.shutdown(socket.SHUT_RDWR), s.close(), [x.close() for x in seen]))
        return path, seen

    def test_no_server_costs_nothing_and_says_nothing(self):
        self.runs(self.dir / "nobody", .4)

    def test_a_hung_server_costs_one_moment_once_a_minute(self):
        path, seen = self.listen()
        self.runs(path, 1.2)
        self.assertEqual(self.unwell(), [("Io(TimedOut)", "0o600")])
        tries = len(seen)
        self.runs(path, .4)
        self.assertEqual(len(seen), tries)                     # nobody asked it again
        note, = (self.dir / "kirx/unwell").glob("*")
        os.utime(note, (time.time() - 61,) * 2)
        self.runs(path, 1.2)
        self.assertGreater(len(seen), tries)

    def test_something_else_on_the_socket(self):
        path, _seen = self.listen(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
        self.runs(path, .6)
        self.assertEqual(len(self.unwell()), 1)

    def test_a_pane_that_comes_back_without_rex_says_what_ended(self):
        was = ("--was", "0a1b2c3d-0000-4000-8000-000000000001:1:1")
        for more, said in ((("--shell",), True), ((), False)):            # an agent's own question says it
            p = self.pane("-S", str(self.dir / "nobody"), *was, *more, *self.SAY)
            self.assertEqual(b"What ran here has ended." in p.read(b"it-runs"), said)

    def test_a_dead_servers_socket_is_asked_each_time(self):
        with socket.socket(socket.AF_UNIX) as s:
            s.bind(str(self.dir / "s"))
            self.runs(self.dir / "s", .4)
            self.assertEqual(self.unwell()[0][0], "Io(ConnectionRefused)")
            s.listen()                                          # it is back within the minute
            s.settimeout(3)
            threading.Thread(target=lambda: self.runs(self.dir / "s", 1.2), daemon=True).start()
            s.accept()[0].close()
            time.sleep(.3)

    def test_a_handover_that_nobody_took_ends_quietly(self):
        got = subprocess.run([CLIENT, "cli", "rex", "shell", str(self.dir / "gone")], env=self.env, capture_output=True, stdin=subprocess.DEVNULL)
        self.assertEqual((got.returncode, got.stdout, got.stderr), (0, b"", b""))


@unittest.skipUnless(shutil.which("rex"), "needs Rex")
class WithRex(Keep):
    def setUp(self):
        self.lab = Lab(screen=False)
        self.addCleanup(self.lab.close)
        self.lab.start_server()
        self.env = {**self.lab.base, "XDG_RUNTIME_DIR": str(self.lab.home / "run"), "TERM": "xterm-kitty"}

    def keep(self, *args, **more):
        return self.pane("-S", self.lab.sock, *args, **more)

    def views(self):
        return {f.name: dict(x.split("=", 1) for x in f.read_text().splitlines()) for f in (self.lab.home / "run/kirx/views").glob("*")}

    def test_the_command_gets_the_folder_the_environment_and_the_arguments_of_its_tab(self):
        where = self.lab.home / "home/a b"
        where.mkdir()
        odd = {"ODD": "two\nlines", "BYTES": "\udcff\udcfe", "EMPTY": "", "KIRX_TAB": "mine"}
        show = "import os,sys,json;print('<'+json.dumps([sys.argv[1:],os.getcwd(),{k:os.environ.get(k) for k in ('ODD','BYTES','EMPTY','PWD','TERM','HOME')},'REX_BLOCK' in os.environ])+'>',flush=True);input()"
        p = self.keep("--", "python3", "-c", show, "x y", "$HOME", "", env=odd, cwd=where)
        out = p.read(b"]>").replace(b"\r\n", b"").decode("utf-8", "surrogateescape")
        args, cwd, env, rex = json.loads(out[out.index("<[") + 1:out.index("]>") + 1])
        self.assertEqual((args, cwd, rex), (["x y", "$HOME", ""], str(where), True))
        self.assertEqual(env, {**{k: odd[k] for k in ("ODD", "BYTES", "EMPTY")}, "PWD": str(where), "TERM": "xterm-kitty", "HOME": self.env["HOME"]})
        self.assertEqual(list((self.lab.home / "run/kirx/start").iterdir()), [])          # the environment is nowhere on disk
        os.write(p.fd, b"\r")
        p.read(wait=2)
        self.assertEqual((os.waitpid(p.pid, 0)[1], self.views(), self.lab.blocks()), (0, {}, {}))

    def test_the_viewer_dies_the_program_does_not_and_it_is_shown_again(self):
        p = self.keep("--shell", "--", "/bin/bash", "--norc")
        p.read(b"$ ")
        os.write(p.fd, b"printf '\\033]2;my title\\007'; A=kept\r")
        until("no title", lambda: b"my title" in p.read(wait=.05))
        (ident, v), = self.views().items()
        os.kill(p.pid, signal.SIGKILL)
        os.waitpid(p.pid, 0)
        q = self.keep("--was", f"{ident}:{v['PID']}:{v['START']}", "--shell", "--", "/bin/bash", "--norc")
        self.assertIn(b"my title", q.read(b"my title"))
        os.write(q.fd, b"echo still-$A\r")
        self.assertIn(b"still-kept", q.read(b"still-kept"))
        r = self.keep("--was", f"{ident}:{v['PID']}:{v['START']}", "--shell", "--", "/bin/bash", "--norc")      # somebody shows it already
        r.read(b"$ ")
        self.assertEqual((len(self.views()), self.views()[ident]["PID"]), (2, v["PID"]), r.out)
        self.assertNotIn(b"ended", r.out)                     # nothing did: it is in the other pane
        s = self.keep("--was", "0a1b2c3d-0000-4000-8000-000000000001:12:34", "--shell", "--", "/bin/bash", "--norc")
        self.assertIn(b"What ran here has ended.", s.read(b"ended."))

    def test_a_slow_rex_never_makes_a_second_copy_of_what_runs(self):
        p = self.keep("--shell", "--", "/bin/bash", "--norc")
        p.read(b"$ ")
        (ident, v), = self.views().items()
        os.kill(p.pid, signal.SIGKILL)
        os.waitpid(p.pid, 0)
        was = ("--was", f"{ident}:{v['PID']}:{v['START']}")
        os.killpg(self.lab.server.pid, signal.SIGSTOP)
        new, old, second = self.keep("--shell", "--", "/bin/sh"), self.keep(*was, "--shell", "--", "/bin/bash", "--norc"), None
        try:
            new.read(b"$ ", 5)
            self.assertLess(time.monotonic() - new.t, 4)               # a new tab does not wait long, even for a server this young
            second = self.keep("--shell", "--", "/bin/sh")
            second.read(b"$ ", 3)
            self.assertLess(time.monotonic() - second.t, .6)           # nor does the next one at all
            time.sleep(1)
        finally:
            os.killpg(self.lab.server.pid, signal.SIGCONT)
        old.read(b"$ ", 8)                                              # but what runs is waited for
        self.assertEqual((list(self.views()), self.views()[ident]["VIEWER"]), ([ident], str(old.pid)))

    def test_a_pane_that_changes_its_size_as_it_opens_is_drawn_for_the_new_one(self):
        p = self.keep("--shell", "--", "/bin/bash", "--norc")
        p.read(b"\x1b[2J")
        for wait, rows, pictures in ((0, 12, 2), (.8, 9, 2)):       # later the program draws, as in any terminal
            time.sleep(wait)
            fcntl.ioctl(p.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, 80, 800, 240))
            p.read(wait=.5)
            self.assertEqual(p.out.count(b"\x1b[2J"), pictures, p.out)
        self.assertEqual(p.out.split(b"\x1b[2J")[2].split(b"\x1b]21;")[0].count(b"\r\n"), 11)
        os.write(p.fd, b"stty size\r")
        self.assertIn(b"9 80", p.read(b"9 80"))

    def test_rex_restarts_and_the_pane_says_so(self):
        where = self.lab.home / "home/one"
        where.mkdir()
        p = self.keep("--shell", "--", "/bin/bash", "--norc", cwd=where)
        p.read(b"$ ")
        for sig, back in ((signal.SIGTERM, True), (signal.SIGKILL, True), (signal.SIGKILL, False)):
            with self.subTest(sig=sig, back=back):
                p.out = b""
                self.lab.stop_server(sig)
                if back:
                    self.lab.start_server()
                self.assertIn(b"What ran here has ended.", p.read(b"has ended.", 8))
                p.out = b""
                p.read(b"$ ", 3)
                os.write(p.fd, b"pwd; echo $((40+2))-$REX_BLOCK-\r")
                self.assertIn(str(where).encode(), p.read(b"42-block:" if back else b"42--"))
                if back:
                    self.assertEqual(len(self.lab.blocks()), 1)


if __name__ == "__main__":
    unittest.main()
