import base64
import hashlib
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_palette as P  # noqa: E402
import kittymux_remote as RM  # noqa: E402
import kittymux_rexattach as RA  # noqa: E402


def _read_client_frame(conn: socket.socket) -> tuple[int, bytes]:
    hdr = b""
    while len(hdr) < 2:
        chunk = conn.recv(2 - len(hdr))
        if not chunk:
            return 8, b""
        hdr += chunk
    op = hdr[0] & 0x0F
    masked = bool(hdr[1] & 0x80)
    length = hdr[1] & 0x7F
    if length == 126:
        length = struct.unpack("!H", _recv_exact(conn, 2))[0]
    elif length == 127:
        length = struct.unpack("!Q", _recv_exact(conn, 8))[0]
    mask = _recv_exact(conn, 4) if masked else b""
    payload = _recv_exact(conn, length)
    if masked:
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return op, payload


def _recv_exact(conn: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            raise EOFError("short read")
        buf.extend(chunk)
    return bytes(buf)


def _send_server_frame(conn: socket.socket, op: int, payload: bytes) -> None:
    n = len(payload)
    if n < 126:
        hdr = bytes([0x80 | op, n])
    elif n < 65536:
        hdr = struct.pack("!BBH", 0x80 | op, 126, n)
    else:
        hdr = struct.pack("!BBQ", 0x80 | op, 127, n)
    conn.sendall(hdr + payload)


class _MockRexServer:
    """Minimal loopback WebSocket server speaking Rex control API rev 30 and rex.data.bytes.v1."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.sock.listen(8)
        self.ticket = base64.urlsafe_b64encode(b"0123456789abcdef").decode("ascii").rstrip("=")
        self.uploaded: list[bytes] = []
        self.upload_meta: list[dict] = []
        self.closed_blocks: list[tuple[str, str]] = []
        self._stop = False
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    @property
    def endpoint(self) -> RA.Endpoint:
        return RA.Endpoint.parse(f"http://127.0.0.1:{self.port}")

    def close(self) -> None:
        self._stop = True
        try:
            self.sock.close()
        except OSError:
            pass

    def _serve(self) -> None:
        self.sock.settimeout(0.2)
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(3.0)
            req = b""
            while b"\r\n\r\n" not in req:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                req += chunk
            lines = req.decode("latin1").split("\r\n")
            path = lines[0].split()[1]
            headers = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            key = headers["sec-websocket-key"]
            proto = headers.get("sec-websocket-protocol", "")
            accept = base64.b64encode(hashlib.sha1((key + RA.WS_GUID).encode("ascii")).digest()).decode("ascii")
            resp = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\n"
                f"Sec-WebSocket-Protocol: {proto}\r\n\r\n"
            )
            conn.sendall(resp.encode("ascii"))
            if path == "/api/data":
                op, hello = _read_client_frame(conn)
                if op == 2 and hello[:1] == b"\x01":
                    _send_server_frame(conn, 2, b"\x02" + b"\x00" * 16)
                    data = bytearray()
                    while True:
                        fop, payload = _read_client_frame(conn)
                        if fop == 8:
                            break
                        if fop == 2:
                            data.extend(payload)
                    self.uploaded.append(bytes(data))
                return
            # Control connection
            _op, raw_hello = _read_client_frame(conn)
            _send_server_frame(conn, 1, json.dumps({
                "type": "welcome", "protocol": RA.CONTROL, "api_revision": 30,
                "client": {"reconnect_token": "tok"},
            }).encode("utf-8"))
            sid = "session:0a1b2c3d-0000-4000-8000-000000000001"
            while True:
                op, payload = _read_client_frame(conn)
                if op == 8 or not payload:
                    break
                msg = json.loads(payload.decode("utf-8"))
                rid, method, pl = msg["id"], msg["method"], msg.get("payload", {})
                if method == "session.list":
                    res = {"sessions": [{"session_id": sid, "label": "work"}]}
                elif method == "session.attach":
                    res = {"view": {"active_window_id": "w1", "windows": [{
                        "window_id": "w1", "focused_block_id": "b-term",
                        "layers": [{"blocks": [
                            {"block_id": "b-term", "creator_name": RA.TERMINAL_CREATOR},
                        ]}],
                    }]}}
                elif method == "session.list_blocks":
                    res = {"blocks": [{"block_id": "b-term", "creator_name": RA.TERMINAL_CREATOR},
                                      {"block_id": "b-tun", "creator_name": "com.superlogical.tunnel"}]}
                elif method == "com.superlogical.tunnel.info":
                    res = {"flavor": "dial", "target": "127.0.0.1:5173", "client_address": "127.0.0.1:8080", "connections": 2}
                elif method == "com.superlogical.terminal.list_dir":
                    res = {"path": pl.get("args", {}).get("path") or "/home/u/work", "home": "/home/u", "status": "ok",
                           "entries": [{"name": "api"}, {"name": "notes.txt", "file": True}]}
                elif method == "com.superlogical.terminal.upload_begin":
                    self.upload_meta.append(pl.get("args", {}))
                    res = {"ticket": self.ticket, "expires_in_ms": 10000}
                elif method == "block.close":
                    self.closed_blocks.append((pl["session_id"], pl["block_id"]))
                    res = {}
                else:
                    res = {}
                _send_server_frame(conn, 1, json.dumps({"type": "response", "id": rid, "payload": res}).encode("utf-8"))
        except Exception:
            pass
        finally:
            conn.close()


class ForwardSpecAndItemsTests(unittest.TestCase):
    def test_parse_forward_spec_variants_and_rejections(self):
        s1 = RM.parse_forward_spec("5173")
        self.assertEqual((s1.flavor, s1.local_port, s1.remote_port), ("dial", 5173, 5173))
        s2 = RM.parse_forward_spec("8080:5173")
        self.assertEqual((s2.flavor, s2.local_port, s2.remote_port), ("dial", 8080, 5173))
        s3 = RM.parse_forward_spec("R:9000:3000")
        self.assertEqual((s3.flavor, s3.local_port, s3.remote_port), ("listen", 9000, 3000))
        for bad in ("", "0", "70000", "abc", "5173; rm -rf /", "8080:99999",
                    "0.0.0.0:8080:localhost:80", "0.0.0.0:8080:80", "*:8080:80", "box:8080:80", "R:0.0.0.0:9000:3000", "127.0.0.1.example:1:2"):
            self.assertIsNone(RM.parse_forward_spec(bad), bad)
        self.assertEqual(RM.parse_forward_spec("localhost:8080:80").local_host, "localhost")

    def test_forward_items_and_action_validation(self):
        sid = "session:0a1b2c3d-0000-4000-8000-000000000001"
        fw = RM.forwards_from_tunnel_info(sid, "block:0a1b2c3d-0000-4000-8000-000000000002",
                                          {"flavor": "dial", "target": "127.0.0.1:5173", "client_address": "127.0.0.1:8080", "connections": 3})
        items = RM.forward_items([fw])
        self.assertEqual(items[0]["title"], "localhost:8080")
        self.assertEqual(items[0]["right"], "This computer")
        self.assertEqual(items[0]["action"], {"op": "port-local", "port": 8080})
        self.assertEqual(P.validate_action(items[0]["stop"]), items[0]["stop"])
        self.assertEqual(RM.forward_items([]), [])
        self.assertFalse(RM.forward_items([RM.Forward(sid, "b", "local", "listen", "127.0.0.1:80", "remote")])[0]["action"])
        self.assertIsNone(P.validate_action({"op": "rex-forward-close", "host": "bad host", "session": sid, "block": "b1"}))


class RemoteProtocolLoopbackTests(unittest.TestCase):
    def test_discover_close_list_dir_and_batch_upload_over_loopback(self):
        srv = _MockRexServer()
        try:
            fws = RM.discover_forwards(srv.endpoint)
            self.assertEqual(len(fws), 1)
            self.assertEqual((fws[0].local, fws[0].remote, fws[0].connections), ("127.0.0.1:8080", "127.0.0.1:5173", 2))

            RM.close_forward(srv.endpoint, fws[0].session_id, fws[0].block_id)
            self.assertEqual(srv.closed_blocks, [(fws[0].session_id, fws[0].block_id)])

            listed = RM.remote_list_dir(srv.endpoint, "work", "/home/u/work")
            self.assertEqual(listed["status"], "ok")
            self.assertEqual(listed["entries"][0]["name"], "api")

            with tempfile.TemporaryDirectory() as d:
                f1 = os.path.join(d, "one.txt")
                f2 = os.path.join(d, "two.bin")
                with open(f1, "wb") as fh:
                    fh.write(b"hello rex")
                with open(f2, "wb") as fh:
                    fh.write(b"\x00\x01\x02\x03")
                names = RM.upload_files(srv.endpoint, "work", [f1, f2])
                self.assertEqual(names, ["one.txt", "two.bin"])
                for _ in range(50):
                    if len(srv.uploaded) >= 2:
                        break
                    import time
                    time.sleep(0.02)
                self.assertEqual(len(srv.upload_meta), 2)
                self.assertEqual(srv.upload_meta[0]["count"], 2)
                self.assertEqual(srv.upload_meta[1]["index"], 1)
                self.assertEqual(srv.upload_meta[0]["batch"], srv.upload_meta[1]["batch"])
                self.assertEqual(srv.uploaded, [b"hello rex", b"\x00\x01\x02\x03"])
        finally:
            srv.close()


if __name__ == "__main__":
    unittest.main()
