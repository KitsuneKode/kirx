"""Unit and loopback WebSocket protocol tests for Level 3 local Rex GUI client (`kittymux_rexclient`)."""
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
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_palette as P  # noqa: E402
import kittymux_rexattach as RA  # noqa: E402
import kittymux_rexclient as RC  # noqa: E402


class DefaultSocketTests(unittest.TestCase):
    def test_prefers_rex_server_env(self):
        with mock.patch.dict(os.environ, {"REX_SERVER": "/tmp/custom-rex.sock"}, clear=False):
            self.assertEqual(RA.default_socket(), "/tmp/custom-rex.sock")

    def test_uses_modern_rex_server_sock_by_default(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": d}, clear=False):
                os.environ.pop("REX_SERVER", None)
                self.assertEqual(RA.default_socket(), os.path.join(d, "rex", "server.sock"))

    def test_falls_back_to_legacy_socket_when_present(self):
        with tempfile.TemporaryDirectory() as d:
            legacy = os.path.join(d, "rex")
            srv = socket.socket(socket.AF_UNIX)
            try:
                srv.bind(legacy)
                with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": d}, clear=False):
                    os.environ.pop("REX_SERVER", None)
                    self.assertEqual(RA.default_socket(), legacy)
            finally:
                srv.close()


class WorkspacePlanTests(unittest.TestCase):
    def test_flattens_nested_splits_floats_and_reuses_attached_panes(self):
        view = {
            "revision": 7,
            "session_id": "session:0a1b2c3d-0000-4000-8000-000000000001",
            "label": "calm-otter",
            "active_window_id": "window:0a1b2c3d-0000-4000-8000-000000000010",
            "windows": [
                {
                    "window_id": "window:0a1b2c3d-0000-4000-8000-000000000010",
                    "label": "Code",
                    "focused_block_id": "block:b2",
                    "zoomed_block_id": "block:b2",
                    "layers": [
                        {
                            "layer_id": "layer:1",
                            "kind": "tiled",
                            "layout": {
                                "split": {
                                    "split_id": "s1",
                                    "direction": "horizontal",
                                    "ratio": 0.7,
                                    "before": {"block_id": "block:b1"},
                                    "after": {
                                        "split": {
                                            "split_id": "s2",
                                            "direction": "vertical",
                                            "ratio": 0.4,
                                            "before": {"block_id": "block:b2"},
                                            "after": {"block_id": "block:b3"},
                                        }
                                    },
                                }
                            },
                            "blocks": [
                                {"block_id": "block:b1", "label": "nvim", "creator_name": RA.TERMINAL_CREATOR},
                                {"block_id": "block:b2", "label": "claude", "creator_name": RA.TERMINAL_CREATOR},
                                {"block_id": "block:b3", "label": "tests", "creator_name": RA.TERMINAL_CREATOR},
                            ],
                        },
                        {
                            "layer_id": "layer:f1",
                            "kind": "floating",
                            "blocks": [{"block_id": "block:bf", "label": "scratch", "creator_name": RA.TERMINAL_CREATOR}],
                        },
                        {
                            "layer_id": "layer:f2",
                            "kind": "floating",
                            "state": "minimized",
                            "blocks": [{"block_id": "block:bm", "label": "hidden", "creator_name": RA.TERMINAL_CREATOR}],
                        },
                    ],
                }
            ],
        }
        plan = RC.plan_workspace(view, existing_blocks={"block:b1": 42})
        self.assertEqual(plan.label, "calm-otter")
        self.assertEqual(len(plan.windows), 1)
        w = plan.windows[0]
        self.assertTrue(w.active)
        self.assertEqual(w.zoomed_block_id, "block:b2")
        self.assertEqual([p.block_id for p in w.panes], ["block:b1", "block:b2", "block:b3", "block:bf"])
        p1, p2, p3, pf = w.panes
        self.assertEqual(p1.reuse_kitty_id, 42)
        self.assertEqual(p1.location, "tab")
        self.assertEqual(p2.location, "vsplit")
        self.assertEqual(p2.anchor_block_id, "block:b1")
        self.assertEqual(p2.bias, 30)
        self.assertTrue(p2.focused)
        self.assertEqual(p3.location, "hsplit")
        self.assertEqual(p3.anchor_block_id, "block:b2")
        self.assertEqual(p3.bias, 60)
        self.assertEqual(pf.location, "float")

    def test_token_store_uses_0600_permissions(self):
        with tempfile.TemporaryDirectory() as d:
            RC.save_token("unix:///tmp/s.sock", "tok-abc-123", state_dir=d)
            path = Path(d) / "rex-tokens.json"
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            self.assertEqual(RC.load_token("unix:///tmp/s.sock", state_dir=d), "tok-abc-123")

    def test_kitty_rex_map_and_context_extraction(self):
        ls = [{"tabs": [{"windows": [
            {"id": 7, "user_vars": {RC.VAR_SESSION: "session:1", RC.VAR_WINDOW: "window:1", RC.VAR_BLOCK: "block:9", RC.VAR_SERVER: "/tmp/r.sock"}},
            {"id": 8, "user_vars": {}},
        ]}]}]
        self.assertEqual(RC.kitty_rex_map(ls), {"block:9": 7})
        ctx = RC.current_pane_rex_context(ls, 7)
        self.assertEqual(ctx["session_id"], "session:1")
        self.assertEqual(ctx["block_id"], "block:9")
        self.assertEqual(RC.current_pane_rex_context(ls, 8)["block_id"], "")


class PaletteIntegrationTests(unittest.TestCase):
    def test_rex_details_attaches_workspace_action_and_validates(self):
        sid = "session:0a1b2c3d-0000-4000-8000-000000000001"
        view = {
            "session_id": sid,
            "label": "calm-otter",
            "windows": [{"window_id": "window:1", "label": "Main", "layers": [{"kind": "tiled", "blocks": [{"block_id": "block:1"}]}]}],
        }
        items = P.rex_details("Rex session", view)
        self.assertEqual(items[0]["action"], {"op": "rex-workspace", "id": sid})
        self.assertEqual(P.validate_action(items[0]["action"]), {"op": "rex-workspace", "id": sid})
        self.assertIsNone(P.validate_action({"op": "rex-workspace", "id": "not-a-session"}))
        for aid in ("rex-workspace", "rex-new-tab", "rex-split", "rex-undo-close"):
            self.assertIn(aid, P.ACTIONS)


def _ws_server_frame(opcode: int, payload: bytes) -> bytes:
    n = len(payload)
    if n < 126:
        hdr = bytes([0x80 | opcode, n])
    elif n < 65536:
        hdr = bytes([0x80 | opcode, 126]) + struct.pack(">H", n)
    else:
        hdr = bytes([0x80 | opcode, 127]) + struct.pack(">Q", n)
    return hdr + payload


def _read_client_frame(conn: socket.socket):
    def exact(n):
        buf = bytearray()
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                return None
            buf.extend(chunk)
        return bytes(buf)
    h = exact(2)
    if not h:
        return None
    op = h[0] & 0x0f
    ln = h[1] & 0x7f
    if ln == 126:
        ln = struct.unpack(">H", exact(2))[0]
    elif ln == 127:
        ln = struct.unpack(">Q", exact(8))[0]
    mask = exact(4)
    data = exact(ln)
    if data is None:
        return None
    return op, bytes(b ^ mask[i % 4] for i, b in enumerate(data))


class LoopbackRexControlTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.port = self.srv.getsockname()[1]
        self.srv.listen(4)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.stop.set()
        try:
            self.srv.close()
        except OSError:
            pass
        self.thread.join(timeout=2)

    def _serve(self):
        sid = "session:0a1b2c3d-0000-4000-8000-000000000001"
        view = {
            "revision": 1,
            "session_id": sid,
            "label": "calm-otter",
            "active_window_id": "window:w1",
            "windows": [{
                "window_id": "window:w1",
                "label": "Main",
                "focused_block_id": "block:b1",
                "layers": [{"kind": "tiled", "blocks": [
                    {"block_id": "block:b1", "label": "zsh", "creator_name": RA.TERMINAL_CREATOR}
                ]}],
            }],
        }
        while not self.stop.is_set():
            try:
                self.srv.settimeout(0.2)
                conn, _ = self.srv.accept()
            except OSError:
                continue
            with conn:
                head = b""
                while b"\r\n\r\n" not in head:
                    c = conn.recv(4096)
                    if not c:
                        break
                    head += c
                if b"\r\n\r\n" not in head:
                    continue
                hdrs = {}
                for ln in head.split(b"\r\n\r\n")[0].decode().split("\r\n")[1:]:
                    k, _, v = ln.partition(":")
                    hdrs[k.lower()] = v.strip()
                accept = base64.b64encode(hashlib.sha1((hdrs["sec-websocket-key"] + RA.WS_GUID).encode()).digest()).decode()
                conn.sendall((
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n"
                    f"Sec-WebSocket-Protocol: {hdrs['sec-websocket-protocol']}\r\n\r\n"
                ).encode())
                while not self.stop.is_set():
                    fr = _read_client_frame(conn)
                    if fr is None or fr[0] == 8:
                        break
                    msg = json.loads(fr[1].decode())
                    if msg.get("type") == "hello":
                        conn.sendall(_ws_server_frame(1, json.dumps({
                            "type": "welcome", "protocol": RA.CONTROL, "api_revision": 30,
                            "client": {"reconnect_token": "tok-live-1"},
                        }).encode()))
                        continue
                    method, rid, payload = msg.get("method"), msg.get("id"), msg.get("payload") or {}
                    self.calls.append((method, payload))
                    resp = {}
                    if method == "session.list":
                        resp = {"sessions": [{"session_id": sid, "label": "calm-otter"}]}
                    elif method == "session.create":
                        resp = {"session_id": sid}
                    elif method == "session.attach":
                        resp = {"view": view}
                    elif method == "session.new_window":
                        resp = {"window_id": "window:w2", "block_ids": ["block:b2"], "revision": 2}
                    elif method == "session.new_split":
                        resp = {"block_ids": ["block:b3"], "revision": 3}
                    elif method == "block.close":
                        resp = {"block_id": payload.get("block_id"), "revision": 4}
                    elif method == "client.undo_close":
                        resp = {"session_id": sid, "window_id": "window:w1", "block_id": "block:b1"}
                    elif method == "session.zoom_block":
                        resp = {"block_id": payload.get("block_id"), "zoomed": True, "revision": 5}
                    elif method in ("session.set_window_label", "session.set_label", "session.float_block",
                                    f"{RA.TERMINAL_CREATOR}.set_theme"):
                        resp = {"revision": 6}
                    conn.sendall(_ws_server_frame(1, json.dumps({"type": "response", "id": rid, "payload": resp}).encode()))

    def test_level3_control_operations_and_theme_sync(self):
        ep = RA.Endpoint.parse(f"127.0.0.1:{self.port}")
        with tempfile.TemporaryDirectory() as d:
            ctrl, _ = RC.connect_client(f"127.0.0.1:{self.port}", state_dir=d, use_token=True)
            try:
                sid, view = RC.resolve_or_create_session(ctrl, "calm-otter")
                self.assertEqual(view["label"], "calm-otter")
                wid, bid = RC.create_window(ctrl, sid, label="Logs", cwd="/tmp")
                self.assertEqual((wid, bid), ("window:w2", "block:b2"))
                sbid = RC.create_split(ctrl, sid, "block:b1", direction="vertical", cwd="/tmp")
                self.assertEqual(sbid, "block:b3")
                RC.close_block(ctrl, sid, "block:b1", undoable=True)
                undone = RC.undo_close(ctrl)
                self.assertEqual(undone["block_id"], "block:b1")
                z = RC.zoom_block(ctrl, sid, "block:b1")
                self.assertTrue(z["zoomed"])
                RC.rename_window(ctrl, sid, "window:w1", "Editor")
                RC.rename_session(ctrl, sid, "work")
                RC.float_block(ctrl, sid, "block:b1")
            finally:
                ctrl.ws.close(graceful=True)

            n = RC.sync_theme_to_session(ep, sid, {"foreground": "#d6deeb", "background": "#011627", "color1": "#ef5350"}, "dark")
            self.assertEqual(n, 1)

        methods = [m for m, _ in self.calls]
        self.assertIn("session.new_window", methods)
        self.assertIn("session.new_split", methods)
        self.assertIn("block.close", methods)
        self.assertIn("client.undo_close", methods)
        self.assertIn("session.zoom_block", methods)
        self.assertIn("session.set_window_label", methods)
        self.assertIn("session.set_label", methods)
        self.assertIn("session.float_block", methods)
        self.assertIn(f"{RA.TERMINAL_CREATOR}.set_theme", methods)


class LocalSetupTests(unittest.TestCase):
    def test_setup_without_rex_prints_install_url(self):
        with mock.patch("shutil.which", return_value=None):
            rc, lines = RC.run_setup(start=True)
            self.assertEqual(rc, 1)
            self.assertTrue(any(RC.INSTALL_URL in ln for ln in lines))

    def test_local_status_without_rex_never_starts_server(self):
        with mock.patch("shutil.which", return_value=None):
            st = RC.local_status("/nonexistent/rex.sock")
            self.assertFalse(st["installed"])
            self.assertEqual(st["state"], "Not installed")
            self.assertFalse(st["socket_exists"])


if __name__ == "__main__":
    unittest.main()
