"""Exercise both actual CLI processes, with the same protocol and PTY assertions."""
import base64
import contextlib
import json
import os
import select
import signal
import struct
import subprocess
import termios
import threading
import time
import unittest

from bench_rexattach import CREATOR, Pane, START, WELCOME, event, frame, message

PORTS = b"\x1b]1337;SetUserVar=kittymux_rex_ports="


def marker(value):
    return PORTS + base64.b64encode(value) + b"\x07"


WRITE = CREATOR + ".write"
END = b"\x1b[?1049l\x1b[!p\x1b[?1000;1002;1003;1004;1006;2004l\x1b[=0u\x1b[0m\x1b[?25h"


class Attach(unittest.TestCase):
    def pane(self, tcp=False):
        p = self.enterContext(Pane(tcp))
        p.open()
        return p

    def finish(self, p, code=0):
        self.assertEqual(p.child.wait(5), code)
        self.assertIn(END, p.until(END))
        self.assertEqual(termios.tcgetattr(p.slave), p.attrs)

    def test_replay(self):
        # Replay the same synthetic recording with every possible data-message cut.
        output = b"ok\xc3\xa9\x1b_Gi=7;abc\x1b\\"
        noise = b'\x1b_rex1;9;{"type":"child_exited"}\x1b\\\x1b_rex1;27;bad\x1b\\'
        tape = START + output + noise + b"!"
        for cut in range(len(tape) + 1):
            with self.subTest(cut=cut), Pane() as p:
                p.launch("attach", "lab")
                p.control()
                first = p.fresh(tape[:cut])
                p.data.sendall(frame(tape[cut:]) + frame(b"END"))
                self.assertEqual(first + p.until(b"END"), output + b"!END")

    def test_fragment_and_ping(self):
        p = self.pane()
        p.data.sendall(b"\x02\x01a" + frame(b"ping", 9) + frame(b"b", 0))
        self.assertEqual(message(p.data), b"ping")
        self.assertEqual(p.until(b"ab"), b"ab")

    def test_bad_frames(self):
        for bad in (b"\xc2\0", b"\x82\x80", b"\x80\0", b"\x89\x7e", b"\x82\x7e\0\1x",
                    b"\x82\x7f" + struct.pack(">Q", 1048577), frame(b"text", 1)):
            with self.subTest(bad=bad), Pane() as p:
                p.open()
                p.data.sendall(bad)
                self.finish(p, 1)

    def test_resume(self):
        p = self.pane()
        p.data.sendall(frame(b"abc\x1b_rex"))
        p.until(b"abc")
        p.data.close()
        sock = p.accept("data", "rex.data.terminal.v1")
        self.assertEqual(message(sock), b"\2" + bytes(16) + struct.pack("<Q", len(START) + 8))
        sock.sendall(frame(WELCOME) + frame(b'1;27;{"type":"resize"}\x1b\\live'))
        p.reply(CREATOR + ".ports", {"ports": [{"port": 80}]})
        restored = p.until(b"live")
        self.assertIn(marker(b"-"), restored)
        self.assertIn(marker(b"80"), restored)
        self.assertTrue(restored.endswith(b"live"))
        sock.close()
        retry = p.accept("data", "rex.data.terminal.v1")
        self.assertEqual(message(retry)[0], 2)
        retry.sendall(frame(b"\x82\x01"))
        p.reply(CREATOR + ".ports")
        p.fresh()

    def test_lost_control_no_write_replay(self):
        p = self.pane()
        os.write(p.fd, b"x")
        self.assertEqual(message(p.ctrl)["payload"]["args"]["data"], "x")
        start = time.monotonic()
        p.ctrl.close()
        p.control(reconnect=True)                       # the line is on the screen at once, so a new picture follows, after it was read
        p.fresh()
        self.assertGreater(time.monotonic() - start, 1.5)
        self.assertIn(b"Your last keys may not have arrived.", p.before_paint)
        os.write(p.fd, b"z")
        self.assertEqual(p.reply(WRITE)["args"]["data"], "z")

    def test_output_is_drawn_while_a_key_waits(self):
        p = self.pane()
        os.write(p.fd, b"x")
        first = message(p.ctrl)
        p.data.sendall(frame(b"echo"))
        p.until(b"echo")                                # Rex has not answered yet
        os.write(p.fd, b"y")
        os.write(p.fd, b"z")
        p.ctrl.settimeout(.3)
        with self.assertRaises(TimeoutError):           # and the next keys wait for that answer, so they cannot overtake it
            message(p.ctrl)
        p.ctrl.settimeout(5)
        p.ctrl.sendall(frame(json.dumps({"type": "response", "id": first["id"], "payload": {}}).encode(), 1))
        self.assertEqual(p.reply(WRITE)["args"]["data"], "yz")

    def test_output_does_not_outrun_the_wait_for_a_key(self):
        """A program that prints without a pause must not keep a key, and the detach chord behind it, waiting for an answer that never comes."""
        p = self.pane()
        os.write(p.fd, b"x")
        message(p.ctrl)
        start, flood = time.monotonic(), frame(b"y" * 60000)

        def pour():
            with contextlib.suppress(OSError):
                while True:
                    p.data.sendall(flood)
        threading.Thread(target=pour, daemon=True).start()
        while not select.select([p.listener], [], [], 0)[0]:
            self.assertLess(time.monotonic() - start, 9, "still waiting for the answer")
            if select.select([p.fd], [], [], .05)[0]:
                os.read(p.fd, 1 << 20)
        self.assertGreater(time.monotonic() - start, 4)

    def test_the_end_comes_while_a_key_waits(self):
        for end, says in ((frame(b'\x1b_rex1;27;{"type":"child_exited","exit_code":3}\x1b\\'), b"Rex terminal exited (exit 3)."),
                          (frame(struct.pack(">H", 4000), 8), b"Rex terminal block closed.")):
            for answered in (True, False):
                with self.subTest(says=says, answered=answered), Pane() as p:
                    p.open()
                    os.write(p.fd, b"x")
                    first = message(p.ctrl)
                    p.data.sendall(end)
                    time.sleep(.1)
                    if answered:
                        p.ctrl.sendall(frame(json.dumps({"type": "response", "id": first["id"], "payload": {}}).encode(), 1))
                    elif b"exited" in says:
                        p.ctrl.close()
                    else:                               # no answer at all: it asks a new line, and hears that the block is gone
                        p.listener.settimeout(8)
                        p.gone()
                        says = b"This session has ended."
                    p.until(says + b" Press Enter to close.")
                    os.write(p.fd, b" ")
                    self.finish(p)

    def test_take_failure_keeps_unsent_key(self):
        with Pane() as p:
            p.open(owner="phone")
            os.write(p.fd, b"z")
            req = message(p.ctrl)
            self.assertEqual((req["method"], req["payload"]["mode"]), ("session.own_block", "take"))
            p.ctrl.close()
            sock = p.accept("data", "rex.data.terminal.v1")
            self.assertEqual(message(sock)[0], 2)
            sock.sendall(frame(WELCOME))
            p.control(reconnect=True, owner="phone")
            self.assertEqual(p.reply(WRITE)["args"]["data"], "z")

    def test_close_and_signal(self):
        p = self.pane()
        p.data.sendall(frame(struct.pack(">H", 4000), 8))
        p.until(b"Rex terminal block closed. Press Enter to close.")
        os.write(p.fd, b"\x1b")                         # may be the start of a paste, so it alone closes nothing
        time.sleep(.2)
        self.assertIsNone(p.child.poll())
        os.write(p.fd, b"\r")
        self.finish(p)
        p = self.pane()
        p.child.terminate()
        self.finish(p)

    def test_blob_offsets_and_utf8(self):
        with Pane() as p:
            p.launch("-S", p.server, "attach", "lab")
            p.control()
            p.reply("data.connect", {"ticket": base64.urlsafe_b64encode(bytes(16)).decode().rstrip("=")})
            p.reply(CREATOR + ".process")
            p.reply(CREATOR + ".format", {"content": "é", "id": "part", "eof": False})
            p.data = p.accept("data", "rex.data.terminal.v1")
            self.assertEqual(message(p.data), b"\1" + bytes(16))
            p.data.sendall(frame(WELCOME) + frame(START))
            req = p.reply(CREATOR + ".blob_read", {"data": "ok", "eof": True})
            self.assertEqual(req["args"]["offset"], 2)
            p.until("éok".encode())
            os.write(p.fd, b"\xc3")
            time.sleep(.01)
            os.write(p.fd, b"\xa9")
            self.assertEqual(p.reply(WRITE)["args"]["data"], "é")

    def test_ownership(self):
        a, b = self.pane(), self.pane()
        for owner, other in ((a, b), (b, a)):
            other.ctrl.sendall(event("block_owner_changed", {"block_id": "block:term", "owner": "phone"}))
            time.sleep(.06)
            os.write(other.fd, b"\x1b[I\x1b[12;")
            time.sleep(.01)
            os.write(other.fd, b"40R")
            answer = ""
            while not answer.endswith("R"):
                answer += other.reply(WRITE)["args"]["data"]
            self.assertEqual(answer, "\x1b[I\x1b[12;40R")
            os.write(owner.fd, b"o")
            self.assertEqual(owner.reply(WRITE)["args"]["data"], "o")
            os.write(other.fd, b"n")
            other.own("take")
            self.assertEqual(other.reply(WRITE)["args"]["data"], "n")

    def test_tcp_winch_and_keys(self):
        p = self.pane(tcp=True)
        termios.tcsetwinsize(p.fd, (35, 100))
        p.child.send_signal(signal.SIGWINCH)
        self.assertEqual(p.reply(CREATOR + ".resize")["args"], {"columns": 100, "rows": 35})
        paste = b"\x1b[200~\x1c\x1c\x1b[201~"
        os.write(p.fd, paste)
        self.assertEqual(p.reply(WRITE)["args"]["data"].encode(), paste)
        os.write(p.fd, b"\x1c")
        self.assertEqual(p.reply(WRITE)["args"]["data"], "\x1c")
        for part in (b"\x1b[9", b"2;5u", b"\x1b[92;5:", b"1u"):
            os.write(p.fd, part)
            time.sleep(.01)
        self.finish(p)

    def test_status_boundary_and_exit(self):
        p = self.pane()
        p.data.sendall(frame(b"abc\x1b]0;"))
        p.until(b"abc\x1b]0;")
        block = {"creator_name": CREATOR, "block_id": "block:term", "name": "program_status_changed",
                 "payload": {"record": {"state": "working", "msg": "bad\n", "app": "codex"}}}
        p.ctrl.sendall(event("block_event", block) + frame(b"sync", 9))
        self.assertEqual(message(p.ctrl), b"sync")
        p.data.sendall(frame(b"xyz\x07"))
        buf = p.until(b"kittymux_psp=")
        if not buf.endswith(b"\x07"):
            buf += p.until(b"\x07")
        self.assertTrue(buf.startswith(b"xyz\x07\x1b]1337;"))
        rec = json.loads(base64.b64decode(buf.split(b"=", 2)[2]))
        self.assertEqual(rec["app"], "codex")
        self.assertNotIn("msg", rec)
        p.data.sendall(frame(b'\x1b_rex1;27;{"type":"child_exited","exit_code":7}\x1b\\'))
        p.until(b"Rex terminal exited (exit 7). Press Enter to close.")
        os.write(p.fd, b" ")
        self.finish(p)

    def test_ports(self):
        with Pane() as p:
            p.open(ports=[{"port": n} for n in (5173, 80, 0, True, 65536, 80)] + [{"port": 53, "protocol": "udp"}])
            self.assertIn(marker(b"80,5173"), p.before_paint)
            block = dict(creator_name=CREATOR, block_id="block:term", name="ports_changed",
                         payload={"ports": [{"port": 8080, "protocol": "tcp"}]})
            p.data.sendall(frame(b"ok\x1b]0;"))
            p.until(b"ok\x1b]0;")
            p.ctrl.sendall(event("block_event", dict(block, block_id="other")) +
                           event("block_event", block) + frame(b"sync", 9))
            self.assertEqual(message(p.ctrl), b"sync")
            p.data.sendall(frame(b"title\x07"))
            output = p.until(marker(b"8080"))
            self.assertTrue(output.startswith(b"title\x07"))
            self.assertEqual(output.count(PORTS), 1)
            p.ctrl.sendall(event("block_event", dict(block, name="program_status_removed", payload={"ids": []})) +
                           event("block_event", dict(block, payload={"ports": []})))
            self.assertEqual(p.until(marker(b"")).count(PORTS), 1)
            os.write(p.fd, b"\x1c\x1c")
            self.assertIn(marker(b"-"), p.until(END))
            self.assertEqual(p.child.wait(5), 0)

    def test_ports_declined_and_reconnect(self):
        with Pane() as p:
            p.open(ports=None)
            self.assertIn(marker(b""), p.before_paint)
            p.ctrl.close()
            sock = p.accept("data", "rex.data.terminal.v1")
            self.assertEqual(message(sock)[0], 2)
            self.assertIn(marker(b"-"), p.until(marker(b"-")))
            sock.sendall(frame(WELCOME))
            p.control(reconnect=True, ports=[{"port": 5173}])
            p.until(marker(b"5173"))
            sock.sendall(frame(struct.pack(">H", 4000), 8))
            self.assertIn(marker(b"-"), p.until(b"Press Enter to close."))
            os.write(p.fd, b" ")
            self.finish(p)

    def test_every_revision_we_speak(self):
        for revision in (20, 30, 33, 76):
            with self.subTest(revision=revision), Pane() as p:
                p.launch()
                p.control(revision=revision)
                p.fresh()
                os.write(p.fd, b"z")
                self.assertEqual(p.reply(WRITE)["args"]["data"], "z")

    def test_a_revision_we_do_not_speak(self):
        # The sentence is the one Rex 1.1.0 closes with, with other numbers.
        said = "no common API revision: server speaks {} to {}, client needs 20 to 76; update the {}".format
        for revision, advice in ((said(77, 200, "client").encode(), b"newer than this kirX understands. Update kirX."),
                                 (said(0, 19, "server").encode(), b"too old for this kirX. Update Rex there."),
                                 (b"", b"no common revision. Update both."), (77, b"Update kirX."), (None, b"Update both."),
                                 (19, b"Update Rex there.")):
            with self.subTest(revision=revision), Pane() as p:
                p.launch(stderr=subprocess.PIPE)
                p.refuse(revision)
                self.assertIn(advice, p.child.communicate(timeout=5)[1])
                self.assertEqual(p.child.returncode, 1)

    def test_slow_terminal(self):
        self.pane().transfer(stall=True)


if __name__ == "__main__":
    unittest.main()
