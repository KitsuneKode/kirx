"""`kirx keep-pane`, the overlay of a move: what it asks at the last moment, and how it carries on here. In a real terminal of its own."""
import base64
import fcntl
import json
import os
import pathlib
import pty
import select
import signal
import struct
import sys
import tempfile
import termios
import time
import tty
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "python"))
import kittymux_keepalive as K  # noqa: E402
from kirx_cli import keep  # noqa: E402


def agent(*argv, cwd="/", env=None):
    return K.Agent(5, "claude", "conv", argv or ("claude", "--resume", "conv"), cwd, env or {k: os.environ[k] for k in ("PATH", "TERM") if k in os.environ}, "", ((1, "1"),))


class Pane:
    """The pane below and its kitty."""
    def __init__(self, **now):
        self.id, self.overlay, self.what = 5, "9", now

    def now(self):
        return self.what

    def row(self):
        return dict(id=5, pid=0, cwd="/", fg=[dict(pid=1, cmdline=["claude"])])

    def close(self):
        os.write(1, b"CLOSED")

    def rex_list(self, session):
        os.write(1, f"LIST {session!r}".encode())

    def _kitty(self, *cmd):
        return 0, ""


class Terminal(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def run_in(self, work, keys=(), until=None):
        """Run `work()` with a terminal as its input and output; `keys`: (wait for these words, press these). → (what it wrote, its exit code)."""
        pid, fd = pty.fork()
        if pid == 0:
            code = 99
            try:
                fcntl.ioctl(1, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 90, 0, 0))
                code = work()
            finally:
                os._exit(code)
        out, keys, end = b"", list(keys), time.monotonic() + 15
        while time.monotonic() < end:
            if select.select([fd], [], [], .1)[0]:
                try:
                    data = os.read(fd, 9999)
                except OSError:
                    break
                if not data:
                    break
                out += data
            if keys and keys[0][0] in out:
                time.sleep(.1)                            # what came before the question is thrown away
                os.write(fd, keys.pop(0)[1])
        else:
            os.kill(pid, signal.SIGKILL)
        os.close(fd)
        return out.decode("utf-8", "replace"), os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])

    def keep(self, pane, moved, told=False, **stop):
        def move(agent, connect, view, sure, say):
            if not sure():
                raise K.Cannot(K.CHANGED)
            moved(agent)

        def work():
            os.environ["KITTYMUX_STATE"] = self.dir
            old = termios.tcgetattr(0)
            tty.setraw(0)
            who = stop.pop("agent", None) or agent()
            with patch.object(K, "read", lambda *a, **k: who), patch.object(K, "move", move), patch.object(K, "same", lambda a: True), \
                    patch.object(K, "copies", lambda *a: stop.get("copies", ())):
                return keep._keep(keep.Screen(1), pane, (1, "1", "conv"), told, old)
        return work

    def test_it_became_busy_after_the_question(self):
        words = b"Claude Code is working."
        pane = Pane(busy="Claude Code is working.")
        for key, code in ((b"\r", 1), (b"\x1b", 1), (b"n", 1), (b"y", 0)):
            with self.subTest(key=key):
                out, got = self.run_in(self.keep(pane, lambda a: None), [(words, key)])
                self.assertEqual(got, code, out)
        out, got = self.run_in(self.keep(pane, lambda a: None, told=True))
        self.assertEqual((got, "working" in out), (0, False))         # the question said so

    def test_a_kitty_that_does_not_say(self):
        out, got = self.run_in(self.keep(Pane(), lambda a: None), [(K.NOT_ASKED.encode(), b"\r")])
        self.assertEqual((got, "CLOSED" in out), (1, False), out)

    def refuse(self, why=K.FAILED, **how):
        def moved(_agent):
            raise K.Cannot(why, **how)
        return moved

    def test_carry_on_gives_the_agent_a_terminal_as_it_was(self):
        """Raw mode and a hidden cursor are this overlay's. After exec nobody else would put them back."""
        def work():
            return self.keep(Pane(busy=""), self.refuse(carry=True), agent=agent("stty", "-a"))()
        out, got = self.run_in(work, [(b"Carry on here", b"\r")])
        self.assertEqual(got, 0, out)
        flags = out[out.index("speed"):].split()
        self.assertTrue({"icanon", "echo", "isig", "opost"} <= set(flags), flags)

    def test_words_that_another_shell_would_read_its_own_way_go_as_a_list(self):
        odd = "a'b $(touch no) \\' ; *"
        who = agent(sys.executable, "-c", "import sys; print('GOT', sys.argv[1:])", odd, cwd=self.dir)
        out, got = self.run_in(self.keep(Pane(busy=""), self.refuse(carry=True), agent=who), [(b"Carry on here", b"\r")])
        self.assertEqual(got, 0, out)
        self.assertIn(f"GOT {[odd]!r}", out)

    def test_opened_elsewhere_while_the_offer_stood_there(self):
        out, got = self.run_in(self.keep(Pane(busy=""), self.refuse(carry=True), copies=((7, "1"),)), [(b"Carry on here", b"\r"), (K.TWICE.encode(), b"\r")])
        self.assertEqual(got, 1, out)
        self.assertNotIn("GOT", out)

    def lost(self, session="s"):
        return self.keep(Pane(busy=""), self.refuse(K.LOST, title=K.MAYBE, sent=session))

    def test_rex_may_have_it_offers_its_list_and_the_command_and_nothing_else(self):
        words = b"Esc  Leave it"
        for session in ("s", ""):
            with self.subTest(session=session):
                out, got = self.run_in(self.lost(session), [(words, b"\r")])
                self.assertEqual((got, "Carry on here" in out, "again" in out.replace(K.LOST, ""), "CLOSED" in out), (1, False, False, False), out)
                for said in (K.MAYBE, "claude --resume conv", "Open Rex's list", f"LIST {session!r}"):
                    self.assertIn(said, out)
        out, got = self.run_in(self.lost(), [(words, b"\x1b")])
        self.assertEqual((got, "LIST" in out), (1, False))

    def test_the_command_can_be_copied(self):
        out, got = self.run_in(self.lost(), [(b"Copy the command", b"c"), (b"Copied", b"\x1b")])
        self.assertEqual(got, 1, out)
        self.assertIn("]52;c;" + base64.b64encode(b"claude --resume conv").decode(), out)

    def test_a_long_command_is_never_cut(self):
        words = ["claude", "--name", "a" * 70, "--resume", "b" * 36]
        out, _ = self.run_in(self.keep(Pane(busy=""), self.refuse(K.LOST, title=K.MAYBE, sent="s"), agent=agent(*words)), [(b"Esc  Leave it", b"\x1b")])
        for word in words:
            self.assertIn(word, out)

    def test_one_that_cannot_be_moved_offers_nothing(self):
        out, got = self.run_in(self.keep(Pane(busy=""), self.refuse(K.UNMOVED)), [(b"Enter  Close", b"\r")])
        self.assertEqual((got, "Carry on" in out, "Copy" in out, "LIST" in out), (1, False, False, False), out)

    def test_a_folder_that_is_gone_is_said(self):
        out, got = self.run_in(self.keep(Pane(busy=""), self.refuse(carry=True), agent=agent("true", cwd=self.dir + "/none")),
                               [(b"Carry on here", b"\r"), (b"No such file", b"\r")])
        self.assertEqual(got, 1, out)


class Kitty(unittest.TestCase):
    def test_what_kitty_says_about_the_pane(self):
        pane = types.SimpleNamespace(id=5, at_prompt=True, child=types.SimpleNamespace(pid=1))
        boss = types.SimpleNamespace(window_id_map={5: pane})
        with patch.object(K, "busy", return_value="Claude Code is working."), patch.object(K, "_children", return_value=[]):
            self.assertEqual(json.loads(K.now(boss, 5)), {"busy": "Claude Code is working.", "prompt": True})
        with patch.object(K, "busy", return_value=""), patch.object(K, "_children", return_value=[7]):       # a job in the background
            self.assertEqual(json.loads(K.now(boss, 5)), {"busy": "", "prompt": False})
        self.assertEqual(K.now(boss, 6), "{}")

    def test_the_old_pane_closes_only_at_its_prompt(self):
        pane, did = keep.Pane("unix:/nowhere", 5, "9"), []
        with patch.object(keep.Pane, "_kitty", lambda _, *cmd: did.append(cmd)):
            with patch.object(keep.Pane, "now", lambda _: {"prompt": True}):
                pane.close()
            with patch.object(keep.Pane, "now", lambda _: {"prompt": False}), patch.object(K.time, "monotonic", side_effect=[0, 1, 3]), patch.object(K.time, "sleep"):
                pane.close()
        self.assertEqual(did, [("close-window", "--match", "id:5")])


if __name__ == "__main__":
    unittest.main()
