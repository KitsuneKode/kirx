"""The waiting card program, for real: a parent process, terminals, and cards it makes. Only kitty's own kitten runner is a stand-in."""
import array
import json
import os
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "python"))

import kittymux_warm as W  # noqa: E402

# the parent with a card that says what it is and what it was given, then waits for a line
PARENT = """
import json, os, sys, types
sys.path.insert(0, {python!r})
runner = types.ModuleType("kittens.runner")
kittens = types.ModuleType("kittens")
kittens.runner = runner
sys.modules["kittens"], sys.modules["kittens.runner"] = kittens, runner
count = []
def card(args):
    count.append(1)
    print(json.dumps(dict(pid=os.getpid(), sid=os.getsid(0), ppid=os.getppid(), tty=os.isatty(0), front=os.tcgetpgrp(0) == os.getpgrp(), args=args, count=len(count),
                          env=dict(os.environ), cwd=os.getcwd(), fds=sorted(os.listdir("/proc/self/fd")), files=[os.readlink("/proc/self/fd/" + f) for f in os.listdir("/proc/self/fd") if os.path.lexists("/proc/self/fd/" + f)], ls=card.remote_control(["ls"]).stdout)))
    input()
card.remote_control = lambda cmd, **how: types.SimpleNamespace(stdout="asked kitty")
runner.main = lambda: runner.import_kitten_main_module(0, 0)["start"](sys.argv[1:])
import kittymux_warm as W
W.IDLE_S = {idle}
{more}
W._load = lambda config, kit: {{"start": card, "end": None}}
W.serve()
"""


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux only, as the product")
class Program(unittest.TestCase):
    """A real parent, and a kitty that asks it."""
    idle = 60

    def setUp(self):
        self.runtime = self.enterContext(tempfile.TemporaryDirectory())
        self.name = W.address(self.runtime, "test")
        self.conn, self.parent = self.start()
        self.assertEqual(self.conn.recv(1), W.READY)

    def test_a_kitty_closed_while_this_loads_leaves_no_error(self):
        ours, theirs = socket.socketpair()
        ours.close()
        code = PARENT.format(python=os.path.join(ROOT, "python"), idle=60, more="")
        with theirs:
            r = subprocess.run([sys.executable, "-c", code, "", "", self.name + "2"], stdin=theirs, capture_output=True, text=True, timeout=20)
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def start(self, more="", python=None):
        ours, theirs = socket.socketpair()
        ours.settimeout(10)
        with theirs:
            parent = subprocess.Popen([sys.executable, "-c", PARENT.format(python=python or os.path.join(ROOT, "python"), idle=self.idle, more=more), "/cfg", "kit.py", self.name],
                                      stdin=theirs, stdout=subprocess.DEVNULL, start_new_session=True, env={"PATH": os.defpath})
        self.addCleanup(lambda: (ours.close(), parent.poll() is None and parent.kill(), parent.wait(10)))
        return ours, parent

    def connect(self):
        """Another kitty."""
        other = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(other.close)
        other.settimeout(10)
        other.connect(self.name)
        return other

    def ask(self, conn=None, words=None, send=True, remote=None):
        """(pid, kitty's end of its terminal), as kittymux_warm.fork and send do. Without `send` the pipe's end to write to stays open for `tell`."""
        conn = conn or self.conn
        master, slave = os.openpty()
        self.addCleanup(lambda: self.close(master))
        r, w = os.pipe()
        socket.send_fds(conn, [W.ASK], [slave, r, *([remote.fileno()] if remote else [])])
        os.close(slave)
        os.close(r)
        pid = int.from_bytes(conn.recv(4), "little")
        if send:
            with open(w, "w") as f:
                json.dump({"ls": None, "window": 42, "args": ["--page", "usage"], "cwd": "/", "env": {"ONLY": "this"}, **(words or {})}, f)
        else:
            os.close(w)
        return pid, master

    def close(self, fd):
        try:
            os.close(fd)
        except OSError:
            pass

    def said(self, master):
        text = b""
        while b"\n" not in text:
            self.assertTrue(select.select([master], [], [], 10)[0], text)
            text += os.read(master, 65536)
        return json.loads(text)

    def gone(self, pid, wait=5):
        end = time.monotonic() + wait
        while os.path.exists(f"/proc/{pid}") and time.monotonic() < end:
            time.sleep(.01)
        return not os.path.exists(f"/proc/{pid}")


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux only, as the product")
class Parent(Program):
    def test_no_connection_without_access_to_runtime_directory(self):
        # Another process of the same uid, in the same network namespace.
        # It can connect before search permission on the directory goes away.
        code = """
import socket, sys
with socket.socket(socket.AF_UNIX) as s:
    try:
        s.connect(sys.argv[1])
    except PermissionError:
        sys.exit(23)
    assert s.recv(1) == b'r'
"""
        def connect():
            return subprocess.run([sys.executable, "-c", code, self.name], timeout=5).returncode
        self.assertEqual(connect(), 0)
        os.chmod(self.runtime, 0o600)
        try:
            if os.access(self.runtime, os.X_OK):
                self.skipTest("privileged process can search the directory")
            self.assertEqual(connect(), 23)
        finally:
            os.chmod(self.runtime, 0o700)

    def test_the_program_is_the_helpers_own_and_the_environment_is_kittys(self):
        card = self.said(self.ask(words={"argv": ["/other", "other.py", "--page", "keys"], "env": {"PATH": "/home/me/.local/bin:/usr/bin", "KITTY_PID": "1"}})[1])
        self.assertEqual(card["args"][:2], ["/cfg", "kit.py"])
        self.assertEqual({k: v for k, v in card["env"].items() if k != "LC_CTYPE"},
                         {"PATH": "/home/me/.local/bin:/usr/bin", "KITTY_WINDOW_ID": "42", "KITTY_PID": str(os.getpid())}, "a card finds what kitty finds")

    def test_every_opening_is_the_same_as_the_first(self):
        for n in range(4):
            pid, master = self.ask(words={"ls": "[1]"} if n == 2 else None)
            card = self.said(master)
            self.assertEqual((card["pid"], card["sid"], card["ppid"], card["tty"], card["front"]), (pid, pid, os.getpid(), True, True),
                             "the files of its kitty are named after its parent's number")
            self.assertEqual(card["count"], 1, "something was left from the card before")
            self.assertEqual((card["args"], card["cwd"]), (["/cfg", "kit.py", "--page", "usage"], "/"))
            self.assertEqual({k: v for k, v in card["env"].items() if k != "LC_CTYPE"}, {"ONLY": "this", "KITTY_WINDOW_ID": "42", "KITTY_PID": str(os.getpid())}, "the parent's environment came along")
            self.assertEqual(card["ls"], "[1]" if n == 2 else "asked kitty")
            self.assertEqual(len(card["fds"]), 4, "0, 1, 2 and the listing itself: a kept socket would keep the parent or another kitty waiting")
            os.write(master, b"\n")
            self.assertTrue(self.gone(pid), "the card stayed")

    def test_two_kitties_at_once_never_mix(self):
        """Different socket, folder, environment, page and listing, asked for in the same moment, the words handed over in the other order."""
        kitties = []
        for n, conn in enumerate((self.conn, self.connect())):
            if n:
                self.assertEqual(conn.recv(1), W.READY)
            near, far = socket.socketpair()
            self.addCleanup(near.close)
            self.addCleanup(far.close)
            kitties.append((conn, near, os.readlink(f"/proc/self/fd/{far.fileno()}"), far))
        for round_ in range(3):
            tells, cards = [], []
            for n, (conn, _near, _link, far) in enumerate(kitties):
                master, slave = os.openpty()
                self.addCleanup(self.close, master)
                r, w = os.pipe()
                socket.send_fds(conn, [W.ASK], [slave, r, far.fileno()])
                os.close(slave)
                os.close(r)
                tells.append(w)
                cards.append((n, conn, master))
            pids = [int.from_bytes(conn.recv(4), "little") for _n, conn, _m in cards]
            for n in (1, 0):
                with open(tells[n], "w") as f:
                    json.dump({"ls": f"[{n}]", "window": 70 + n, "args": [f"--{n}"], "cwd": ("/", "/usr")[n], "env": {"MINE": str(n), f"ONLY_{n}": "x" * 24}}, f)
            for n, _conn, master in cards:
                card = self.said(master)
                env = {k: v for k, v in card["env"].items() if k != "LC_CTYPE"}
                fd = env.pop("KITTY_LISTEN_ON")
                self.assertEqual(env, {"MINE": str(n), f"ONLY_{n}": "x" * 24, "KITTY_WINDOW_ID": str(70 + n), "KITTY_PID": str(os.getpid())})
                self.assertEqual((card["pid"], card["ppid"], card["args"][2:], card["cwd"], card["ls"], card["count"]), (pids[n], os.getpid(), [f"--{n}"], ("/", "/usr")[n], f"[{n}]", 1))
                sockets = [f for f in card["files"] if f.startswith("socket:")]
                self.assertEqual(sockets, [kitties[n][2]], "its own kitty's socket, and no other")
                self.assertRegex(fd, r"^fd:\d+$")
                self.assertEqual(len({f for f in card["files"] if "/pts/" in f}), 1, "the other card's terminal")
            for _n, _conn, master in cards:
                os.write(master, b"\n")
            self.assertTrue(all(self.gone(p) for p in pids))

    def test_the_parent_holds_nothing_of_a_card(self):
        def files():
            return sorted(os.readlink(f"/proc/{self.parent.pid}/fd/{f}") for f in os.listdir(f"/proc/{self.parent.pid}/fd"))
        secret = "only-this-card-" + "x" * 24
        before = files()
        for _ in range(3):
            self.said(self.ask(words={"env": {"SECRET": secret}})[1])
        self.assertEqual(files(), before, "a terminal, a pipe or a socket of a card stayed with the parent, and the next card would get it")
        card = self.said(self.ask()[1])
        self.assertNotIn(secret, json.dumps(card))

    def test_another_user_gets_nothing(self):
        self.conn.close()
        self.parent.wait(5)
        conn, parent = self.start(more="os.getuid = lambda me=os.getuid(): me + 1")       # to this parent, everybody who knocks is somebody else
        self.assertEqual(conn.recv(1), W.READY)
        stranger = self.connect()
        self.assertEqual(stranger.recv(1), b"", "it was let in")
        with open(os.devnull) as null, self.assertRaises(OSError):
            for _ in range(20):
                socket.send_fds(stranger, [W.ASK], [null.fileno(), null.fileno()])
                time.sleep(.01)
        with open(f"/proc/{parent.pid}/task/{parent.pid}/children") as f:
            self.assertEqual(f.read(), "", "a card for a stranger")
        self.said(self.ask(conn)[1])
        with patch.object(W.os, "getuid", lambda me=os.getuid(): me + 1):
            self.assertFalse(W.mine(conn), "kitty would talk to somebody else's program")

    def test_a_parent_whose_code_changed_while_it_loaded_never_answers(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("warm", "sharedlib", "switches"):
                shutil.copy(os.path.join(ROOT, "python", f"kittymux_{name}.py"), d)
            self.name += "-changed"
            change = f"W._load = lambda config, kit: open({os.path.join(d, 'new.py')!r}, 'w').close()"
            conn, parent = self.start(python=d, more=f"early = True\n{change}\nW.serve()\nsys.exit()")
            self.assertEqual(conn.recv(1), b"")
            self.assertEqual(parent.wait(10), 0)

    def test_closing_the_overlay_ends_the_card_and_only_it(self):
        (one, first), (two, second) = self.ask(), self.ask()
        self.said(first), self.said(second)
        os.killpg(os.getpgid(one), signal.SIGHUP)                 # kitty's way to close a pane
        os.close(first)
        self.assertTrue(self.gone(one))
        self.assertTrue(os.path.exists(f"/proc/{two}"))
        os.close(second)                                          # kitty died: the terminal is gone
        self.assertTrue(self.gone(two))
        self.said(self.ask()[1])

    def test_an_overlay_that_never_came_leaves_nothing(self):
        pid, _master = self.ask(send=False)
        self.assertTrue(self.gone(pid))

    def test_kitties_share_it_and_it_ends_with_the_last(self):
        other = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(other.close)
        other.settimeout(10)
        other.connect(self.name)
        self.assertTrue(W.mine(other))
        self.assertEqual(other.recv(1), W.READY)
        self.said(self.ask()[1])
        self.conn.close()                                         # the kitty that started it quits
        self.assertEqual(self.said(self.ask(other)[1])["count"], 1)
        self.assertIsNone(self.parent.poll())
        other.close()
        self.assertEqual(self.parent.wait(5), 0)

    def test_two_started_at_once_become_one(self):
        late, second = self.start()
        self.assertEqual(late.recv(1), b"", "it must say nothing, so that its kitty connects to the first")
        self.assertEqual(second.wait(10), 0)
        self.said(self.ask()[1])

    def test_it_uses_no_cpu_while_it_waits(self):
        def ticks():
            with open(f"/proc/{self.parent.pid}/stat") as f:
                return sum(map(int, f.read().rsplit(")", 1)[1].split()[11:13]))
        time.sleep(.1)
        before = ticks()
        time.sleep(.5)
        self.assertEqual(ticks(), before)
        self.assertEqual(len(os.listdir(f"/proc/{self.parent.pid}/task")), 1, "a second thread would be missing in every copy")

    def test_nonsense_loses_the_connection_not_the_parent(self):
        bad = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(bad.close)
        bad.settimeout(10)
        bad.connect(self.name)
        bad.recv(1)
        with open(os.devnull) as null:
            bad.sendmsg([b"x"], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [null.fileno()]))])
        self.assertEqual(bad.recv(1), b"")
        self.said(self.ask()[1])


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux only, as the product")
class Leaving(Parent):
    """Everything above is also true of a parent that leaves soon, as long as cards keep coming."""
    idle = 1.5

    def test_it_leaves_after_the_last_card_and_the_open_card_stays(self):
        time.sleep(.8)
        pid, master = self.ask()
        asked = time.monotonic()
        self.said(master)
        self.parent.wait(10)
        self.assertGreater(time.monotonic() - asked, 1.4, "it did not count from the last card")
        os.write(master, b"\n")
        self.assertTrue(self.gone(pid))
        self.assertEqual(self.conn.recv(1), b"", "kitty cannot see that it left")
        again, second = self.start()                              # the address is free again
        self.assertEqual(again.recv(1), W.READY)
        self.said(self.ask(again)[1])
        self.assertIsNone(second.poll())


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux only, as the product")
class Upgrade(Program):
    def test_after_an_upgrade_the_old_parent_leaves(self):
        """kitty's side and a real parent: the code changes, the next card does not use it, and it ends."""
        rt = types.SimpleNamespace(conn=self.conn, name="old", ready=True, timer=None, code=None)
        self.conn.setblocking(False)
        with patch.object(W, "_RT", rt), patch.object(W, "name", lambda: "old"):
            self.assertTrue(W.ready())
            with patch.object(W, "name", lambda: "new"):
                self.assertFalse(W.ready())
        self.assertEqual(self.parent.wait(5), 0)


class Kitty(unittest.TestCase):
    """kitty's side: when it may use the parent, and that it never waits for one."""

    def setUp(self):
        self.ours, self.theirs = socket.socketpair()
        self.ours.setblocking(False)
        self.addCleanup(lambda: (self.ours.close(), self.theirs.close()))
        self.rt = types.SimpleNamespace(conn=self.ours, name="here", ready=False, timer=None, code=None)
        self.enterContext(patch.object(W, "_RT", self.rt))
        self.enterContext(patch.object(W, "name", lambda: "here"))
        kitty, child = types.ModuleType("kitty"), types.ModuleType("kitty.child")
        kitty.child, child.openpty = child, os.openpty
        self.enterContext(patch.dict(sys.modules, {"kitty": kitty, "kitty.child": child}))
        self.child = types.SimpleNamespace(remote_control_fd=-1, resolved_exe="/usr/bin/kitty", argv=["kitty"], get_final_env=lambda: ({"A": "1"}, False))

    def test_a_hint_after_expiry_restarts_even_with_an_unread_greeting(self):
        self.theirs.send(W.READY)
        self.theirs.close()
        with patch("kittymux_timers.add", return_value=11) as add:
            W.hint()
            W.hint()
            add.assert_called_once_with(W.__name__, "_start", 0.0, False)
        self.assertIsNone(self.rt.conn)

    def test_a_hint_keeps_a_loading_or_ready_parent(self):
        with patch("kittymux_timers.add") as add:
            W.hint()
            self.theirs.send(W.READY)
            W.hint()
            self.assertTrue(W.ready())
            add.assert_not_called()

    def test_still_loading_then_ready_then_gone(self):
        self.assertFalse(W.ready())
        self.assertIs(self.rt.conn, self.ours, "it would be started again and again")
        self.theirs.send(W.READY)
        self.assertTrue(W.ready() and W.ready())
        self.rt.ready = False
        self.theirs.close()
        self.assertFalse(W.ready())
        self.assertIsNone(self.rt.conn)

    def test_a_killed_parent_with_unread_ready_is_detected_by_ready(self):
        self.theirs.send(W.READY)
        self.theirs.close()
        self.assertFalse(W.ready())
        self.assertIsNone(self.rt.conn)

    def test_another_code_or_setting_is_another_parent(self):
        self.theirs.send(W.READY)
        self.assertTrue(W.ready())
        with patch.object(W, "name", lambda: "upgraded"):
            self.assertFalse(W.ready())
        self.assertIsNone(self.rt.conn)
        self.assertEqual(self.theirs.recv(1), b"", "the old parent would wait for ever")

    def test_a_stuck_startup_is_released(self):
        self.rt.deadline = time.monotonic() - 1
        self.assertFalse(W.ready())
        self.assertIsNone(self.rt.conn)
        self.assertEqual(self.theirs.recv(1), b"")

    def test_truncated_pid_is_not_a_child(self):
        self.theirs.send(W.READY + bytes([7]))
        self.theirs.shutdown(socket.SHUT_WR)
        fd = W.fork(self.child)
        if fd is not None:
            for part in (fd, self.child.child_fd, self.child.terminal_ready_fd):
                os.close(part)
        self.assertIsNone(fd)
        self.assertIsNone(self.rt.conn)

    def test_only_load_time_settings_go_to_the_waiting_program(self):
        with patch.object(W, "_env", lambda: {"REX_TOKEN": "private", "KITTYMUX_TARGET": "unix:/one", "KITTYMUX_STATE": "/state",
                                             "KIRX_SECRET": "private", "HOME_EXTRA": "private", "LANG": "C"}):
            self.assertEqual(W.shared(), {"KITTYMUX_STATE": "/state", "LANG": "C"})

    def test_an_upgrade_preserving_size_and_mtime_changes_the_parent(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(W, "HERE", folder):
            name = os.path.join(folder, "one.py")
            with open(name, "w") as f:
                f.write("1")
            old, when = W.stamp(), os.stat(name).st_mtime_ns
            os.rename(name, name + ".old")
            with open(name, "w") as f:
                f.write("2")
            os.utime(name, ns=(when, when))
            self.assertNotEqual(W.stamp(), old)

    def test_the_answer_makes_it_kittys_child(self):
        self.theirs.send(W.READY + (4321).to_bytes(4, "little"))
        tell = W.fork(self.child)
        self.assertEqual((self.child.pid, self.child.forked, self.child.final_env), (4321, True, {"A": "1"}))
        self.assertFalse(os.get_blocking(self.child.child_fd))
        for fd in (tell, self.child.child_fd, self.child.terminal_ready_fd):
            os.close(fd)

    def test_a_parent_too_busy_to_answer_costs_a_moment_and_is_let_go(self):
        self.theirs.send(W.READY)
        open_before, began = len(os.listdir("/proc/self/fd")), time.monotonic()
        self.assertIsNone(W.fork(self.child))
        self.assertLess(time.monotonic() - began, W.ANSWER_S + .2)
        self.assertIsNone(self.rt.conn, "a late answer would be taken for the next card's")
        self.assertFalse(hasattr(self.child, "pid"), "kitty starts the program itself now")
        self.assertEqual(len(os.listdir("/proc/self/fd")), open_before - 1, "a terminal or a pipe stayed open")

    def test_one_that_left_since_the_last_card_costs_no_wait(self):
        self.theirs.send(W.READY)
        self.assertTrue(W.ready())
        self.theirs.close()
        began = time.monotonic()
        self.assertIsNone(W.fork(self.child))
        self.assertLess(time.monotonic() - began, .05)
        self.assertIsNone(self.rt.conn, "no other one would be started")

    def test_an_open_card_does_not_keep_the_next_parent_from_starting(self):
        """It is started behind the first card after the last one left, and that card stays open as long as somebody reads it."""
        import kittymux_above as A
        boss = types.SimpleNamespace(current_visual_select=None, mouse_handler=lambda ev: None, visual_window_select_mouse_handler=None)
        with patch.object(A, "drawn", lambda: True), patch.dict(os.environ, {"KITTYMUX_PANEL": ""}):
            self.assertFalse(A.usable(boss), "the card holds the pointer")
            self.assertEqual(W.wanted(), sys.platform.startswith("linux"))
        with patch.object(A, "drawn", lambda: False):
            self.assertFalse(W.wanted() or A.usable(boss))

    def test_what_a_card_chose_may_ask_before_kitty_has_removed_the_card(self):
        import kittymux_above as A
        card = A.Layer.__new__(A.Layer)
        boss = types.SimpleNamespace(current_visual_select=None, mouse_handler=card.mouse, visual_window_select_mouse_handler=None, window_id_map={5: 1})
        card.boss, card.overlay, card.previous = boss, types.SimpleNamespace(id=5), None
        let_go = patch.dict(sys.modules, {"kitty": types.ModuleType("kitty"), "kitty.fast_data_types": types.SimpleNamespace(redirect_mouse_handling=lambda on: None)})
        with patch.object(A, "drawn", lambda: True), let_go:
            self.assertFalse(A.usable(boss), "an open card keeps the pointer")
            boss.window_id_map.clear()                      # its program is over
            self.assertTrue(A.usable(boss))
            self.assertIsNone(boss.mouse_handler)

    def test_no_insecure_fallback_for_a_missing_or_shared_runtime(self):
        self.assertFalse(W.address("", "test"))
        with tempfile.TemporaryDirectory() as d:
            path = W.address(d, "test")
            folder = os.path.dirname(path)
            self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700)
            os.chmod(folder, 0o755)
            self.assertFalse(W.address(d, "test"))
            os.rmdir(folder)
            os.symlink(d, folder)
            self.assertFalse(W.address(d, "test"))
            self.assertFalse(W.address(d, "x" * 108))

    def test_the_name_says_what_was_loaded(self):
        kitty = types.ModuleType("kitty.constants")
        kitty.config_dir, kitty.kitty_exe, kitty.version = "/cfg", lambda: "/usr/bin/kitty", (0, 51, 1)
        self.doCleanups()
        with patch.dict(sys.modules, {"kitty": types.ModuleType("kitty"), "kitty.constants": kitty}), tempfile.TemporaryDirectory() as d, patch.object(W, "HERE", d), patch.dict(os.environ, XDG_RUNTIME_DIR=d):
            def named(**env):
                with patch.object(W, "_env", lambda: env):
                    return W.name()
            one = named(HOME="/home/me", DISPLAY=":1", KITTY_PID="7")
            self.assertEqual(one, named(HOME="/home/me", DISPLAY=":2", KITTY_PID="8"), "two kitties of one login do not share")
            self.assertNotEqual(one, named(HOME="/home/me", KITTYMUX_STATE="/elsewhere"))
            with open(os.path.join(d, "new.py"), "w") as f:
                f.write("x")
            self.assertNotEqual(one, named(HOME="/home/me", DISPLAY=":1"), "an upgrade would meet the old code")
            with patch.object(W, "_env", lambda: {"HOME": "/home/me", "KITTY_LISTEN_ON": "unix:/a", "KITTY_PID": "7", "MY_TOKEN": "x" * 24}):
                self.assertEqual(W.shared(), {"HOME": "/home/me"}, "the parent was given something its name does not tell")
            self.assertLess(len(one), 108, "longer than a socket's name may be")

    def test_another_painter_or_a_new_build_of_it_is_another_parent(self):
        """The parent has loaded the painter, so a card from it would be drawn with the old one."""
        import kittymux_switches
        kitty = types.ModuleType("kitty.constants")
        kitty.config_dir, kitty.kitty_exe, kitty.version = "/cfg", lambda: "/usr/bin/kitty", (0, 51, 1)
        self.doCleanups()
        d = self.enterContext(tempfile.TemporaryDirectory())
        lib, state = Path(d, "lib.so"), os.path.join(d, "state")
        with patch.dict(sys.modules, {"kitty": types.ModuleType("kitty"), "kitty.constants": kitty}), patch.object(W, "LIB", lib), patch.dict(os.environ, XDG_RUNTIME_DIR=d):
            def named(**env):
                with patch.object(W, "_env", lambda: {"KITTYMUX_STATE": state, **env}):
                    return W.name()
            names = [named(), named(KITTYMUX_PAINTER="rust")]
            kittymux_switches.set_painter(state, "rust")
            names.append(named())
            for build in "12":
                lib.with_suffix(".new").write_text(build)
                lib.with_suffix(".new").replace(lib)
                names.append(named())
            self.assertEqual(len(set(names)), 5, names)
            self.assertEqual(named(), names[-1])

    def test_helper_waits_at_least_five_minutes(self):
        self.assertGreaterEqual(W.IDLE_S, 300.0)

    def test_cold_above_palette_receives_listing_and_fast_cwd(self):
        calls = []
        class FakeChild:
            def fork(self):
                return 0
        fake_child_mod = sys.modules["kitty.child"]
        fake_child_mod.Child = FakeChild
        runner = types.ModuleType("kittens.runner")
        runner.compile = compile
        runner.import_kitten_main_module = lambda c, k: {"start": None, "end": None}
        kittens = types.ModuleType("kittens")
        kittens.runner = runner
        boss = types.SimpleNamespace(
            list_os_windows=lambda: [{"id": 1, "tabs": [{"id": 1, "windows": [{"id": 7, "env": {"SECRET": "1"}}]}]}],
            run_kitten_with_metadata=lambda kit, **kw: calls.append((kit, kw)) or None,
        )
        origin = types.SimpleNamespace(child=types.SimpleNamespace(child_fd=None, current_cwd="/tmp/proj", cwd="/tmp/proj"))
        with patch.dict(sys.modules, {"kittens": kittens, "kittens.runner": runner}), patch.object(W, "ready", return_value=False), \
                patch.object(W, "keep"):
            W.run(boss, origin, W.KIT, ("--origin", "7", "--page", "palette", "--above", "[800, 600, 1, 0, 0]"))
        self.assertEqual(len(calls), 1)
        kw = calls[0][1]
        self.assertEqual(kw["cwd"], "/tmp/proj")
        data = json.loads(kw["input_data"].decode())
        self.assertNotIn("env", data[0]["tabs"][0]["windows"][0])

    def test_compiled_caches_kitten_module_until_file_changes(self):
        with tempfile.TemporaryDirectory() as d:
            kit = Path(d, "palette-kit.py")
            kit.write_text("x = 1\n")
            loads = []
            runner = types.ModuleType("kittens.runner")
            runner.compile = compile
            runner.import_kitten_main_module = lambda cfg, path: (loads.append((cfg, path)), {"n": len(loads)})[1]
            kittens = types.ModuleType("kittens")
            kittens.runner = runner
            with patch.dict(sys.modules, {"kittens": kittens, "kittens.runner": runner}), patch.object(W, "KIT", str(kit)):
                with W._compiled():
                    first = runner.import_kitten_main_module("/cfg", str(kit))
                    second = runner.import_kitten_main_module("/cfg", str(kit))
                self.assertIs(first, second)
                self.assertEqual(len(loads), 1)
                kit.write_text("x = 22\n")
                with W._compiled():
                    third = runner.import_kitten_main_module("/cfg", str(kit))
                self.assertIsNot(first, third)
                self.assertEqual(len(loads), 2)

    def test_font_pt_argument_skips_config_read(self):
        from unittest.mock import MagicMock
        from tests.test_modal import _load_palette
        pk = _load_palette()
        pk._RT.args = ["palette-kit.py", "--font-pt", "13.5", "--page", "usage"]
        ui = pk.Palette("usage")
        ui.screen_size, ui.write, ui._open = MagicMock(), MagicMock(), MagicMock()
        with patch.object(pk, "_rc", return_value=""), patch.object(pk, "_pixels", return_value=False), \
                patch.object(pk, "_read_font_size", side_effect=AssertionError("should not read config")):
            ui.initialize()
        self.assertEqual(ui.font_pt, 13.5)

    def test_cold_palette_import_defers_unused_modules(self):
        import subprocess
        py = os.path.join(os.path.dirname(__file__), "..", "python")
        code = (
            "import sys; "
            f"sys.path.insert(0, {py!r}); "
            "import kittymux_palette, kittymux_projectcard; "
            "loaded = {m for m in ('kittymux_rex', 'kittymux_rexclient', 'kittymux_ui', 'kittymux_activity', 'kittymux_answercard', 'kittymux_goto') if m in sys.modules}; "
            "assert not loaded, f'eagerly imported: {sorted(loaded)}'"
        )
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_reload_drops_cached_compiled_module_when_imported_helper_changes(self):
        import importlib
        import kittymux_reload
        with tempfile.TemporaryDirectory() as d:
            helper_name = "kittymux_tmp_reload_helper"
            helper = Path(d, f"{helper_name}.py")
            kit = Path(d, "palette-kit.py")
            helper.write_text('VALUE = "v1"\n')
            kit.write_text(f"import {helper_name}\ndef read():\n    return {helper_name}.VALUE\n")
            sys.path.insert(0, d)
            self.addCleanup(lambda: sys.path.remove(d) if d in sys.path else None)
            self.addCleanup(lambda: sys.modules.pop(helper_name, None))

            def real_import(_cfg, path):
                ns = {"__file__": path, "__name__": "palette_kit"}
                exec(compile(Path(path).read_text(), path, "exec"), ns)
                return ns

            runner = types.ModuleType("kittens.runner")
            runner.compile = compile
            runner.import_kitten_main_module = real_import
            kittens = types.ModuleType("kittens")
            kittens.runner = runner
            with patch.dict(sys.modules, {"kittens": kittens, "kittens.runner": runner}), patch.object(W, "KIT", str(kit)):
                W._RT.code = W._RT.mod = None
                with W._compiled():
                    first = runner.import_kitten_main_module("/cfg", str(kit))
                self.assertEqual(first["read"](), "v1")
                helper.write_text('VALUE = "v2-updated"\n')
                importlib.invalidate_caches()
                kittymux_reload.reload_all()
                with W._compiled():
                    second = runner.import_kitten_main_module("/cfg", str(kit))
                self.assertIsNot(first, second)
                self.assertEqual(second["read"](), "v2-updated")

    def test_layer_methods_are_safe_after_finish_double_finish_and_other_card(self):
        import kittymux_above as above
        import kittymux_rest as rest
        fdt = types.ModuleType("kitty.fast_data_types")
        fdt.GLFW_MOUSE_BUTTON_LEFT = 0
        fdt.redirect_mouse_handling = lambda _on: None
        fdt.set_window_padding = lambda *a: None
        fdt.set_window_render_data = lambda *a: None
        fdt.set_window_title_bar_render_data = lambda *a: None
        fdt.update_window_visibility = lambda *a: None
        fdt.mark_os_window_dirty = lambda *a: None
        fdt.remove_window = lambda *a: None
        fdt.wakeup_main_loop = lambda: None
        fdt.viewport_for_window = lambda _osw: (types.SimpleNamespace(left=0, right=800), None, 800, 600, 8, 16)
        fdt.pt_to_px = lambda _pt, _osw: 96
        kitty = types.ModuleType("kitty")
        kitty.fast_data_types = fdt

        def mk_win(wid):
            w = types.SimpleNamespace(
                id=wid, os_window_id=1, tab_id=1, title="t", destroyed=False, is_focused=True,
                is_visible_in_layout=True, show_title_bar=True, geometry=(0, 0, 800, 600),
                screen=object(), actions_on_focus_change=[], actions_on_removal=[],
                watchers=types.SimpleNamespace(on_set_user_var=[]), kitten_result=None,
                written=[],
            )
            w.set_title = lambda t: setattr(w, "title", t)
            w.add_kitten_result_processor = lambda cb: None
            w.set_geometry = lambda g: None
            w.set_visible_in_layout = lambda v: None
            w.update_effective_padding = lambda: None
            w.tabref = lambda: None
            w.write_to_child = lambda data: w.written.append(data)
            return w

        boss = types.SimpleNamespace(current_visual_select=False, mouse_handler=None, visual_window_select_mouse_handler=object())
        origin, overlay = mk_win(1), mk_win(2)
        closed = []
        with patch.dict(sys.modules, {"kitty": kitty, "kitty.fast_data_types": fdt}), \
                patch.object(rest, "card_opened", lambda: None), \
                patch.object(rest, "card_closed", lambda: closed.append(1)):
            layer = above.Layer(boss, origin, overlay, (800, 600, 1.0, 0, 0), None)
            layer.size, layer.place = [330, 400, 100], (100, 100)
            # Another card takes mouse_handler before this layer finishes.
            other_mouse = object()
            boss.mouse_handler = other_mouse
            layer.finish()
            layer.finish()
            self.assertEqual(len(closed), 1, "finish called twice must only close once")
            self.assertIs(boss.mouse_handler, other_mouse, "finish must not clobber another card's mouse_handler")
            # Late callbacks after finish must return quietly without AttributeError.
            ev = types.SimpleNamespace(x=120, y=120, button=0, action=1)
            layer.focus(overlay, True)
            layer.focus(overlay, False)
            layer.mouse(ev)
            layer.frame(overlay, [330, 400, 100])
            layer.frame(overlay, "text")
            layer.text()
            layer.moved()
            layer.paint()
            layer.page_open(boss, overlay, {"key": "kittymux_modal_kind", "value": "palette"})
            # Preview.spaces after finish must also return quietly.
            prev = above.Preview.__new__(above.Preview)
            prev.ids, prev.origin, prev.screen, prev.geometry = (1, 1, 9), origin, object(), origin.geometry
            prev.finish()
            prev.spaces((0, 0, 0, 0))

    def test_listing_reads_foreground_group_for_wrapped_agents_and_keeps_fast_path(self):
        import fcntl
        import pty
        import subprocess
        import termios
        import kittymux_agents as A
        import kittymux_palette as P
        with tempfile.TemporaryDirectory() as d:
            fake_claude = Path(d, "claude")
            fake_claude.write_text("#!/bin/sh\nsleep 15\n")
            fake_claude.chmod(0o755)
            wrapper = Path(d, "run-agent.sh")
            wrapper.write_text(f"#!/bin/sh\n{fake_claude}\n")
            wrapper.chmod(0o755)
            class FakeTab:
                def __init__(self, win):
                    self.id, self.name, self.title, self.active_window, self.session_name = 1, "", "Work", win, ""
                    self._wins = [win]
                def __iter__(self):
                    return iter(self._wins)

            for label, cmd in (("shell-script", ["/bin/sh", str(wrapper)]),
                               ("env-wrapper", ["/usr/bin/env", "KIRX_WRAP=1", "/bin/sh", str(wrapper)])):
                with self.subTest(label):
                    master, slave = pty.openpty()
                    # Its controlling terminal, as kitty gives it: bash takes one by itself, dash does not.
                    proc = subprocess.Popen(cmd, stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                                            preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0))
                    os.close(slave)
                    try:
                        # Wait until the child `claude` process is running in the foreground pgrp.
                        deadline = time.monotonic() + 3.0
                        found_child = False
                        while time.monotonic() < deadline:
                            pgrp = os.tcgetpgrp(master)
                            if pgrp > 0:
                                with os.scandir("/proc") as entries:
                                    for entry in entries:
                                        if not entry.name.isdigit():
                                            continue
                                        try:
                                            stat = Path(entry.path, "stat").read_text()
                                            if int(stat.rsplit(")", 1)[1].split()[2]) == pgrp:
                                                raw = Path(entry.path, "cmdline").read_bytes()
                                                if b"claude" in raw and int(entry.name) != pgrp:
                                                    found_child = True
                                                    break
                                        except OSError:
                                            pass
                            if found_child:
                                break
                            time.sleep(0.03)
                        self.assertTrue(found_child, f"fake claude never spawned under {label}")
                        child = types.SimpleNamespace(child_fd=master, pid=proc.pid, argv=cmd, current_cwd=d, cwd=d)
                        win = types.SimpleNamespace(id=7, title="Work", is_focused=True, child=child, user_vars={}, session_name="", overlay_parent=None)
                        tab = FakeTab(win)
                        tm = types.SimpleNamespace(tabs=[tab], active_tab=tab, wm_class="kitty")
                        boss = types.SimpleNamespace(os_window_map={1: tm}, active_tab_manager=tm)
                        data = json.loads(W.listing(boss))
                        fg = data[0]["tabs"][0]["windows"][0]["foreground_processes"]
                        self.assertTrue(any(A.agent_in(p["cmdline"]) == "claude" for p in fg), f"{label}: claude missing from {fg}")
                        tabs = P.tabs_from_ls(data, {}, 7, time.monotonic(), 15.0, os.getpid())
                        self.assertEqual(tabs[0]["agent"], "claude", f"{label}: palette lost agent name: {tabs}")
                        import kittymux_forks as forks
                        import kittymux_projectcard as pc
                        fake_fork = types.SimpleNamespace(busy=False, stamp="s")
                        with patch.object(forks, "resolve", return_value=fake_fork) as resolve:
                            rows = pc.context_rows(data, data[0]["tabs"][0]["windows"][0], d)
                        resolve.assert_called_once()
                        self.assertTrue(any(r["title"] == "Fork conversation" for r in rows), f"{label}: Fork hidden: {rows}")
                    finally:
                        try:
                            os.killpg(proc.pid, 9)
                        except OSError:
                            pass
                        proc.wait()
                        os.close(master)
        # Fast path: plain interactive shell and direct agent do NOT scan /proc.
        with patch.object(W, "_pgrp_members", side_effect=AssertionError("fast path must not scan /proc")):
            with patch("os.tcgetpgrp", return_value=os.getpid()):
                with patch.object(W, "_read_cmdline", return_value=["-zsh"]):
                    res = W._fg_proc(types.SimpleNamespace(child_fd=0, pid=os.getpid(), argv=["-zsh"]), "/tmp")
                    self.assertEqual(res[0]["cmdline"], ["-zsh"])
                with patch.object(W, "_read_cmdline", return_value=["claude", "--resume", "abc"]):
                    res = W._fg_proc(types.SimpleNamespace(child_fd=0, pid=999999, argv=["zsh"]), "/tmp")
                    self.assertEqual(res[0]["cmdline"], ["claude", "--resume", "abc"])


if __name__ == "__main__":
    unittest.main()
