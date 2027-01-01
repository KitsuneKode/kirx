"""The waiting card program, for real: a parent process, terminals, and cards it makes. Only kitty's own kitten runner is a stand-in."""
import array
import json
import os
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time
import types
import unittest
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
                          env=dict(os.environ), cwd=os.getcwd(), fds=sorted(os.listdir("/proc/self/fd")), ls=card.remote_control(["ls"]).stdout)))
    input()
card.remote_control = lambda cmd, **how: types.SimpleNamespace(stdout="asked kitty")
runner.main = lambda: runner.import_kitten_main_module(0, 0)["start"](sys.argv[1:])
import kittymux_warm as W
W.IDLE_S = {idle}
W._load = lambda config, kit: {{"start": card, "end": None}}
W.serve()
"""


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux only, as the product")
class Parent(unittest.TestCase):
    idle = 60

    def setUp(self):
        self.name = f"\0kirx-test-{os.getpid()}-{time.monotonic_ns()}"
        self.conn, self.parent = self.start()
        self.assertEqual(self.conn.recv(1), W.READY)

    def start(self):
        ours, theirs = socket.socketpair()
        ours.settimeout(10)
        with theirs:
            parent = subprocess.Popen([sys.executable, "-c", PARENT.format(python=os.path.join(ROOT, "python"), idle=self.idle), "/cfg", "kit.py", self.name[1:]],
                                      stdin=theirs, stdout=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(lambda: (ours.close(), parent.poll() is None and parent.kill(), parent.wait(10)))
        return ours, parent

    def ask(self, conn=None, words=None, send=True):
        """(pid, kitty's end of its terminal), as kittymux_warm.fork and send do."""
        conn = conn or self.conn
        master, slave = os.openpty()
        self.addCleanup(lambda: self.close(master))
        r, w = os.pipe()
        socket.send_fds(conn, [W.ASK], [slave, r])
        os.close(slave)
        os.close(r)
        pid = int.from_bytes(conn.recv(4), "little")
        if send:
            with open(w, "w") as f:
                json.dump({"ls": None, "argv": ["/cfg", "kit.py", "--page", "usage"], "cwd": "/", "env": {"ONLY": "this"}, **(words or {})}, f)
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

    def test_every_opening_is_the_same_as_the_first(self):
        for n in range(4):
            pid, master = self.ask(words={"ls": "[1]"} if n == 2 else None)
            card = self.said(master)
            self.assertEqual((card["pid"], card["sid"], card["ppid"], card["tty"], card["front"]), (pid, pid, self.parent.pid, True, True))
            self.assertEqual(card["count"], 1, "something was left from the card before")
            self.assertEqual((card["args"], card["cwd"]), (["/cfg", "kit.py", "--page", "usage"], "/"))
            self.assertEqual({k: v for k, v in card["env"].items() if k != "LC_CTYPE"}, {"ONLY": "this"}, "the parent's environment came along")
            self.assertEqual(card["ls"], "[1]" if n == 2 else "asked kitty")
            self.assertEqual(len(card["fds"]), 4, "0, 1, 2 and the listing itself: a kept socket would keep the parent or another kitty waiting")
            os.write(master, b"\n")
            self.assertTrue(self.gone(pid), "the card stayed")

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

    def test_still_loading_then_ready_then_gone(self):
        self.assertFalse(W.ready())
        self.assertIs(self.rt.conn, self.ours, "it would be started again and again")
        self.theirs.send(W.READY)
        self.assertTrue(W.ready() and W.ready())
        self.rt.ready = False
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

    def test_the_name_says_what_was_loaded(self):
        kitty = types.ModuleType("kitty.constants")
        kitty.config_dir, kitty.kitty_exe, kitty.version = "/cfg", lambda: "/usr/bin/kitty", (0, 51, 1)
        self.doCleanups()
        with patch.dict(sys.modules, {"kitty": types.ModuleType("kitty"), "kitty.constants": kitty}), tempfile.TemporaryDirectory() as d, patch.object(W, "HERE", d):
            def named(**env):
                with patch.object(W, "_env", lambda: env):
                    return W.name()
            one = named(HOME="/home/me", DISPLAY=":1", KITTY_PID="7")
            self.assertEqual(one, named(HOME="/home/me", DISPLAY=":2", KITTY_PID="8"), "two kitties of one login do not share")
            self.assertNotEqual(one, named(HOME="/home/me", KITTYMUX_STATE="/elsewhere"))
            with open(os.path.join(d, "new.py"), "w") as f:
                f.write("x")
            self.assertNotEqual(one, named(HOME="/home/me", DISPLAY=":1"))
            self.assertLess(len(one), 108, "longer than a socket's name may be")


if __name__ == "__main__":
    unittest.main()
