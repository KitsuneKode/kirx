"""Keys that do not wait for each other, in both actual CLI processes: their order, their limit, and what a lost line or a no does to them."""
import base64
import os
import select
import signal
import subprocess
import termios
import time
import unittest

from bench_rexattach import CREATOR, Pane, WELCOME, event, frame, message
from conformance_rexattach import END, WRITE
from conformance_rexhold import plain

OPEN, CLOSE = "\x1b[200~", "\x1b[201~"
RESIZE = CREATOR + ".resize"


class Typed(unittest.TestCase):
    def pane(self, in_line=True, tcp=False, **kwargs):
        p = self.enterContext(Pane(tcp))
        p.in_line = in_line
        p.open(**kwargs)
        return p

    def type(self, p, *keys):
        """Each in a write of its own, and the requests they became. Nobody answers."""
        got = []
        for key in keys:
            os.write(p.fd, key.encode())
            got.append(p.request())
            self.assertEqual((got[-1]["method"], got[-1]["payload"]["args"]["data"]), (WRITE, key))
        return got

    def quiet(self, p, seconds=.3):
        self.assertFalse(select.select([p.ctrl], [], [], seconds)[0], "something was sent")

    def size(self, p, rows, cols):
        termios.tcsetwinsize(p.fd, (rows, cols))
        p.child.send_signal(signal.SIGWINCH)

    def phone(self, p, owner="phone"):
        p.ctrl.sendall(event("block_owner_changed", {"block_id": "block:term", "owner": owner}) + frame(b"sync", 9))
        self.assertEqual(message(p.ctrl), b"sync")

    def test_keys_pastes_and_sizes_go_out_at_once_and_in_order(self):
        p = self.pane()
        sent = self.type(p, "l", "s", OPEN + "one")
        p.data.sendall(frame(b"echo"))
        p.until(b"echo")                                # drawn, though nothing is answered
        sent += self.type(p, "two" + CLOSE, "\r")
        self.size(p, 30, 90)
        sent.append(p.request())
        self.assertEqual((sent[-1]["method"], sent[-1]["payload"]["args"]), (RESIZE, {"columns": 90, "rows": 30}))
        sent += self.type(p, "x")
        self.assertTrue(all(r.get("action") for r in sent), "only client.action keeps the order")
        ids = [int(r["id"]) for r in sent]
        self.assertEqual(ids, sorted(set(ids)))
        for req in sent:
            p.answer(req)
        self.quiet(p)

    def test_a_server_without_the_line_gets_one_write_at_a_time(self):
        p = self.pane(in_line=False)
        first, = self.type(p, "x")
        self.assertNotIn("action", first["payload"])
        p.data.sendall(frame(b"echo"))
        p.until(b"echo")
        os.write(p.fd, b"y")
        os.write(p.fd, b"z")
        self.quiet(p)                                   # the next keys wait for that answer, so they cannot overtake it
        p.answer(first)
        self.assertEqual(p.reply(WRITE)["args"]["data"], "yz")

    def test_taking_the_terminal_comes_after_the_keys_before_and_ahead_of_its_own(self):
        p = self.pane()
        before = self.type(p, "a", "b")
        self.phone(p)
        os.write(p.fd, b"c")
        self.quiet(p)
        for req in before:
            p.answer(req)
        take = p.request()
        self.assertEqual((take["method"], take["payload"]["mode"]), ("session.own_block", "take"))
        self.quiet(p)                                   # the key needs that answer first
        p.answer(take, {"blocks": [{"block_id": "block:term", "owner": "me"}]})
        self.assertEqual(p.reply(WRITE)["args"]["data"], "c")
        self.type(p, "d", "e")

    def test_a_lost_line_is_told_once_and_nothing_is_sent_again(self):
        p = self.pane()
        first, *_ = self.type(p, "a", OPEN + "b", "c" + CLOSE, "d")
        p.answer(first)
        p.ctrl.close()
        p.control(reconnect=True)
        p.fresh()
        self.assertEqual(plain(p.before_paint).count("Your last keys may not have arrived."), 1)
        # The paste may have begun and not ended. An empty one does no harm where it did not.
        os.write(p.fd, b"z")
        self.assertEqual(p.reply(WRITE)["args"]["data"], OPEN + CLOSE + "z")
        self.type(p, "y")
        p.ctrl.close()
        p.control(reconnect=True)
        p.fresh()
        self.assertEqual(plain(p.before_paint).count("Your last keys may not have arrived."), 1)
        self.type(p, "x")

    def test_only_the_output_is_lost_so_the_answers_still_count(self):
        p = self.pane()
        sent = self.type(p, "a", "b")
        p.data.close()
        time.sleep(.1)
        for req in sent:
            p.answer(req)
        sock = p.accept("data", "rex.data.terminal.v1")
        self.assertEqual(message(sock)[0], 2)
        sock.sendall(frame(WELCOME))
        p.reply(CREATOR + ".ports", {"ports": [{"port": 5173}]})
        said = p.until(base64.b64encode(b"5173"))
        self.assertNotIn("may not have arrived", plain(said))
        self.type(p, "c", "d")

    def test_a_no_is_noticed_though_nobody_waited(self):
        for late in (False, True):
            with self.subTest(late=late), Pane() as p:
                p.launch(stderr=subprocess.PIPE)
                p.control()
                p.fresh()
                first, second, third = self.type(p, "a", "b", "c")
                if late:
                    p.answer(first)
                p.answer(second if late else first, error={"code": "conflict", "status": 409})
                for req in (second, third)[late:]:
                    p.answer(req)
                self.assertIn(b"Rex declined com.superlogical.terminal.write", p.child.communicate(timeout=8)[1])
                self.assertEqual(p.child.returncode, 1)

    def test_keys_behind_the_end_of_the_program_do_not_hide_how_it_ended(self):
        for end, says in ((frame(b'\x1b_rex1;27;{"type":"child_exited","exit_code":3}\x1b\\'), b"Rex terminal exited (exit 3)."),
                          (frame(b"\x0f\xa0", 8), b"Rex terminal block closed.")):
            with self.subTest(says=says), Pane() as p:
                p.open()
                first, *behind = self.type(p, "exit\r", "x", "y")
                p.answer(first)
                for req in behind:
                    p.answer(req, error={"code": "not_found", "status": 404})
                time.sleep(.3)                          # on a far machine the other connection may be later
                p.data.sendall(end)
                p.until(says + b" Press Enter to close.")
                os.write(p.fd, b" ")
                self.assertEqual(p.child.wait(8), 0)

    def huge_paste(self, tcp, chunk):
        p = self.pane(tcp=tcp)
        text = OPEN + "".join(f"{i:07d} " for i in range(100_000)) + CLOSE
        left = memoryview(text.encode())
        os.set_blocking(p.fd, False)

        def feed():
            nonlocal left
            try:
                left = left[os.write(p.fd, left[:chunk]):]
            except BlockingIOError:
                pass
        end = time.monotonic() + 1.5
        while time.monotonic() < end:                   # nobody reads or answers
            feed()
            time.sleep(.002)
        for i in range(20):
            p.data.sendall(frame(b"still here %d." % i))
            p.until(b"still here %d." % i)              # and the output goes on
        sent, got = [], ""
        while select.select([p.ctrl], [], [], .3)[0]:
            sent.append(p.request())
        size = sum(len(r["payload"]["args"]["data"]) for r in sent)
        self.assertTrue(len(sent) == 64 or size > 24 << 10, (len(sent), size))      # the limit, and not one at a time
        self.assertLessEqual(len(sent), 64)
        self.assertLess(size, 40 << 10)
        before, chunk = p.pss(), 65536
        while len(got) < len(text):
            feed()
            while sent and (len(sent) > 5 or not select.select([p.ctrl], [], [], 0)[0]):
                req = sent.pop(0)
                got += req["payload"]["args"]["data"]
                p.answer(req)
            if select.select([p.ctrl], [], [], .01)[0]:
                sent.append(p.request())
        self.assertEqual(got, text)
        self.assertLess(p.pss() - before, 3)
        os.set_blocking(p.fd, True)
        self.type(p, "z")

    def test_a_huge_paste_is_bounded_and_arrives_whole(self):
        self.huge_paste(False, 65536)

    def test_a_huge_paste_in_small_pieces(self):
        self.huge_paste(False, 700)

    def test_a_huge_paste_through_a_tunnel(self):
        self.huge_paste(True, 65536)

    def test_leaving_waits_for_the_last_keys(self):
        """Rex forgets what it has not done yet when the connection closes."""
        for how in ("detach", "signal", "pane"):
            with self.subTest(how=how), Pane() as p:
                p.open()
                sent = self.type(p, "r", "m")
                if how == "detach":
                    os.write(p.fd, b"\x1c\x1c")
                else:
                    p.child.send_signal(signal.SIGHUP if how == "pane" else signal.SIGTERM)
                time.sleep(.4)
                self.assertIsNone(p.child.poll(), "it left at once")
                self.quiet(p, 0)
                for req in sent:
                    p.answer(req)
                self.assertEqual(p.child.wait(3), 0)
                self.assertIn(END, p.until(END))

    def test_leaving_does_not_wait_for_ever(self):
        p = self.pane()
        self.type(p, "r")
        os.write(p.fd, b"\x1c\x1c")
        self.assertEqual(p.child.wait(7), 0)

    def test_the_deadline_is_for_the_next_answer(self):
        """A paste on a slow line takes longer than one answer may."""
        p = self.pane()
        sent = self.type(p, *"abc")
        for req in sent[:2]:
            time.sleep(3)
            p.answer(req)
        start = time.monotonic()
        p.listener.settimeout(8)
        p.control(reconnect=True)                       # the last one never comes
        self.assertTrue(4 < time.monotonic() - start < 7)
        p.fresh()
        self.assertIn("Your last keys may not have arrived.", plain(p.before_paint))

    def test_a_silent_tunnel_is_still_asked(self):
        p = self.pane(tcp=True)
        for req in self.type(p, "a", "b"):
            p.answer(req)
        start = time.monotonic()
        p.ctrl.settimeout(25)
        self.assertEqual(p.ctrl.recv(6)[:2], b"\x89\x80")                 # the question: a ping
        self.assertGreater(time.monotonic() - start, 18)
        p.ctrl.sendall(frame(b"", 10))
        self.type(p, "c")

    def test_an_open_answer_costs_nothing(self):
        p = self.pane()
        if p.env.get("KIRX_REX_ATTACH") != "native":
            self.skipTest("the Python client looks around every 50 ms, always")
        self.type(p, "a", "b")
        time.sleep(.1)
        before = p.switches()
        time.sleep(2)
        self.assertLessEqual(p.switches() - before, 1)


if __name__ == "__main__":
    unittest.main()
