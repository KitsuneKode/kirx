"""Wire-level checks using synthetic Rex streams."""
import base64
import hashlib
import json
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_rexattach as rex


def frame(opcode, payload=b"", *, fin=True):
    size = len(payload)
    length = bytes([size]) if size < 126 else b"\x7e" + struct.pack(">H", size)
    return bytes([opcode | (0x80 if fin else 0)]) + length + payload


def apc(nonce, kind):
    return b"\x1b_rex1;" + str(nonce).encode() + b";" + json.dumps({"type": kind}).encode() + b"\x1b\\"


def welcome(nonce=27):
    return struct.pack("<B16s3xIQ", 0x81, b"x" * 16, 60000, nonce)


class WebSocketTests(unittest.TestCase):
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

    def test_lone_detach_key_is_forwarded(self):
        keys = rex.TerminalInput()
        self.assertEqual(keys.feed(b"\x1c", 0), ("", False))
        self.assertEqual(keys.feed(b"", 2), ("\x1c", False))


if __name__ == "__main__":
    unittest.main()
