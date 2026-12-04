"""Remote Rex host helpers: port-forward discovery/creation (`com.superlogical.tunnel` / `rex forward`) and file-drop upload
(`com.superlogical.terminal.upload_begin` + `rex.data.bytes.v1`).

Pure helpers + protocol clients (no kitty imports); unit-tested in tests/test_remote.py."""
from __future__ import annotations

import base64
import json
import os
import re
import socket
import struct
import time
import urllib.parse
import uuid
from dataclasses import dataclass

import kittymux_palette as P
import kittymux_rexattach as RA

UPLOAD_PROTOCOL = "rex.data.bytes.v1"
UPLOAD_CHUNK = 65536
_HOST_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "0.0.0.0", "::1", "[::1]"})


@dataclass(frozen=True)
class ForwardSpec:
    flavor: str        # "dial" (local -> remote) | "listen" (remote -> local)
    local_host: str
    local_port: int
    remote_host: str
    remote_port: int

    def label(self) -> str:
        arrow = "→" if self.flavor == "dial" else "←"
        return f"{self.local_host}:{self.local_port} {arrow} {self.remote_host}:{self.remote_port}"


@dataclass(frozen=True)
class Forward:
    session_id: str
    block_id: str
    host: str
    flavor: str
    local: str
    remote: str
    connections: int = 0
    ssh_agent: bool = False


def _valid_port(raw: str) -> int | None:
    if not raw or not raw.isascii() or not raw.isdecimal():
        return None
    n = int(raw)
    return n if 1 <= n <= 65535 else None


def parse_forward_spec(spec: str) -> ForwardSpec | None:
    """Parse `5173`, `8080:5173`, `127.0.0.1:8080:localhost:5173`, or `R:9000:3000` (reverse/listen). Returns None on invalid input."""
    s = (spec or "").strip()
    if not s or len(s) > 128 or any(ch.isspace() for ch in s):
        return None
    flavor = "dial"
    if len(s) >= 2 and s[0] in ("R", "r", "L", "l") and s[1] == ":":
        flavor = "listen" if s[0] in ("R", "r") else "dial"
        s = s[2:]
    parts = s.split(":")
    bind, thost = "127.0.0.1", "127.0.0.1"
    if len(parts) == 1:
        p1 = p2 = _valid_port(parts[0])
    elif len(parts) == 2:
        p1, p2 = _valid_port(parts[0]), _valid_port(parts[1])
    elif len(parts) == 3:
        if _valid_port(parts[0]) is not None:
            p1, thost, p2 = _valid_port(parts[0]), parts[1], _valid_port(parts[2])
        else:
            bind, p1, p2 = parts[0], _valid_port(parts[1]), _valid_port(parts[2])
    elif len(parts) == 4:
        bind, p1, thost, p2 = parts[0], _valid_port(parts[1]), parts[2], _valid_port(parts[3])
    else:
        return None
    if p1 is None or p2 is None or not _HOST_RE.match(bind) or not _HOST_RE.match(thost):
        return None
    return ForwardSpec(flavor=flavor, local_host=bind, local_port=p1, remote_host=thost, remote_port=p2)


def detect_local_port_url(url: str) -> int | None:
    """If `url` points at localhost/127.0.0.1 with an explicit TCP port (e.g. a dev server link in a remote terminal), return that port."""
    try:
        parsed = urllib.parse.urlparse((url or "").strip())
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https", "ws", "wss"):
        return None
    host = (parsed.hostname or "").lower()
    if host not in _LOCAL_HOSTS:
        return None
    port = parsed.port
    return port if isinstance(port, int) and 1 <= port <= 65535 else None


def forwards_from_tunnel_info(session_id: str, block_id: str, info: dict, *, host: str = "local") -> Forward | None:
    """Convert a `com.superlogical.tunnel.info` payload into a `Forward` record."""
    if not isinstance(info, dict):
        return None
    flavor = str(info.get("flavor") or "")
    if flavor not in ("dial", "listen"):
        return None
    conns = info.get("connections")
    connections = conns if isinstance(conns, int) and not isinstance(conns, bool) and conns >= 0 else 0
    if flavor == "dial":
        local = P._text(info.get("client_address") or "", 80) or "local"
        remote = P._text(info.get("target") or "", 120) or "remote"
    else:
        local = P._text(info.get("client_target") or "", 120) or "local"
        remote = P._text(info.get("address") or "", 80) or "remote"
    return Forward(
        session_id=P._text(session_id, 80),
        block_id=P._text(block_id, 80),
        host=P._text(host, 64) or "local",
        flavor=flavor,
        local=local,
        remote=remote,
        connections=connections,
        ssh_agent=bool(info.get("ssh_agent")),
    )


def forward_items(forwards: list[Forward], *, error: str = "") -> list[dict]:
    """Palette items for the Port Forwards card."""
    out: list[dict] = []
    if error:
        return [P._item("Port forwards", P._text(error, 100), "", ("✕", "hot"))]
    for fw in forwards:
        if fw.ssh_agent:
            title = f"SSH agent ({fw.remote})"
        else:
            arrow = "→" if fw.flavor == "dial" else "←"
            title = f"{fw.local} {arrow} {fw.remote}"
        detail = f"{fw.host} · {fw.flavor}"
        right = f"{fw.connections} active" if fw.connections else "idle"
        tone = "calm" if fw.connections else "muted"
        it = P._item("Port forwards", title, detail, ("⇄", tone), "", right,
                     {"op": "rex-forward-close", "host": fw.host, "session": fw.session_id, "block": fw.block_id})
        it["right_tone"] = tone
        out.append(it)
    if not out:
        out.append(P._item("Port forwards", "No active port forwards", "run `kittymux rex forward new PORT` to add one", ("⇄", "muted")))
    return out


def discover_forwards(endpoint: RA.Endpoint, *, host: str = "local") -> list[Forward]:
    """Query a Rex server over its control WebSocket for every tunnel block across every session."""
    ctrl = RA.RexControl(endpoint)
    out: list[Forward] = []
    try:
        listed = ctrl.call("session.list", {})
        sessions = listed.get("sessions") if isinstance(listed, dict) else []
        for s in sessions if isinstance(sessions, list) else []:
            sid = s.get("session_id") or s.get("id") if isinstance(s, dict) else None
            if not isinstance(sid, str) or not sid:
                continue
            try:
                attached = ctrl.call("session.attach", {"session_id": sid})
            except RA.ProtocolError:
                continue
            view = attached.get("view") if isinstance(attached, dict) else {}
            if not isinstance(view, dict):
                continue
            seen_blocks: set[str] = set()
            for win in view.get("windows") or []:
                if not isinstance(win, dict):
                    continue
                for layer in win.get("layers") or []:
                    if not isinstance(layer, dict):
                        continue
                    for blk in layer.get("blocks") or []:
                        if not isinstance(blk, dict):
                            continue
                        bid = blk.get("block_id") or blk.get("id")
                        creator = str(blk.get("creator_name") or blk.get("creator") or "").lower()
                        if not isinstance(bid, str) or not bid or bid in seen_blocks or "tunnel" not in creator:
                            continue
                        seen_blocks.add(bid)
                        try:
                            info = ctrl.call("com.superlogical.tunnel.info", {"session_id": sid, "block_id": bid, "args": {}})
                        except RA.ProtocolError:
                            continue
                        fw = forwards_from_tunnel_info(sid, bid, info, host=host)
                        if fw is not None:
                            out.append(fw)
    finally:
        ctrl.ws.close()
    return out


def close_forward(endpoint: RA.Endpoint, session_id: str, block_id: str) -> None:
    """Close one tunnel block on a Rex server via `block.close`."""
    ctrl = RA.RexControl(endpoint)
    try:
        ctrl.call("block.close", {"session_id": session_id, "block_id": block_id})
    finally:
        ctrl.ws.close()


def remote_list_dir(endpoint: RA.Endpoint, target: str, path: str = "") -> dict:
    """Call `com.superlogical.terminal.list_dir` on a Rex terminal block."""
    ctrl = RA.RexControl(endpoint)
    try:
        session_id, block_id = RA.resolve_block(ctrl, target)
        args = {"path": path} if path else {}
        return ctrl.call("com.superlogical.terminal.list_dir", {"session_id": session_id, "block_id": block_id, "args": args})
    finally:
        ctrl.ws.close()


def sanitize_upload_name(path: str) -> str:
    """Safe single basename with no path separators or control characters for `upload_begin`."""
    base = os.path.basename((path or "").rstrip("/"))
    clean = P._text(base, 180).replace("/", "_").replace("\\", "_")
    return clean or "file"


def upload_begin_args(path: str, size: int, *, ref: str, batch: str | None = None, index: int = 0, count: int = 1) -> dict:
    """Build the `args` dict for `com.superlogical.terminal.upload_begin`."""
    args: dict = {
        "ref": ref,
        "name": sanitize_upload_name(path),
        "size": int(size),
    }
    if batch:
        args["batch"] = batch
        args["index"] = int(index)
        args["count"] = int(count)
    return args


def _data_hello(ticket_b64: str) -> bytes:
    """Rex data HELLO frame: 0x01 + 16-byte ticket + 16-byte nonce + 8-byte offset (0)."""
    pad = "=" * (-len(ticket_b64) % 4)
    ticket = base64.urlsafe_b64decode(ticket_b64 + pad)
    if len(ticket) != 16:
        raise RA.ProtocolError(f"invalid upload ticket length ({len(ticket)})")
    return b"\x01" + ticket + os.urandom(16) + struct.pack("<Q", 0)


def upload_files(endpoint: RA.Endpoint, target: str, paths: list[str], *, timeout: float = 15.0) -> list[str]:
    """Upload one or more local regular files to a Rex terminal block via `upload_begin` + `rex.data.bytes.v1`.
    Once every file in the batch arrives, Rex types their remote paths into the terminal as if dropped/pasted."""
    if not paths:
        raise ValueError("at least one file path is required")
    resolved: list[tuple[str, int]] = []
    for p in paths:
        ap = os.path.abspath(p)
        if not os.path.isfile(ap):
            raise FileNotFoundError(f"not a regular file: {p}")
        resolved.append((ap, os.path.getsize(ap)))

    ctrl = RA.RexControl(endpoint)
    batch = str(uuid.uuid4()) if len(resolved) > 1 else None
    uploaded: list[str] = []
    try:
        session_id, block_id = RA.resolve_block(ctrl, target)
        for idx, (ap, size) in enumerate(resolved):
            ref = f"upload:{uuid.uuid4()}"
            args = upload_begin_args(ap, size, ref=ref, batch=batch, index=idx, count=len(resolved))
            res = ctrl.call("com.superlogical.terminal.upload_begin", {"session_id": session_id, "block_id": block_id, "args": args})
            ticket = res.get("ticket") if isinstance(res, dict) else None
            if not isinstance(ticket, str) or not ticket:
                raise RA.ProtocolError("upload_begin returned no ticket")
            ws = RA.WebSocket.open(endpoint, "/api/data", UPLOAD_PROTOCOL)
            try:
                ws.send(2, _data_hello(ticket))
                deadline = time.monotonic() + timeout
                welcome_op, _welcome_payload = ws.receive(deadline)
                if welcome_op != 2:
                    raise RA.ProtocolError("unexpected upload welcome frame")
                with open(ap, "rb") as f:
                    while True:
                        chunk = f.read(UPLOAD_CHUNK)
                        if not chunk:
                            break
                        ws.send(2, chunk)
                ws.close(graceful=True)
            finally:
                ws.close()
            uploaded.append(args["name"])
    finally:
        ctrl.ws.close()
    return uploaded
