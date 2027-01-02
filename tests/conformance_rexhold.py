"""A lost connection, in both actual CLI processes: what the pane says, and what reaches the program afterwards."""
import os
import select
import re
import signal
import socket
import struct
import subprocess
import sys
import termios
import time
import unittest

from bench_rexattach import CREATOR, Pane, ROOT, WELCOME, frame, message
from conformance_rexattach import END, WRITE

sys.path.insert(0, str(ROOT / "python"))
import kittymux_rexhold as rexhold  # noqa: E402

PUSH, POP = b"\x1b[>0u", b"\x1b[<u"
DIM = b"\x1b[2*x\x1b[1;1;24;80;2$r\x1b[*x"
LINE = b"Q\x1b[22m\r"                                # the last key on our line, long or short
DOWN = "The Rex server is not running."


def plain(data):
    return re.sub(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*\x07)", b"", data).decode("utf-8", "replace")


class Hold(unittest.TestCase):
    def pane(self, **kwargs):
        p = self.enterContext(Pane(**kwargs))
        p.open()
        return p

    def lose(self, p, end=b""):
        """The server goes away completely, and the pane says so."""
        p.listener.close()
        p.data.close()
        p.ctrl.close()
        return p.until(end or LINE)

    def back(self, p):
        p.listener = p.enter_context(socket.socket(socket.AF_UNIX))
        os.unlink(p.server)
        p.listener.bind(p.server)
        p.listener.listen()
        p.listener.settimeout(5)

    def rejoin(self, p):
        self.back(p)
        os.write(p.fd, b"\r")
        p.control(reconnect=True)
        p.fresh()
        return p.before_paint

    def first_write(self, p, key="z", sent=""):
        os.write(p.fd, key.encode())
        self.assertEqual(p.reply(WRITE)["args"]["data"], sent or key)

    def closed(self, p):
        self.assertEqual(p.child.wait(2), 0)
        self.assertIn(POP, p.until(END))
        self.assertEqual(termios.tcgetattr(p.slave), p.attrs)

    def test_the_pane_stays_and_nothing_typed_is_replayed(self):
        p = self.pane()
        start = time.monotonic()
        said = self.lose(p)
        self.assertGreater(time.monotonic() - start, .9)
        self.assertEqual(said.count(DIM), 1)
        self.assertEqual(said.count(PUSH), 1)
        self.assertIn(f" {DOWN} Trying again.", plain(said))
        os.write(p.fd, b"rm -rf build\r")
        self.assertIn(f" {DOWN} Not sent.", plain(p.until(b"Not sent.")))
        for paste in (b"\x1b[200~one\rtwo\x1b[201~", b"\x1b[200~one", b"\r", b"\x11", b"\x1b[201~"):
            os.write(p.fd, paste)
            time.sleep(.02)
        before = self.rejoin(p)
        self.assertEqual(before.count(POP), 1)
        self.assertNotIn(b"\x1b[3J", before)            # this pane may have a shell's history above the client
        self.first_write(p)
        p.data.sendall(frame(b"live"))
        self.assertEqual(p.until(b"live"), b"live")

    def test_a_short_gap_is_not_mentioned(self):
        p = self.pane()
        p.data.close()
        sock = p.accept("data", "rex.data.terminal.v1")
        self.assertEqual(message(sock)[0], 2)
        sock.sendall(frame(struct.pack("<B16s3xIQ", 129, bytes(16), 5000, 27)) + frame(b"live"))
        p.reply(CREATOR + ".ports")
        said = p.until(b"live")
        self.assertNotIn(PUSH, said)
        self.assertNotIn("lost", plain(said))

    def test_a_paste_whose_start_the_gap_cut_is_told_after_the_line_is_back(self):
        """Its first byte looked like the Escape key, and the rest comes when the program is on the screen again."""
        for rest in (b"[200~rm -rf build\r\x1b[201~", b"[200~rm -rf"):
            with self.subTest(rest=rest), Pane() as p:
                p.open()
                os.write(p.fd, b"\x1b")
                self.assertEqual(p.reply(WRITE)["args"]["data"], "\x1b")
                p.data.close()
                sock = p.accept("data", "rex.data.terminal.v1")
                message(sock)
                sock.sendall(frame(WELCOME) + frame(b"live"))
                p.reply(CREATOR + ".ports")
                self.assertNotIn(PUSH, p.until(b"live"))
                os.write(p.fd, rest)
                p.control(reconnect=True)
                p.fresh()
                self.assertIn("Paste cut.", plain(p.before_paint))
                if not rest.endswith(b"~"):
                    os.write(p.fd, b" build\r\x1b[201~")
                self.first_write(p)
                p.data.sendall(frame(b"more"))
                self.assertEqual(p.until(b"more"), b"more")      # said once

    def test_typing_during_resume_is_refused_until_a_new_picture(self):
        p = self.pane()
        p.data.close()
        sock = p.accept("data", "rex.data.terminal.v1")
        self.assertEqual(message(sock)[0], 2)
        os.write(p.fd, b"echo offline\r")
        self.assertTrue(select.select([p.fd], [], [], 1.5)[0], "no warning while waiting for welcome")
        self.assertIn("Not sent.", plain(p.until(LINE)))
        sock.sendall(frame(WELCOME))
        p.control(reconnect=True)
        p.fresh()
        self.first_write(p)

    def test_controls_during_handshakes(self):
        for stage, key in (("resume", b"\x10"), ("control", b"\x1c\x1c"), ("screen", b"\x11"),
                           ("welcome", b"\x11"), ("blob", b"\x11")):
            with self.subTest(stage=stage), Pane() as p:
                p.open()
                if stage == "resume":
                    p.data.close()
                    sock = p.accept("data", "rex.data.terminal.v1")
                    message(sock)
                else:
                    self.lose(p)
                    self.back(p)
                    os.write(p.fd, b"\r")
                    if stage == "control":
                        p.hello(reconnect=True)
                    else:
                        p.control(reconnect=True)
                        p.reply("data.connect", {"ticket": "A" * 22})
                        p.reply(CREATOR + ".process")
                        if stage == "screen":
                            self.assertEqual(message(p.ctrl)["method"], CREATOR + ".format")
                        else:
                            p.reply(CREATOR + ".format", {"content": "first", "id": "part", "eof": False})
                            sock = p.accept("data", "rex.data.terminal.v1")
                            message(sock)
                            if stage == "blob":
                                sock.sendall(frame(WELCOME))
                                self.assertEqual(message(p.ctrl)["method"], CREATOR + ".blob_read")
                os.write(p.fd, key)
                if stage == "resume":
                    self.assertIn("Not trying again.", plain(p.until(LINE)))
                    self.assertEqual(sock.recv(1), b"")
                    self.assertFalse(select.select([p.listener, p.ctrl], [], [], .2)[0])
                    os.write(p.fd, b"\x11")
                self.closed(p)

    def test_split_paste_end_outlives_the_escape_timeout(self):
        p = self.pane()
        text = rexhold.PASTE + b"x" * 4086
        os.write(p.fd, text + rexhold.PASTE_END[:4])
        time.sleep(.12)
        os.write(p.fd, rexhold.PASTE_END[4:])
        sent = b""
        while len(sent) < len(text) + len(rexhold.PASTE_END):
            sent += p.reply(WRITE)["args"]["data"].encode()
        self.assertEqual(sent, text + rexhold.PASTE_END)
        os.write(p.fd, b"\x1c\x1c")
        self.assertEqual(p.child.wait(2), 0)

    def test_narrow_warning_survives_without_actions(self):
        for cols in (40, 18):
            with self.subTest(cols=cols), Pane() as p:
                p.open()
                os.write(p.fd, b"x")
                message(p.ctrl)
                termios.tcsetwinsize(p.fd, (24, cols))
                said = plain(self.lose(p, b"\x1b[2K"))
                self.assertIn("Check keys", said)

    def test_a_paste_cut_in_two_is_closed_first(self):
        for answered in (True, False):
            with self.subTest(answered=answered), Pane() as p:
                p.open()
                os.write(p.fd, rexhold.PASTE + b"echo one\r")
                if answered:
                    self.assertEqual(p.reply(WRITE)["args"]["data"], "\x1b[200~echo one\r")
                else:
                    message(p.ctrl)
                self.lose(p)
                os.write(p.fd, b"echo two\r" + rexhold.PASTE_END)       # the rest of it, refused like everything else
                time.sleep(.05)
                self.rejoin(p)
                # Alone, an end is a "~" at a shell's prompt. Nobody knows whether the paste began: an empty one does no harm there.
                self.first_write(p, "ls\r", ("" if answered else "\x1b[200~") + "\x1b[201~ls\r")
                self.first_write(p)

    def test_cut_paste_outlives_repaint(self):
        p = self.pane()
        os.write(p.fd, rexhold.PASTE + b"first")
        p.reply(WRITE)
        said = self.lose(p)
        self.back(p)                                    # no key to retry, we are still inside the paste
        p.control(reconnect=True)
        p.fresh()
        time.sleep(1.1)
        self.first_write(p, "tail\r\x1b[201~z", "\x1b[201~z")
        self.assertIn("Paste cut.", plain(said))

    def test_split_paste_opener_protects_close_key(self):
        p = self.pane()
        self.lose(p)
        for part in (rexhold.PASTE[:3], rexhold.PASTE[3:], b"\x11"):
            os.write(p.fd, part)
            time.sleep(.12)
        self.assertIsNone(p.child.poll())
        os.write(p.fd, rexhold.PASTE_END)
        time.sleep(.05)
        self.rejoin(p)
        self.first_write(p)

    def test_program_exit_does_not_return_paste_tail_to_shell(self):
        p = self.pane()
        os.write(p.fd, rexhold.PASTE + b"first")
        p.reply(WRITE)
        p.data.sendall(frame(struct.pack(">H", 4000), 8))
        p.until(b"Press Enter to close.")
        os.write(p.fd, b"\x11tail\r" + rexhold.PASTE_END)
        with self.assertRaises(subprocess.TimeoutExpired):
            p.child.wait(.2)
        os.write(p.fd, b" ")
        self.assertEqual(p.child.wait(2), 0)

    def test_a_whole_paste_needs_no_end(self):
        p = self.pane()
        os.write(p.fd, rexhold.PASTE + b"one" + rexhold.PASTE_END)
        p.reply(WRITE)
        self.lose(p)
        self.rejoin(p)
        self.first_write(p)
        os.write(p.fd, rexhold.PASTE + b"two" + rexhold.PASTE_END)      # all of it in one write, which came or did not
        message(p.ctrl)
        self.lose(p)
        self.rejoin(p)
        self.first_write(p)

    def test_pause_means_pause(self):
        p = self.pane()
        self.lose(p)
        os.write(p.fd, b"\x10")
        self.assertNotIn("Pause", plain(p.until(LINE)).split("Not trying again.")[1])
        self.back(p)
        p.listener.settimeout(1.5)
        with self.assertRaises(TimeoutError):
            p.listener.accept()
        p.listener.settimeout(5)
        os.write(p.fd, b"\r")
        p.control(reconnect=True)
        p.fresh()
        self.first_write(p)

    def test_close(self):
        for keys in (b"\x11", b"\x1c\x1c"):
            with self.subTest(keys=keys), Pane() as p:
                p.open()
                self.lose(p)
                os.write(p.fd, keys)
                self.closed(p)

    def test_pointer(self):
        p = self.pane()
        said = plain(self.lose(p)).split("\r")[-2]
        col = said.index("Pause") + 1
        click = "\x1b[<0;{};{}M\x1b[<0;{};{}m".format
        os.write(p.fd, click(col, 23, col, 23).encode())            # the row above is the old screen: nothing to press
        raw = click(col, 24, col, 24).encode()
        os.write(p.fd, raw[:5])
        time.sleep(.02)
        os.write(p.fd, raw[5:])
        self.assertIn("Not trying again.", plain(p.until(LINE)))
        os.write(p.fd, click(79, 24, 79, 24).encode())  # the last letter of the line
        self.closed(p)

    def test_the_program_ended_meanwhile(self):
        p = self.pane()
        self.lose(p)
        self.back(p)
        os.write(p.fd, b"\r")
        p.gone()
        said = p.until(b"Press Enter to close.")
        self.assertIn("This session has ended. Press Enter to close.", plain(said))
        self.assertIn(POP, said)
        os.write(p.fd, b" ")
        self.assertEqual(p.child.wait(2), 0)

    def test_the_server_was_updated_past_us(self):
        p = self.pane()
        self.lose(p)
        self.back(p)
        os.write(p.fd, b"\r")
        self.assertIn("Trying now.", plain(p.until(LINE)))           # before the answer, or one read holds both lines
        p.refuse(b"no common API revision: server speaks 77 to 200, client needs 20 to 76; update the client")
        self.assertIn(" Rex there is newer. Update kirX. ", plain(p.until(LINE)))

    def test_half_a_sequence(self):
        for part, end in ((b"\x1b]0;half", b"\x1b\\"), (b"\x1b[3", b"\x18"), (b"\x1b(", b"B")):
            with self.subTest(part=part), Pane() as p:
                p.open()
                p.data.sendall(frame(b"ok" + part))
                p.until(b"ok" + part)
                self.assertTrue(self.lose(p).startswith(end + DIM))

    def test_every_width_says_the_same(self):
        p = self.pane()
        self.lose(p)
        os.write(p.fd, b"\x10")
        p.until(LINE)
        for cols in (79, 200, 90, 70, 52, 46, 38, 30, 20, 13, 12, 6):
            termios.tcsetwinsize(p.fd, (30, cols))
            p.child.send_signal(signal.SIGWINCH)
            line = rexhold.notice(DOWN, "Not trying again.", False, True, cols)[0].encode()
            want = b"\r\x1b[J\x1b[30;1H\x1b[0m\r\x1b[2K" + line + b"\r"
            self.assertIn(want, p.until(want))
            self.assertLess(len(plain(line)), max(cols, 1))

    def test_a_line_that_does_not_fit_has_nothing_to_click(self):
        p = self.pane()
        self.lose(p)
        termios.tcsetwinsize(p.fd, (24, 16))
        p.child.send_signal(signal.SIGWINCH)
        p.until(b"\x1b[2K\r")
        for x in range(1, 17):
            os.write(p.fd, b"\x1b[<0;%d;24M" % x)
        with self.assertRaises(subprocess.TimeoutExpired):
            p.child.wait(.5)
        os.write(p.fd, b"\x11")
        self.closed(p)

    def test_lost_keys_are_said_at_every_width(self):
        p = self.pane()
        os.write(p.fd, b"x")
        message(p.ctrl)
        said = plain(self.lose(p))
        self.assertIn(" Your last keys may not have arrived.  ", said)
        os.write(p.fd, b"\x10")
        p.until(LINE)
        for cols in (200, 120, 79, 70, 56, 52, 46, 30, 13, 6):
            termios.tcsetwinsize(p.fd, (30, cols))
            p.child.send_signal(signal.SIGWINCH)
            line = rexhold.notice(DOWN, "Not trying again.", False, True, cols, doubt=True)[0].encode()
            want = b"\x1b[2K" + line + b"\r"
            self.assertIn(want, p.until(want))
            self.assertLess(len(plain(line)), max(cols, 1))

    def test_a_silent_network_leaves_the_keys_alone(self):
        p = self.pane(tcp=True)
        p.data.close()
        p.ctrl.close()
        said = p.until(LINE)                       # the peer listens and never answers
        self.assertIn("Connection lost. Trying again.", plain(said))
        start = time.monotonic()
        os.write(p.fd, b"\x11")
        self.closed(p)
        self.assertLess(time.monotonic() - start, 1)

    def test_waiting_costs_nothing(self):
        p = self.pane()
        self.lose(p)
        os.write(p.fd, b"\x10")
        p.until(LINE)
        time.sleep(.1)
        before = p.switches()
        time.sleep(2)
        self.assertLessEqual(p.switches() - before, 2)


if __name__ == "__main__":
    unittest.main()
