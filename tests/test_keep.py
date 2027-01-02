"""`kirx rex keep`, the program of a kept pane, without kitty: a server that is missing, hung, broken, new, or the real one in private."""
import fcntl
import json
import os
from pathlib import Path
import pty
import re
import resource
import select
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest

from kept_lab import ROOT, Lab, until

sys.path.insert(0, str(ROOT / "python"))
import kittymux_kept as K  # noqa: E402

CLIENT = ROOT / "native/target/release/kirx-rex-attach"


class Pane:
    """What kitty would start, on a terminal of its own."""
    def __init__(self, env, *args, cwd=None, files=None):
        self.out, size = b"", struct.pack("HHHH", 24, 80, 800, 480)
        self.t = time.monotonic()
        self.pid, self.fd = pty.fork()
        if not self.pid:
            fcntl.ioctl(0, termios.TIOCSWINSZ, size)
            os.chdir(cwd or "/")
            if files is not None:                                       # as on a full disk: a file cannot grow
                signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
                resource.setrlimit(resource.RLIMIT_FSIZE, (files, resource.RLIM_INFINITY))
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

    def write(self, data):
        os.write(self.fd, data)

    def kill(self):
        try:
            os.kill(self.pid, signal.SIGKILL)
            os.waitpid(self.pid, 0)
        except (ProcessLookupError, ChildProcessError):
            pass

    def wait(self, limit=4.0):
        """Its exit code."""
        end = time.monotonic() + limit
        while time.monotonic() < end:
            self.read(wait=.03)
            pid, status = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                return os.waitstatus_to_exitcode(status)
        raise AssertionError("it did not end")

    def close(self):
        self.kill()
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
    # It tells its own signal mask and the pane it is in, and stays. Not a shell: older dash blocks every signal while it starts a child.
    SAY = ("--", "grep", "-aoh", "--line-buffered", "-e", "SigBlk:.*", "-e", "KITTY_WINDOW_ID=.", "/proc/self/status", "/proc/self/environ", "-")

    def runs(self, server, limit):
        p = self.pane("-S", str(server), *self.SAY, env={"KITTY_WINDOW_ID": "7"})
        out = p.read(b"_ID=7")
        took = time.monotonic() - p.t
        self.assertEqual(out.split(), [b"SigBlk:", b"0" * 16, b"KITTY_WINDOW_ID=7"])   # can be told to stop; and not a word about Rex
        self.assertLess(took, limit)
        with open(f"/proc/{p.pid}/comm") as f:
            self.assertEqual(f.read().strip(), "grep")         # the pane is the program, not a client around it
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

    def test_a_server_that_lets_nobody_in_costs_no_more(self):
        """Its queue is full: to connect would take as long as it likes."""
        with socket.socket(socket.AF_UNIX) as s:
            s.bind(str(self.dir / "s"))
            s.listen(0)
            queue = [socket.socket(socket.AF_UNIX) for _ in range(3)]
            for q in queue:
                self.addCleanup(q.close)
                q.setblocking(False)
                try:
                    q.connect(str(self.dir / "s"))
                except BlockingIOError:
                    pass
            self.runs(self.dir / "s", 1.2)

    def test_something_else_on_the_socket(self):
        path, _seen = self.listen(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
        self.runs(path, .6)
        self.assertEqual(len(self.unwell()), 1)

    def test_a_pane_that_comes_back_without_rex_says_what_ended(self):
        was = ("--was", "0a1b2c3d-0000-4000-8000-000000000001:1:1")
        for more, said in ((("--shell",), True), ((), False)):            # an agent's own question says it
            p = self.pane("-S", str(self.dir / "nobody"), *was, *more, *self.SAY)
            self.assertEqual(b"What ran here has ended." in p.read(b"SigBlk"), said)

    def test_a_dead_servers_socket_is_asked_each_time(self):
        with socket.socket(socket.AF_UNIX) as s:
            s.bind(str(self.dir / "s"))
            self.runs(self.dir / "s", .4)
            self.assertEqual(self.unwell()[0][0], "Io(ConnectionRefused)")
            s.listen()                                          # it is back within the minute
            s.settimeout(3)
            asked = []
            door = threading.Thread(target=lambda: (asked.append(1), s.accept()[0].close()))
            door.start()
            self.runs(self.dir / "s", 1.2)
            door.join(5)
            self.assertEqual((asked, door.is_alive()), ([1], False))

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

    def again(self, p, *more):
        """Close the pane of `p`, and open what it showed."""
        (ident, v), = ((i, v) for i, v in self.views().items() if v["VIEWER"] == str(p.pid))
        p.kill()
        return self.keep("--was", f"{ident}:{v['PID']}:{v['START']}", *more, "--", "sh", "-c", "echo another-one; sleep 60")

    def test_every_line_is_there_once_however_early_or_late_one_looks(self):
        count = "import time\nfor i in range(8000):\n    print(f'<{i}>', flush=True); time.sleep(1e-4)\nprint('END', flush=True); time.sleep(60)"
        flood = "for ((i=0; i<200000; i++)); do echo \"<$i>\"; done; echo END; sleep 60"
        for name, command, late, many in (("first", ("python3", "-c", count), 0, 8000), ("again", ("python3", "-c", count), .2, 8000), ("later", ("python3", "-c", count), .5, 8000),
                                          ("flood", ("bash", "-c", flood), .3, 200000)):
            with self.subTest(name):
                p = self.keep("--", *command)
                if late:
                    p.read(wait=late)
                    self.assertNotIn(b"END", p.out)
                    p = self.again(p)
                lines = [int(n) for n in re.findall(rb"<(\d+)>", p.read(b"END", 15))]
                self.assertIn(b"END", p.out, p.out[-300:])
                first = lines[0]                                         # Rex itself keeps only so many lines of what was printed before one looked
                self.assertEqual((lines, first == 0 or name == "flood"), (list(range(first, many)), True))

    def test_a_program_in_the_middle_of_a_character_or_a_sequence_is_shown_when_it_goes_on(self):
        """Rex gives no picture then. The pane keeps its terminal, says so, and tries again; it never becomes a shell."""
        for half, rest in ((b"\xf0\x9f", b"\x98\x80"), (b"\x1b[38;2;1", b"m"), (b"\x1b]2;tit", b"le\x07")):
            with self.subTest(half=half):
                go = self.lab.home / f"go{half.hex()}"
                code = f"import os,time\nos.write(1,b'begun '+{half!r})\nwhile not os.path.exists({str(go)!r}): time.sleep(.02)\nos.write(1,{rest!r}+b'finished'); time.sleep(60)"
                p = self.keep("--", "python3", "-c", code)
                p.read(b"begun")
                p = self.again(p)
                out = p.read(b"Retry", 3)
                self.assertIn("Connecting…".encode(), out)
                self.assertNotIn(b"another-one", out)
                view, = (v for v in K.views(self.env) if v["viewer"] == p.pid)
                self.assertTrue(view["shown"])
                go.touch()
                self.assertIn(b"finished", p.read(b"finished", 3))
                p.kill()
                self.lab.rex("block", "close", view["block"])

    def test_a_full_runtime_folder_is_said_and_the_work_comes_back_when_there_is_room(self):
        p = self.keep("--", "sh", "-c", "echo the-work; sleep 60")
        p.read(b"the-work")
        (ident, v), = self.views().items()
        p.kill()
        limit = resource.getrlimit(resource.RLIMIT_FSIZE)
        p = self.keep("--was", f"{ident}:{v['PID']}:{v['START']}", "--", "sh", "-c", "echo another-one; sleep 60", files=0)
        out = p.read(b"Retry", 3)
        self.assertIn(b"The runtime folder is full.", out)
        self.assertNotIn(b"another-one", out)
        resource.prlimit(p.pid, resource.RLIMIT_FSIZE, limit)
        p.write(b"\r")
        self.assertIn(b"the-work", p.read(b"the-work", 3))

    def test_the_program_gets_every_byte_that_was_typed(self):
        echo = "import os,tty\ntty.setraw(0); os.write(1,b'ready')\nwhile 1: os.write(1,os.read(0,999).hex().encode())"
        for again in (False, True):
            p = self.keep("--", "python3", "-c", echo)
            p.read(b"ready")
            p = self.again(p) if again else p
            p.read(wait=.3)
            for typed in (b"\x1b[1;5R!", b"\x1bPtext\x07!", b"\x1b]0;x\x07y", b"\x1b[I\x1b[O", b"\x1b[200~a\nb\x1b[201~", b"\x1b[?1;2c", "é✓".encode()):
                with self.subTest(again=again, typed=typed):
                    p.out = b""
                    p.write(typed)
                    self.assertIn(typed.hex().encode(), b"".join(p.read(typed.hex().encode(), 1).split()))
            with self.subTest(again=again, typed="half a character, and the rest later"):
                p.out = b""
                p.write(b"\xf0\x9f")
                p.read(wait=.3)
                p.write(b"\x98\x80")
                self.assertIn(b"f09f9880", b"".join(p.read(b"f09f9880", 1).split()))

    def test_it_ends_as_its_program_did(self):
        for again in (False, True):
            for end, code in (("exit 37", 37), ("kill -TERM $$", 128)):
                with self.subTest(again=again, end=end):
                    p = self.keep("--", "bash", "-c", f"echo here; read; {end}")
                    p.read(b"here")
                    p = self.again(p) if again else p
                    p.read(b"here")
                    p.write(b"\r")
                    self.assertEqual(p.wait(), code)

    def test_it_ends_as_its_program_did_also_while_its_picture_is_taken(self):
        """A pane that changed its size as it opened asks for a new picture, and so does one whose program leaves the full screen. The program
        was gone by then, and the pane became a shell."""
        for name, before, after in (("size", "", ""), ("full screen", r"\033[?1049h", r"\033[?1049l")):
            with self.subTest(name):
                go = self.lab.home / name.replace(" ", "-")
                p = self.keep("--shell", "--", "bash", "-c", f"printf '{before}here'; until [[ -e {go} ]]; do sleep .02; done; printf '{after}'; exit 37")
                p.read(b"here")
                p = self.again(p, "--shell")
                p.read(b"here")
                v, = (v for v in self.views().values() if v["VIEWER"] == str(p.pid))
                os.kill(p.pid, signal.SIGSTOP)                                # the viewer hears of all of it at once
                if name == "size":
                    fcntl.ioctl(p.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 12, 80, 800, 240))
                go.touch()
                until("it lives", lambda: not os.path.exists(f"/proc/{v['PID']}"))
                time.sleep(.1)
                os.kill(p.pid, signal.SIGCONT)
                p.read(b"has ended.", 1)
                self.assertNotIn(b"has ended.", p.out)
                self.assertEqual(p.wait(), 37)

    def test_a_program_that_ends_while_it_is_shown_again_ends_its_pane(self):
        """Rex answered that it runs, and it was gone when the picture was taken."""
        go, pid = self.lab.home / "go", []

        def late(data, send):
            if pid and b'"resize"' in data and not go.exists():
                go.touch()
                until("it lives", lambda: not os.path.exists(f"/proc/{pid[0]}"))
                time.sleep(.05)
            send(data)
        door = self.between("late", late)
        p = self.pane("-S", door, "--", "bash", "-c", f"echo here; until [[ -e {go} ]]; do sleep .02; done; exit 37")
        p.read(b"here")
        pid += [v["PID"] for v in self.views().values()]
        p = self.again(p, "--shell")
        self.assertEqual((p.wait(), go.exists()), (37, True), p.out)
        self.assertNotIn(b"has ended.", p.out)

    def test_what_is_typed_when_the_line_breaks_arrives_once(self):
        """In one read with kitty's answer about its colours, which goes to Rex first: that failed, and the words were gone."""
        broken = threading.Event()

        def cut(data, send):
            if broken.is_set():
                broken.clear()
                for x in self.ends:
                    x.close()
                raise OSError
            send(data)
        door = self.between("cut", cut)
        p = self.pane("-S", door, "--", "bash", "-c", "echo ready; while read -r x; do echo \"got-$x-\"; done")
        p.read(b"ready")
        p.read(b"\x1b]21;")
        answer = b"\x1b]21;foreground=rgb:dd/dd/dd;background=rgb:00/01/02;cursor=" + b"".join(b";%d=rgb:0%x/00/00" % (i, i) for i in range(16)) + b"\x1b\\"
        broken.set()
        p.write(answer + b"typed\r")
        self.assertIn(b"got-typed-", p.read(b"got-typed-", 8))
        self.assertFalse(broken.is_set())
        p.read(wait=.5)
        self.assertEqual(p.out.count(b"got-typed-"), 1, p.out)

    def test_who_attaches_by_hand_is_where_its_programs_ask(self):
        p = self.keep("--", "sh", "-c", "echo the-one; sleep 60", env={"KITTY_WINDOW_ID": "3", "KITTY_PID": "77", "KITTY_LISTEN_ON": "unix:/old"})
        p.read(b"the-one")
        (ident, v), = self.views().items()
        p.kill()
        pane = {"KITTY_WINDOW_ID": "9", "KITTY_PID": "88", "KITTY_LISTEN_ON": "unix:/new"}
        for client in ("native", "python"):
            for here in (pane, {}):
                with self.subTest(client=client, here=here):
                    (self.lab.home / "run/kirx/views" / ident).write_text("".join(f"{k}={x}\n" for k, x in v.items()))
                    env = {**self.env, "KIRX_REX_ATTACH": "python" if client == "python" else "", **here}
                    pid, fd = pty.fork()
                    if not pid:
                        os.execve(ROOT / "bin/kirx", ["kirx", "rex", "attach", "-S", self.lab.sock, "--", "block:" + ident], env)
                    try:
                        until("it is not shown", lambda: self.views()[ident]["VIEWER"] != v["VIEWER"])
                        got = self.views()[ident]
                        self.assertEqual({k: x for k, x in got.items() if k.startswith(("KITTY_", "LAST_"))}, here or {"LAST_KITTY_PID": "77"})
                        self.assertEqual([got[k] for k in ("BLOCK", "SESSION", "SERVER", "PID", "START")], [v[k] for k in ("BLOCK", "SESSION", "SERVER", "PID", "START")])
                        self.assertEqual(K.read(str(self.lab.home / "run/kirx/views" / ident))["viewer"], int(got["VIEWER"]))         # and it still has the lock
                    finally:
                        os.kill(pid, signal.SIGKILL)
                        os.waitpid(pid, 0)
                        os.close(fd)

    def test_the_shells_marks_and_the_keyboard_come_back(self):
        """Without them kitty finds no prompt to jump to, and Shift+Enter is Enter."""
        say = r"printf '\033]133;A\007one> \033]133;C\007ls\nfile\n\033]133;A\007two> \033[>1u'; sleep 60"
        p = self.keep("--", "sh", "-c", say)
        p.read(b"two> ")
        p = self.again(p)
        out = p.read(b"two> ")
        self.assertEqual((out.count(b"\x1b]133;A"), b"\x1b[=1;1u" in p.read(wait=.3)), (2, True), out)

    def test_one_terminal_is_in_one_window(self):
        p = self.keep("--", "sh", "-c", "echo the-one; sleep 60")
        p.read(b"the-one")
        (ident, v), = self.views().items()
        was, pid = ("--was", f"{ident}:{v['PID']}:{v['START']}"), v["PID"]
        p.kill()
        two = [self.keep(*was, "--only", "--", "sh", "-c", "echo plain; sleep 60") for _ in range(2)]
        for q in two:
            q.read(b"the-one", 1.5)
        self.assertEqual(sorted(b"the-one" in q.out for q in two), [False, True], [q.out for q in two])
        for client in (CLIENT, ROOT / "bin/kirx"):                 # `kirx rex attach` by hand, with either client
            with self.subTest(client=client.name):
                env = {**self.env, "KIRX_REX_ATTACH": "python"} if client.name == "kirx" else self.env
                argv = [str(client), *([str(ROOT / "bin/kittymux")] if client == CLIENT else []), "rex", "attach", "-S", self.lab.sock, "--", "block:" + ident]
                got = subprocess.run(["script", "-qec", shlex.join(argv), "/dev/null"], env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=20)
                self.assertIn(b"open in another window already", got.stdout)
        self.assertEqual(self.views()[ident]["PID"], pid)

    def between(self, name, says):
        """A way to Rex on which `says(data, send)` hands on what the server sends."""
        door, ends = self.lab.home / name, []
        self.ends = ends
        s = socket.socket(socket.AF_UNIX)
        s.bind(str(door))
        s.listen()

        def pump(a, b, back):
            try:
                while data := a.recv(1 << 16):
                    says(data, b.sendall) if back else b.sendall(data)
            except OSError:
                pass

        def serve():
            try:
                while True:
                    a, b = s.accept()[0], socket.socket(socket.AF_UNIX)
                    ends.extend((a, b))
                    b.connect(self.lab.sock.removeprefix("unix://"))
                    for x in ((a, b, False), (b, a, True)):
                        threading.Thread(target=pump, args=x, daemon=True).start()
            except OSError:
                pass
        threading.Thread(target=serve, daemon=True).start()
        self.addCleanup(lambda: (s.shutdown(socket.SHUT_RDWR), s.close(), [x.close() for x in ends]))
        return f"unix://{door}"

    def test_the_program_starts_when_its_output_is_heard(self):
        """Rex sends a picture first, which nobody needs of a new terminal. What the program printed before that was taken was in it, and lost."""
        log, ran = self.lab.home / "heard", []

        def late(data, send):
            i = data.find(b"\x1b_rex1;")
            if i >= 0 and not ran:
                send(data[:i])
                time.sleep(.3)
                ran.append(log.exists())
                data = data[i:]
            send(data)
        p = self.pane("-S", self.between("late", late), "--", "sh", "-c", f"echo x >>{log}; echo it-runs; sleep 60")
        self.assertIn(b"it-runs", p.read(b"it-runs"))
        self.assertEqual(ran, [False])

    def test_a_server_that_goes_silent_half_way_starts_nothing_twice(self):
        """The terminal is there and waits, and the answer that says so never comes."""
        log, quiet = self.lab.home / "ran", threading.Event()

        def half(data, send):
            if b"block_ids" in data:
                quiet.set()
            if not quiet.is_set():
                send(data)
        p = self.pane("-S", self.between("half", half), "--", "sh", "-c", f"echo x >>{log}; echo it-runs; sleep 60")
        p.read(b"it-runs")
        self.assertTrue(quiet.is_set())
        self.assertLess(time.monotonic() - p.t, 1.2)
        time.sleep(1)
        self.assertEqual(log.read_text(), "x\n")

    def test_nothing_of_ours_runs_where_nobody_can_see_it(self):
        where = self.lab.home / "run/kirx/views"
        where.mkdir(parents=True, mode=0o700)
        log = self.lab.home / "ran"
        where.chmod(0o500)                                          # its file cannot be written
        p = self.keep("--", "sh", "-c", f"echo x >>{log}; echo it-runs; sleep 60")
        p.read(b"it-runs")
        self.assertEqual((log.read_text(), Path(f"/proc/{p.pid}/comm").read_text().strip() in ("sh", "sleep")), ("x\n", True))
        where.chmod(0o700)
        for note in (self.lab.home / "run/kirx/unwell").glob("*"):
            note.unlink()
        q = self.keep("--", "sh", "-c", "echo lost; sleep 60")
        q.read(b"lost")
        (ident, v), = self.views().items()
        (where / ident).unlink()                                    # or it is lost later
        q.kill()
        env = {**self.env, "KITTYMUX_SOCKET_DIRS": "x", "KITTYMUX_REX_ENDPOINT": self.lab.sock}
        found, = K.alone(env)
        self.assertEqual((found["id"], str(found["pid"])), (ident, v["PID"]))
        r = self.keep("--was", K.was(found), "--only", "--", "sh")
        self.assertIn(b"lost", r.read(b"lost"))
        self.assertEqual(self.views()[ident]["PID"], v["PID"])

    def test_the_environment_is_in_no_file(self):
        mark = "x" * 20 + "-only-in-memory"
        p = self.keep("--", "sh", "-c", "echo got-$SECRET_OF_A_TAB; sleep 60", env={"SECRET_OF_A_TAB": mark})
        self.assertIn(b"got-" + mark.encode(), p.read(mark.encode()))
        time.sleep(.3)
        found = [f for f in self.lab.home.rglob("*") if f.is_file() and mark.encode() in f.read_bytes()]
        self.assertEqual(found, [])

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
        self.assertEqual((len(self.views()), self.views()[ident]["VIEWER"]), (1, str(q.pid)), r.out)
        self.assertIn(b"open in another window", r.out)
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
        sh = ("sh", "-c", "echo it-runs; sleep 60")
        new, old = self.keep("--", *sh), self.keep(*was, "--", *sh)
        try:
            new.read(b"it-runs", 5)
            self.assertLess(time.monotonic() - new.t, 1.3)              # no tab waits longer
            old.read("Connecting…".encode(), 5)
            self.assertLess(time.monotonic() - old.t, 1.6)
        finally:
            os.killpg(self.lab.server.pid, signal.SIGCONT)
        self.assertIn(b"$ ", old.read(b"$ ", 8))                        # what runs is shown as soon as Rex answers
        self.assertNotIn(b"it-runs", old.out)
        self.assertEqual(list(self.views()), [ident])
        self.assertEqual(self.views()[ident]["VIEWER"], str(old.pid))

    def test_a_pane_that_changes_its_size_as_it_opens_is_drawn_for_the_new_one(self):
        p = self.keep("--shell", "--", "/bin/bash", "--norc")
        p.read(b"$ ")
        p = self.again(p)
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
        for n, (sig, back) in enumerate(((signal.SIGTERM, True), (signal.SIGKILL, True), (signal.SIGKILL, False))):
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
                    time.sleep(2)                                       # the shells Rex put in place of what ended are not ours to end
                    self.assertEqual(len(self.lab.blocks()), n + 2)


if __name__ == "__main__":
    unittest.main()
