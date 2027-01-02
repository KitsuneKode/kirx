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
        host = "host:0a1b2c3d-0000-4000-8000-000000000002"
        sid = "session:0a1b2c3d-0000-4000-8000-000000000001"
        view = {
            "session_id": sid,
            "label": "calm-otter",
            "windows": [{"window_id": "window:1", "label": "Main", "layers": [{"kind": "tiled", "blocks": [{"block_id": "block:1"}]}]}],
        }
        items = P.rex_details("Rex session", view, host=host)
        self.assertEqual(items[0]["action"], {"op": "rex-workspace", "host": host, "id": sid})
        self.assertEqual(P.validate_action(items[0]["action"]), {"op": "rex-workspace", "host": host, "id": sid})
        for bad in ({"id": "not-a-session", "host": host}, {"id": sid}, {"id": sid, "host": "studio"}, {"id": sid, "host": host, "empty": True}):
            self.assertIsNone(P.validate_action({"op": "rex-workspace", **bad}))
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
                    elif method == f"{RA.TERMINAL_CREATOR}.pwd":
                        resp = {"pwd": "file://localhost/tmp/demo%20dir"}
                    conn.sendall(_ws_server_frame(1, json.dumps({"type": "response", "id": rid, "payload": resp}).encode()))

    def test_level3_control_operations_and_theme_sync(self):
        ep = RA.Endpoint.parse(f"127.0.0.1:{self.port}")
        with tempfile.TemporaryDirectory() as d:
            ctrl, _ = RC.connect_client(f"127.0.0.1:{self.port}", state_dir=d, use_token=True)
            try:
                sid, view = RC.resolve_or_create_session(ctrl, "calm-otter")
                self.assertEqual(view["label"], "calm-otter")
                pwd = RC.query_block_pwd(ctrl, sid, "block:b1")
                self.assertEqual(pwd, "/tmp/demo dir")
                wid, bid = RC.create_window(ctrl, sid, label="Logs", cwd="/tmp", command=["zsh", "-i"], interactive=True)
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
        self.assertIn(f"{RA.TERMINAL_CREATOR}.pwd", methods)


class PowerUxTests(unittest.TestCase):
    def test_partial_and_total_launch_failures_reach_workspace_restore_and_cli(self):
        from kirx_cli import rex, rex_workspace
        import io
        view = json.loads((Path(__file__).parent / "fixtures/rex-session-view.json").read_text())
        blocks = view["windows"][0]["layers"][0]["blocks"]
        for first in (None, 42):
            ctrl = mock.Mock()
            ctrl.call.side_effect = [{"sessions": [{"session_id": view["session_id"]}]}, {"view": view}]
            with tempfile.TemporaryDirectory() as d, mock.patch.object(RC, "connect_client", return_value=(ctrl, "/fake")), \
                 mock.patch.object(RC, "_kitty_ls", return_value=[]), mock.patch.object(RC, "_kitty_rc"), \
                 mock.patch.object(RC, "launch_attached_pane", side_effect=[first, None]):
                result = RC.restore_workspaces("fake", "fake", "fake", state_dir=d)
            failed = [b["block_id"] for b in blocks[int(bool(first)):]]
            self.assertEqual(result["restored"][0]["failed"], failed)
            self.assertEqual(result["failed"], len(failed))
            self.assertEqual(result["opened"], int(bool(first)))
            with mock.patch.object(rex_workspace, "_own_kitty_socket", return_value="fake"), \
                 mock.patch.object(rex, "_own_kitty_socket", return_value="fake"), \
                 mock.patch.object(RC, "restore_workspaces", return_value=result), \
                 mock.patch.object(RC, "connect_client", return_value=(ctrl, "/fake")), \
                 mock.patch.object(RC, "resolve_or_create_session", return_value=("s", view)), \
                 mock.patch.object(RC, "open_workspace_in_kitty", return_value=result["restored"][0]), \
                 mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                for cmd in ("restore", "workspace"):
                    self.assertEqual(rex.rex_cmd([cmd, "--json"]), 1)
                    self.assertTrue(json.loads(out.getvalue())["failed"])
                    out.seek(0)
                    out.truncate()

    def test_reattach_retries_spawn_and_child_failure_with_a_cap(self):
        import types
        import kittymux_scan as scan
        boss = types.SimpleNamespace(listening_on="unix:/fake", all_windows=[])
        fdt = types.SimpleNamespace(get_boss=lambda: boss)
        rt = types.SimpleNamespace()
        with mock.patch.dict(sys.modules, {"kitty.fast_data_types": fdt}), mock.patch.object(scan, "_RT", rt), \
             mock.patch.object(RC.kittymux_switches, "enabled", return_value=True), \
             mock.patch.object(RC, "is_local_rex_ready", return_value=True), mock.patch.object(scan, "_debug"), \
             mock.patch.object(scan.time, "monotonic") as now, \
             mock.patch.object(scan.subprocess, "Popen", side_effect=[OSError(), mock.Mock(poll=lambda: 1), OSError()]) as spawn:
            for tick in range(10):
                now.return_value = tick * 30
                scan._maybe_autoreattach_rex()
                scan._maybe_autoreattach_rex()
                self.assertFalse(vars(rt).get("rex_autoreattached"))
            self.assertEqual(spawn.call_count, 3)

    def test_status_event_buffered_after_a_reply_does_not_wait_for_more_input(self):
        ctrl = RA.RexControl.__new__(RA.RexControl)
        ctrl.ws = mock.Mock()
        ctrl.on_event = mock.Mock()
        event = {"type": "event", "payload": {}}
        ctrl.ws.message.side_effect = [(1, json.dumps(event).encode()), None]
        ctrl.drain(readable=False)
        ctrl.ws.read.assert_not_called()
        ctrl.on_event.assert_called_once_with(event)

    def test_attached_program_status_reaches_scanner_and_clears(self):
        import types
        import kittymux_scan as scan
        import kittymux_psp as psp
        import kittymux_agents as agents
        event = json.loads((Path(__file__).parent / "fixtures/rex-events.jsonl").read_text().splitlines()[1])
        payload = event["payload"]["event"]["payload"]
        payload["payload"]["record"]["app"] = "codex"
        attachment = RA.Attachment(None, 0, 1)
        attachment.target = {"session_id": event["payload"]["session_id"], "block_id": payload["block_id"]}
        uv = {RC.VAR_BLOCK: payload["block_id"], RC.VAR_SESSION: event["payload"]["session_id"]}
        window = types.SimpleNamespace(id=79, user_vars=uv, child=types.SimpleNamespace(child_fd=5), title="Rex", as_text=lambda: "")
        argv = ["python3", "/bin/kirx", "rex", "attach", "--", payload["block_id"]]
        with mock.patch.object(attachment, "write") as write:
            attachment.status_event(dict(event, payload=dict(event["payload"], session_id="other")))
            write.assert_not_called()
            attachment.status_event(event)
            value = write.call_args.args[0].split(b"=", 2)[2].rstrip(b"\x07")
            uv[psp.VAR] = base64.b64decode(value).decode()
            payload.update(name="program_status_removed", payload={"ids": [""]})
            attachment.status_event(event)
            write.assert_called_with(psp.user_var(None))
        with mock.patch.object(os, "tcgetpgrp", return_value=123), \
             mock.patch("builtins.open", mock.mock_open(read_data="\0".join(argv).encode())), \
             mock.patch.object(scan, "_RT", types.SimpleNamespace(book={}, verdicts={})), \
             mock.patch.object(scan, "_panes", return_value={}), mock.patch.object(scan, "_journal_note"), \
             mock.patch.object(scan, "_record"), mock.patch.object(scan, "_announce"):
            self.assertEqual(agents.identify({"foreground_processes": [{"cmdline": argv}], "user_vars": uv})[0], "codex")
            scan.scan_window(window, 100)
            self.assertEqual(scan._RT.verdicts["79"]["state"], "waiting")
            uv.pop(psp.VAR)
            self.assertIsNone(scan.agent_of(window))
            uv[RC.VAR_AGENT] = "claude"
            self.assertEqual(scan.agent_of(window), "claude")
            self.assertIsNone(agents.agent_in(["sh"], uv))

    def test_parse_pwd_handles_file_url_and_plain_path(self):
        self.assertEqual(RC.parse_pwd("file://host/home/demo/my%20repo"), "/home/demo/my repo")
        self.assertEqual(RC.parse_pwd("/srv/work"), "/srv/work")
        self.assertEqual(RC.parse_pwd(""), "")

    def test_shell_layout_supports_command_interactive_and_theme(self):
        lay = RC._shell_layout("/tmp", command=["claude", "--help"], theme={"scheme": "dark"}, interactive=True)
        opts = lay["block"]["options"]
        self.assertEqual(opts["cwd"], "/tmp")
        self.assertEqual(opts["command"], ["claude", "--help"])
        self.assertTrue(opts["interactive"])
        self.assertEqual(opts["theme"], {"scheme": "dark"})

    def test_undo_close_window_ttl_and_clear(self):
        with tempfile.TemporaryDirectory() as d:
            srv = "/tmp/fake-rex.sock"
            RC.save_token(srv, "tok-abc", state_dir=d)
            self.assertFalse(RC.undo_close_available(srv, state_dir=d, now=100.0))
            RC.mark_undo_close(srv, state_dir=d, now=100.0)
            self.assertTrue(RC.undo_close_available(srv, state_dir=d, now=120.0))
            self.assertFalse(RC.undo_close_available(srv, state_dir=d, now=165.0))
            RC.clear_undo_mark(srv, state_dir=d)
            self.assertFalse(RC.undo_close_available(srv, state_dir=d, now=120.0))

    def test_save_token_preserves_client_with_live_undo_mark(self):
        with tempfile.TemporaryDirectory() as d:
            srv = "/tmp/fake-rex.sock"
            RC.save_token(srv, "tok-owner", state_dir=d)
            RC.mark_undo_close(srv, state_dir=d)
            # Unrelated connection (no from_token) must NOT clobber the undo-owning token
            RC.save_token(srv, "tok-other", state_dir=d)
            self.assertEqual(RC.load_token(srv, state_dir=d), "tok-owner")
            # Reconnecting WITH the stored token rotates it cleanly (T2 -> T3) while keeping undo_ts live
            RC.save_token(srv, "tok-rotated", state_dir=d, from_token="tok-owner")
            self.assertEqual(RC.load_token(srv, state_dir=d), "tok-rotated")
            self.assertTrue(RC.undo_close_available(srv, state_dir=d))
            # Canonical socket normalization: unix:///tmp/fake-rex.sock matches /tmp/fake-rex.sock
            self.assertTrue(RC.undo_close_available("unix:///tmp/fake-rex.sock", state_dir=d))
            self.assertEqual(RC.load_token("unix:///tmp/fake-rex.sock", state_dir=d), "tok-rotated")
            RC.clear_undo_mark("unix:///tmp/fake-rex.sock", state_dir=d)
            self.assertFalse(RC.undo_close_available(srv, state_dir=d))
            RC.save_token(srv, "tok-other", state_dir=d)
            self.assertEqual(RC.load_token(srv, state_dir=d), "tok-other")

    def test_reopen_prefers_newer_plain_pane_over_older_rex_close(self):
        import kittymux_focushist as FH
        saved = list(FH._RT.closed)
        try:
            FH._RT.closed = [
                {"cwd": "/tmp", "tab": 1, "near": None, "rex_block": "block:b1", "rex_server": "/tmp/rex.sock", "t": 100.0},
                {"cwd": "/tmp", "tab": 1, "near": None, "rex_block": "", "rex_server": "", "t": 105.0},
            ]
            boss = mock.MagicMock()
            boss.tab_for_id.return_value = None
            boss.window_id_map = {}
            boss.active_window = None
            boss.all_windows = []
            with mock.patch("time.time", return_value=110.0), \
                 mock.patch.object(FH, "_try_rex_undo", return_value=True) as try_rex:
                self.assertTrue(FH.reopen(boss))
                try_rex.assert_not_called()
                boss.call_remote_control.assert_called_once()
                # Next reopen sees the older Rex record and invokes Rex undo with its recorded server
                self.assertTrue(FH.reopen(boss))
                try_rex.assert_called_once_with(boss, "/tmp/rex.sock", rec=mock.ANY)
        finally:
            FH._RT.closed = saved

    def test_batch_undo_count_alias_preference_and_safe_cleanup(self):
        import time
        with tempfile.TemporaryDirectory() as d:
            # Duplicate alias keys: prefer the one with a live undo_ts
            RC._write_tokens({
                "/tmp/a.sock": {"token": "tok-plain"},
                "unix:///tmp/a.sock": {"token": "tok-undo", "undo_ts": time.time(), "undo_count": 2},
            }, state_dir=d)
            self.assertEqual(RC.load_token("/tmp/a.sock", state_dir=d), "tok-undo")
            self.assertTrue(RC.undo_close_available("/tmp/a.sock", state_dir=d))
            RC.clear_undo_mark("/tmp/a.sock", state_dir=d)
            # Still 1 remaining from the batch of 2!
            self.assertTrue(RC.undo_close_available("/tmp/a.sock", state_dir=d))
            RC.clear_undo_mark("/tmp/a.sock", state_dir=d)
            self.assertFalse(RC.undo_close_available("/tmp/a.sock", state_dir=d))

            # best_effort_close_block refuses to delete a block already attached in kitty @ ls OR after an RC timeout
            ls = [{"tabs": [{"windows": [{"id": 7, "user_vars": {RC.VAR_BLOCK: "block:attached"}}]}]}]
            with mock.patch.object(RC, "_kitty_ls", return_value=ls), \
                 mock.patch.object(RA, "RexControl") as mock_ctrl, \
                 mock.patch.object(RC, "close_block") as cb:
                RC._TLS.last_launch_timed_out = False
                RC.best_effort_close_block("/tmp/a.sock", "session:0a1b2c3d-0000-4000-8000-000000000001", "block:attached", sock="unix:/tmp/k")
                mock_ctrl.assert_not_called()
                cb.assert_not_called()

                # Simulated launcher timeout must also preserve the block (never connect or close)
                RC._TLS.last_launch_timed_out = True
                RC.best_effort_close_block("/tmp/a.sock", "session:0a1b2c3d-0000-4000-8000-000000000001", "block:new", sock="unix:/tmp/k")
                mock_ctrl.assert_not_called()
                cb.assert_not_called()
                RC._TLS.last_launch_timed_out = False

    def test_try_rex_undo_restores_record_on_fast_child_failure(self):
        import time
        import kittymux_focushist as FH
        saved = list(FH._RT.closed)
        rec = {"cwd": "/tmp", "tab": 1, "near": None, "rex_block": "block:b1", "rex_server": "/tmp/rex.sock", "t": time.time()}
        try:
            FH._RT.closed = [rec]
            boss = mock.MagicMock()
            boss.listening_on = "unix:/tmp/kitty-test"
            fake_proc = mock.MagicMock()
            fake_proc.wait.return_value = 1
            with mock.patch.object(RC, "undo_close_available", return_value=True), \
                 mock.patch("subprocess.Popen", return_value=fake_proc):
                self.assertTrue(FH.reopen(boss))
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline and not FH._RT.closed:
                    time.sleep(0.01)
                self.assertEqual(len(FH._RT.closed), 1)
                self.assertEqual(FH._RT.closed[0]["rex_block"], "block:b1")
        finally:
            FH._RT.closed = saved

    def test_autoreattach_retries_when_rex_becomes_ready_later(self):
        import types
        import kittymux_scan as KS
        import kittymux_switches as S
        rt = vars(KS._RT)
        old_flag = rt.pop("rex_autoreattached", None)
        try:
            fake_boss = types.SimpleNamespace(listening_on="unix:/tmp/kitty-test", all_windows=[])
            fake_fdt = types.SimpleNamespace(get_boss=lambda: fake_boss)
            ready = [False]
            with tempfile.TemporaryDirectory() as d, \
                 mock.patch.dict(sys.modules, {"kitty": types.SimpleNamespace(fast_data_types=fake_fdt), "kitty.fast_data_types": fake_fdt}), \
                 mock.patch.object(KS, "state_dir", return_value=d), mock.patch.dict(os.environ, {"KITTYMUX_REX": "0"}), \
                 mock.patch.object(KS, "_socket_link"), \
                 mock.patch.object(KS, "_publish_agents"), \
                 mock.patch.object(KS, "_retime"), \
                 mock.patch.object(RC, "is_local_rex_ready", side_effect=lambda: ready[0]), \
                 mock.patch.object(KS.subprocess, "Popen") as popen:
                S.set_switch(d, "rex-autoreattach", True)
                # Rex not up yet: scan_all() does NOT spawn and does NOT latch off
                KS.scan_all()
                popen.assert_not_called()
                self.assertFalse(rt.get("rex_autoreattached"))
                # Launch is in flight until the child exits successfully.
                popen.return_value.poll.return_value = 0
                ready[0] = True
                KS.scan_all()
                popen.assert_called_once()
                self.assertFalse(rt.get("rex_autoreattached"))
                KS.scan_all()
                self.assertTrue(rt.get("rex_autoreattached"))
                # Subsequent scan_all() ticks are no-ops
                KS.scan_all()
                popen.assert_called_once()
        finally:
            if old_flag is None:
                rt.pop("rex_autoreattached", None)
            else:
                rt["rex_autoreattached"] = old_flag

    def test_tabs_are_kept_once_somebody_said_yes(self):
        import kittymux_switches as S
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual((S.enabled("rex-persist", d, env={}), S.unanswered("rex-persist", d, {})), (False, True))
            self.assertFalse(S.enabled("rex-autoreattach", d, env={}) or S.unanswered("rex-autoreattach", d, {}))
            self.assertFalse(S.unanswered("rex-persist", d, env={"KITTYMUX_REX_PERSIST": "0"}))
            S.set_switch(d, "rex-persist", False)
            self.assertFalse(S.enabled("rex-persist", d, env={}) or S.unanswered("rex-persist", d, {}))
            S.set_switch(d, "rex-persist", True)
            S.set_switch(d, "rex-autoreattach", True)
            self.assertTrue(S.enabled("rex-persist", d, env={}))
            self.assertTrue(S.enabled("rex-autoreattach", d, env={}))

    def test_rex_health_detects_only_local_stale_blocks(self):
        ls = [{"tabs": [{"windows": [
            {"id": 10, "user_vars": {RC.VAR_BLOCK: "block:live", RC.VAR_SERVER: "unix:///tmp/rex.sock"}},
            {"id": 11, "user_vars": {RC.VAR_BLOCK: "block:gone", RC.VAR_SERVER: "/tmp/rex.sock"}},
            {"id": 12, "user_vars": {RC.VAR_BLOCK: "block:remote", RC.VAR_SERVER: "https://remote.example:7433"}},
        ]}]}]
        fake_status = {
            "installed": True, "binary": "/usr/bin/rex", "socket": "/tmp/rex.sock",
            "socket_exists": True, "state": "Running", "uptime": "5m", "sessions": 1,
            "systemd_unit": "enabled (rex.socket)", "linger": "yes", "install_url": RC.INSTALL_URL,
        }
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(RC, "local_status", return_value=fake_status), \
             mock.patch.object(RC, "live_block_ids", return_value={"block:live"}), \
             mock.patch("kittymux_rex.Client.discover", return_value=None):
            h = RC.rex_health(ls_data=ls, state_dir=d)
            self.assertEqual(h["stale_blocks"], [(11, "block:gone")])
            self.assertFalse(h["persist_on"])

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


class EmptyWorkspaceTests(unittest.TestCase):
    def test_palette_opens_a_shell_only_if_the_session_is_still_empty(self):
        from kirx_cli import actions, rex_workspace
        view = json.loads((Path(__file__).parent / "fixtures/rex-session-view.json").read_text())
        sid = view["session_id"]
        for windows in (None, [], view["windows"]):
            ctrl = mock.Mock()
            ctrl.call.return_value = {"view": view}
            with mock.patch.object(rex_workspace, "_own_kitty_socket", return_value="fake"), \
                 mock.patch.object(actions.kittymux_pick, "installed_agents", return_value=[]), \
                 mock.patch.object(RC, "connect_client", return_value=(ctrl, "/fake")), \
                 mock.patch("kittymux_rexhost.address", return_value="/fake"), \
                 mock.patch.object(RC, "resolve_or_create_session", return_value=(sid, dict(view, windows=windows) if windows is not None else {"session_id": sid, "revision": 0})), \
                 mock.patch.object(RC, "create_window") as create, \
                 mock.patch.object(RC, "open_workspace_in_kitty", return_value=dict(view, opened=[10], reused=[], failed=[])) as opened, \
                 mock.patch("builtins.print"):
                self.assertEqual(actions.act_cmd([json.dumps({"op": "rex-workspace", "host": "local", "id": sid, "empty": True})]), 0)
            self.assertEqual(create.call_count, int(not windows))
            self.assertEqual(opened.call_args.args[-1], view)
