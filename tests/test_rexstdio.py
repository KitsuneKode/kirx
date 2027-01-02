"""The socket bridge, including closes too awkward to time over a real sshd."""
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_rexkeep as K
import kittymux_rexssh as S

HOST = "ssh://studio"


class StdioTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, XDG_RUNTIME_DIR=tmp, KITTYMUX_STATE=tmp))
        S._private_folder(HOST)

    def test_status_errors(self):
        for output, reason in (("No Rex server is running at /run/rex", "not running"),
                               ("rex: not found", "not installed"), ("exec request failed on channel 0", "refused"),
                               ("open failed: unknown channel type", "refused")):
            with self.subTest(output=output):
                self.assertIn(reason, S.unanswered(output, HOST).why)

    def test_never_use_an_untrusted_cached_path(self):
        known = Path(os.environ["KITTYMUX_STATE"]) / ("rex-" + os.path.basename(S._file(HOST, "far")))
        for bad in ("stdio /tmp/$HOME", "/tmp/${HOME}", "/tmp/bad name", "/tmp/a\nb", "/tmp/;echo"):
            known.write_text(bad)
            with mock.patch.object(S, "_accepts", return_value=True), mock.patch.object(K, "_forward") as forward, \
                    mock.patch.object(K, "_status", return_value="rex: not found"):
                with self.assertRaisesRegex(S.Unlinked, "not installed"):
                    K.connect(HOST)
                forward.assert_not_called()

    def test_remember_only_a_working_route_and_renegotiate_on_failure(self):
        status = '{"listeners":[{"endpoint":"unix:///tmp/new.sock"}]}'
        with mock.patch.object(S, "_accepts", return_value=True), mock.patch.object(K, "_status", return_value=status) as ask, \
                mock.patch.object(K, "_forward", side_effect=[ConnectionResetError, "direct"]) as forward, \
                mock.patch.object(K, "_dial", side_effect=["first", "cached", ConnectionResetError]) as dial:
            self.assertEqual(K.connect(HOST), "first")
            self.assertEqual(K.connect(HOST), "cached")
            ask.assert_called_once_with(HOST)
            forward.assert_called_once_with(HOST, "/tmp/new.sock")
            self.assertEqual(K.connect(HOST), "direct")
            self.assertEqual((ask.call_count, forward.call_count, dial.call_count), (2, 2, 3))

    def test_early_list_never_guesses_an_ambiguous_name(self):
        with mock.patch.object(S, "rows", side_effect=[{}, {"labels": {"session:a": "lab", "session:b": "lab"}}] * 2):
            self.assertEqual(S.find(HOST, "lab", partial=True), {})
            self.assertEqual(S.find(HOST, "a", partial=True), {"session_id": "session:a"})

    def bridge(self, code):
        import kittymux_rexstdio as bridge
        self.enterContext(mock.patch.object(S, "inside", return_value=[sys.executable, "-c", code]))
        server = bridge.Listener(HOST, "/run/rex.sock")
        self.addCleanup(server.close)
        sock = self.enterContext(socket.socket(socket.AF_UNIX))
        sock.settimeout(8)
        sock.connect(S.socket_path(HOST))
        return sock

    def test_drains_both_ways_with_backpressure_and_local_eof(self):
        peer = self.bridge('import sys; out = sys.stdout.buffer; out.write(b"!" * 500000); out.flush(); out.write(sys.stdin.buffer.read())')
        request = os.urandom(1 << 20)

        def send():
            peer.sendall(request)
            peer.shutdown(socket.SHUT_WR)
        writer = threading.Thread(target=send)
        writer.start()
        with peer.makefile("rb") as data:
            self.assertEqual(data.read(), b"!" * 500000 + request)
        writer.join(2)
        self.assertFalse(writer.is_alive())

    def test_remote_half_close_still_accepts_input(self):
        marker = Path(os.environ["KITTYMUX_STATE"]) / "answer"
        peer = self.bridge(f'import os,sys; os.write(1,b"end"); os.close(1); open("{marker}", "wb").write(sys.stdin.buffer.read())')
        with peer.makefile("rb") as data:
            self.assertEqual(data.read(), b"end")
        tail = os.urandom(512000)
        peer.sendall(tail)
        peer.shutdown(socket.SHUT_WR)
        end = time.monotonic() + 5
        while (not marker.exists() or marker.stat().st_size != len(tail)) and time.monotonic() < end:
            time.sleep(.01)
        self.assertEqual(marker.read_bytes(), tail)
