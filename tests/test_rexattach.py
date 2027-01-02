"""Wire-level checks using synthetic Rex streams."""
import base64
import hashlib
import json
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_rexattach as rex  # noqa: E402
import kittymux_rextyped as rextyped  # noqa: E402


def frame(opcode, payload=b"", *, fin=True):
    size = len(payload)
    length = bytes([size]) if size < 126 else b"\x7e" + struct.pack(">H", size)
    return bytes([opcode | (0x80 if fin else 0)]) + length + payload


def apc(nonce, kind):
    return b"\x1b_rex1;" + str(nonce).encode() + b";" + json.dumps({"type": kind}).encode() + b"\x1b\\"


def welcome(nonce=27):
    return struct.pack("<B16s3xIQ", 0x81, b"x" * 16, 60000, nonce)


class WebSocketTests(unittest.TestCase):
    def test_plain_tcp_is_local_only(self):
        for addr in ("localhost:42", "tcp://127.1.2.3:42/", "http://127.0.0.1:42", "ws://[::1]:42", "/run/lab", "unix:///run/lab"):
            rex.Endpoint.parse(addr)
        for addr in ("lab:42", "tcp://192.0.2.1:42", "http://0.0.0.0:42", "ws://[2001:db8::1]:42",
                     "[::ffff:192.0.2.1]:42", "localhost.example:42", "127.0.0.1.example:42"):
            with self.subTest(addr=addr), self.assertRaisesRegex(ValueError, "SSH"):
                rex.Endpoint.parse(addr)

    def test_upgrade_requires_accept_and_subprotocol(self):
        key = base64.b64encode(bytes(16)).decode()
        accept = base64.b64encode(hashlib.sha1(
            (key + rex.WS_GUID).encode(), usedforsecurity=False
        ).digest()).decode()
        head = (f"HTTP/1.1 101 Switching Protocols\r\n"
                f"upgrade: WebSocket\r\nConnection: keep-alive, Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\nSec-WebSocket-Protocol: rex.control.v1")
        rex.validate_upgrade(head.encode(), key, rex.CONTROL)
        for broken in (head.replace(accept, "other"), head.replace("rex.control.v1", "other"),
                       head.replace("101", "200"), head.replace("keep-alive, Upgrade", "keep-alive")):
            with self.subTest(head=broken), self.assertRaises(rex.ProtocolError):
                rex.validate_upgrade(broken.encode(), key, rex.CONTROL)

    def test_client_masks_and_uses_all_three_length_encodings(self):
        for size, marker, mask_at in ((5, 5, 2), (126, 126, 4), (65536, 127, 10)):
            with self.subTest(size=size):
                payload = b"a" * size
                wire = rex.client_frame(2, payload)
                self.assertEqual(wire[:2], bytes([0x82, 0x80 | marker]))
                mask = wire[mask_at:mask_at + 4]
                self.assertEqual(bytes(b ^ mask[i % 4] for i, b in enumerate(wire[mask_at + 4:])), payload)

    def test_fragmentation_ping_and_read_ahead(self):
        client = Mock()
        first = frame(2, b"first", fin=False)
        client.recv.side_effect = [
            first[:4], first[4:] + frame(9, b"ping") + frame(0, b"last") + frame(1, b"next"),
        ]
        ws = rex.WebSocket(client)
        ws.read()
        self.assertIsNone(ws.message())
        ws.read()
        self.assertEqual(ws.message(), (2, b"firstlast"))
        self.assertEqual(ws.message(), (1, b"next"))
        (pong,), _ = client.sendall.call_args
        self.assertEqual(pong[:2], b"\x8a\x84")
        self.assertEqual(bytes(a ^ b for a, b in zip(pong[2:6], pong[6:])), b"ping")


class TerminalTests(unittest.TestCase):
    def test_data_welcome_and_reject(self):
        data = rex.parse_welcome(welcome())
        self.assertEqual((data.token, data.keep_ms, data.nonce), (b"x" * 16, 60000, 27))
        for bad in (welcome()[:-1], welcome(0), b"\x81", b"\x82\x01\0"):
            with self.subTest(data=bad), self.assertRaises(rex.ProtocolError):
                rex.parse_welcome(bad)
        with self.assertRaises(rex.ResumeRejected):
            rex.parse_welcome(b"\x82\x01")

    def test_split_snapshot_boundary_and_filter_apcs(self):
        snapshot = b"GHOSTSNP\x00\xff" + apc(42, "resize") + b"garbage" + apc(27, "theme")
        live = b"hello\x1b[31m" + apc(42, "child_exited") + b"\x1b_Gi=7;abc\x1b\\" + apc(27, "child_exited")
        wire = snapshot + apc(27, "resize") + live
        for size in (1, 2, 13, len(wire)):
            with self.subTest(chunk_size=size):
                stream = rex.TerminalStream(27)
                output, events = bytearray(), []
                for i in range(0, len(wire), size):
                    vt, messages = stream.feed(wire[i:i + size])
                    output.extend(vt)
                    events.extend(m["type"] for m in messages)
                self.assertEqual(output, b"hello\x1b[31m\x1b_Gi=7;abc\x1b\\")
                self.assertEqual(events, ["resize", "child_exited"])

    def test_resume_counts_discarded_and_buffered_stream_bytes(self):
        stream = rex.TerminalStream(27)
        data = rex.parse_welcome(welcome())
        first = b"GHOSTSNP\x00" + apc(27, "resize")[:8]
        self.assertEqual(stream.feed(first), (b"", []))
        self.assertEqual(stream.resume(data), b"\x02" + data.token + struct.pack("<Q", len(first)))
        rest = apc(27, "resize")[8:] + b"text\x1b"
        self.assertEqual(stream.feed(rest)[0], b"text")
        self.assertEqual(stream.resume(data)[-8:], struct.pack("<Q", len(first) + len(rest)))

    def test_paste_preserves_utf8_and_detach_bytes_between_split_markers(self):
        keys = rex.TerminalInput()
        self.assertEqual(keys.feed(b"\x1b[20", 0), ("", False))
        self.assertEqual(keys.feed(b"0~\xc3", 0), ("\x1b[200~", False))
        self.assertEqual(keys.feed(b"\xa9\x1c\x1c\x1b[201~", 0), ("é\x1c\x1c\x1b[201~", False))
        self.assertEqual(keys.feed(b"\x1c", 1), ("", False))
        self.assertEqual(keys.feed(b"\x1c", 1.2), ("", True))

    def test_paste_at_every_split(self):
        start, end = b"\x1b[200~", b"\x1b[201~"
        paste = start + b"x" * 4096 + b"\x11\x1c\x1ctail\r" + end
        for row in Path(__file__).with_name("rex_paste_cases.txt").read_text().splitlines():
            if row.startswith("#"):
                continue
            left, change, right, expect = row.split()
            for i in range(len(paste) + 1):
                keys = rex.TerminalInput()
                a, detached = keys.feed(paste[:i], 0, offline=left == "down")
                self.assertFalse(detached, (row, i))
                if change == "timer":
                    tick, detached = keys.feed(b"", 1)
                    self.assertFalse(detached)
                    a += tick
                if change in ("gap", "drop"):
                    keys.interrupt()
                b, detached = keys.feed(paste[i:], 10, offline=right == "down")
                self.assertFalse(detached, (row, i))
                if i in (0, len(paste)):
                    want = paste if (left if i else right) == "live" else b""
                elif expect == "prefix" and i >= len(start):
                    want = paste[:min(i, len(paste) - len(end))]
                else:
                    want = paste if expect == "whole" else b""
                self.assertEqual((a + b).encode(), want, (row, i))
                self.assertEqual(keys.feed(b"z", 20), ("z", False), (row, i))

    def test_escape_before_a_drop_is_no_cut_paste(self):
        for offline in (False, True):
            keys = rex.TerminalInput()
            keys.feed(b"\x1b", 0, offline=offline)
            keys.interrupt()
            self.assertFalse(keys.cut)
            keys.feed(b"[200~rm", 1)                       # it was the start of a paste after all
            self.assertTrue(keys.cut)

    def test_lone_detach_key_is_forwarded(self):
        keys = rex.TerminalInput()
        self.assertEqual(keys.feed(b"\x1c", 0), ("", False))
        self.assertEqual(keys.feed(b"", 2), ("\x1c", False))


class OwnerTests(unittest.TestCase):
    """A phone that opens the same terminal takes its size. Typing here gets it back; kitty's own answers do not."""

    def attachment(self, owner):
        a = rex.Attachment(None, 0, 1)
        a.target = {"session_id": "s", "block_id": "b"}
        a.control = Mock(client_id="me", request_id=0, typed=rex.Typed())
        a.control.typed.ordered = True
        a.control.call.side_effect = lambda method, payload: {"blocks": [{"block_id": "b", "owner": "me"}]}

        def request(method, payload):                   # the server answers at once
            a.control.request_id += 1
            self.asked.append((method, payload))
            a.answered({"id": str(a.control.request_id), "payload": {"result": {}}})
        self.asked = []
        a.control.request.side_effect = request
        call = a.control.call.side_effect
        a.control.call.side_effect = lambda method, payload: self.asked.append((method, payload)) or call(method, payload)
        a.status_event({"type": "event", "payload": {"type": "session_event", "payload": {"session_id": "s", "event": {
            "type": "block_owner_changed", "payload": {"block_id": "b", "owner": owner}}}}})
        return a

    def methods(self, a):
        return [(payload.get("action", method), payload.get("mode")) for method, payload in self.asked]

    def test_typing_takes_the_terminal_back_once_and_before_the_key(self):
        a = self.attachment("phone")
        a.write_input(b"l")
        a.write_input(b"s")
        write = ("com.superlogical.terminal.write", None)
        self.assertEqual(self.methods(a), [("session.own_block", "take"), write, write])

    def test_nothing_is_taken_while_we_own_it_or_nobody_does(self):
        for owner in ("me", None):
            a = self.attachment(owner)
            a.write_input(b"l")
            self.assertEqual(self.methods(a), [("com.superlogical.terminal.write", None)])

    def test_a_terminals_own_answers_are_not_typing(self):
        for answer in ("\x1b[I", "\x1b[O", "\x1b[12;40R", "\x1b[?62;c", "\x1b[>1;4000;50c", "\x1b[?2026;2$y", "\x1b[0n",
                       "\x1b[?1u", "\x1b]11;rgb:0d0d/1111/1717\x1b\\", "\x1bP1+r544e=78\x1b\\", "\x1b[8;40;160t"):
            with self.subTest(answer=answer):
                self.assertFalse(rex.from_a_person(answer))
                self.assertTrue(rex.from_a_person(answer + "x"))
        for key in ("a", "\r", "\x1b", "\x1b[A", "\x1b[97;5u", "\x1b[<0;10;10M", "\x1b[200~hi\x1b[201~", "\x1b[1;5C", "\x1b[15~"):
            with self.subTest(key=key):
                self.assertTrue(rex.from_a_person(key))

    def written(self, a):
        return "".join(payload["args"]["data"] for method, payload in self.asked if method == "client.action")

    def test_an_answer_that_arrives_in_pieces_is_not_typing(self):
        for answer in (b"\x1b[12;40R", b"\x1b[?2026;2$y", b"\x1b]11;rgb:0d0d/1111/1717\x1b\\", b"\x1bP1+r544e=78\x1b\\", b"\x1b[I\x1b[?62;c"):
            for cut in range(1, len(answer)):
                with self.subTest(answer=answer, cut=cut):
                    a = self.attachment("phone")
                    a.write_input(answer[:cut])
                    a.write_input(answer[cut:])
                    self.assertNotIn(("session.own_block", "take"), self.methods(a))
                    self.assertEqual(self.written(a), answer.decode())

    def test_a_key_that_starts_like_an_answer_is_only_held_for_a_moment(self):
        for key in (b"\x1b[", b"\x1b]", b"\x1b[12;"):
            with self.subTest(key=key):
                a, clock = self.attachment("phone"), [10.0]
                with patch.object(rex.time, "monotonic", lambda: clock[0]):
                    a.write_input(key)
                    self.assertEqual(self.methods(a), [])
                    clock[0] += 1
                    a.write_input(b"")
                self.assertEqual(self.methods(a)[0], ("session.own_block", "take"))
                self.assertEqual(self.written(a), key.decode())

    def test_a_key_is_kept_when_taking_the_terminal_fails(self):
        a = self.attachment("phone")
        answer = a.control.call.side_effect
        a.control.call.side_effect = TimeoutError("no reply")
        with self.assertRaises(TimeoutError):
            a.write_input(b"l")
        a.control.call.side_effect = answer
        a.write_input(b"")                      # what the loop does after it has recovered
        self.assertEqual(self.written(a), "l")
        a.write_input(b"s")
        self.assertEqual(self.written(a), "ls")
        self.assertIn(("session.own_block", "take"), self.methods(a))

    def test_a_key_whose_write_may_have_arrived_is_never_sent_twice(self):
        a = self.attachment("me")
        a.control.request.side_effect = TimeoutError("the line is full")
        with self.assertRaises(TimeoutError):
            a.write_input(b"l")
        self.assertTrue(a.control.typed.has_keys())     # it counts as sent
        a.control.request.side_effect = lambda *request: self.asked.append(request)
        a.write_input(b"")
        self.assertEqual(self.written(a), "")
        a.drop_control()
        self.assertTrue(a.doubt)

    def test_what_is_open_is_counted_and_the_paste_state_is_exact(self):
        typed, end = rex.Typed(), "\x1b[201~"
        either = "\x1b[200~" + end

        def push(name, size, paste):
            typed.push(name, rextyped.Sent("write", size, paste))
        push("0", 9, None)
        self.assertEqual((typed.has_keys(), typed.due is None), (False, False))
        push("1", 9, end)
        push("2", 9, end)
        self.assertEqual((typed.has_keys(), typed.full(), typed.paste("")), (True, False, either))
        typed.take("1")
        self.assertEqual(typed.paste(end), end)         # the one still open changes nothing
        self.assertIsNone(typed.take("1"))
        push("3", rextyped.MUCH, "")
        self.assertEqual((typed.full(), typed.paste(end)), (True, either))
        for name in "302":
            self.assertTrue(typed.due and typed.take(name))
        self.assertEqual((typed.due, typed.bytes, typed.paste("")), (None, 0, ""))


class PhoneCommandTests(unittest.TestCase):
    """`kirx phone` with a stand-in for rex: nothing is paired and nothing reaches the network."""

    def run_phone(self, *args, rex_help="Show a QR code"):
        import os
        import subprocess
        import tempfile
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as d:
            if rex_help is not None:
                fake = Path(d, "rex")
                fake.write_text(f'#!/bin/sh\n[ "$2" = --help ] && {{ echo "{rex_help}"; exit 0; }}\necho "RAN $*"\n')
                fake.chmod(0o755)
            env = {**os.environ, "PATH": d, "HOME": d, "KITTYMUX_STATE": d + "/state", "XDG_RUNTIME_DIR": d, "KITTYMUX_SOCKET_DIRS": d}
            return subprocess.run([sys.executable, str(root / "bin/kittymux"), "phone", *args], env=env, text=True,
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=20)

    def test_list_and_remove_are_passed_on(self):
        self.assertIn("RAN pair list", self.run_phone("list").stdout)
        self.assertIn("RAN pair remove abc", self.run_phone("remove", "abc").stdout)

    def test_anything_else_is_refused(self):
        for args in (("confirm", "1"), ("remove",), ("remove", "--json"), ("rex://pair",)):
            with self.subTest(args=args):
                got = self.run_phone(*args)
                self.assertEqual((got.returncode, "RAN" in got.stdout), (2, False))

    def test_pairing_needs_a_terminal_to_compare_the_code_in(self):
        got = self.run_phone()
        self.assertEqual((got.returncode, "RAN" in got.stdout), (1, False))

    def test_a_missing_or_old_rex_says_what_to_do(self):
        self.assertIn("needs Rex", self.run_phone("list", rex_help=None).stderr)
        self.assertIn("Update Rex", self.run_phone("list", rex_help="unknown command").stderr)


if __name__ == "__main__":
    unittest.main()
