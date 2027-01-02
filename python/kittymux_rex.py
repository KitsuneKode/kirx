"""Rex CLI adapter and in-memory session model. No kitty imports or persisted data."""
from __future__ import annotations

import json
import os
import re
import selectors
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote

import kittymux_logos

_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_SESSION = re.compile("session:" + _UUID)
_HOST = re.compile("host:" + _UUID)
_TERMINAL = "com.superlogical.terminal"
_ACTIVITY = {"blocked": "waiting", "error": "error", "working": "working", "done": "done", "idle": ""}
_STATES = tuple(_ACTIVITY.values())
_RETRY = 15
_MAX_LINE = 1024 * 1024


def valid_session_id(value) -> bool:
    return isinstance(value, str) and _SESSION.fullmatch(value) is not None


def valid_target(sid, wid, bid, *, allow_unplaced=False) -> bool:
    window = isinstance(wid, str) and re.fullmatch("window:" + _UUID, wid) is not None
    return (valid_session_id(sid) and (window or (allow_unplaced and wid == ""))
            and isinstance(bid, str) and re.fullmatch("block:" + _UUID, bid) is not None)


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _objects(value) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _text(value) -> str:
    return "".join(char for char in value[:256] if char.isprintable()).strip() if isinstance(value, str) else ""


def windows(view: dict) -> tuple[tuple[str, int], ...]:
    return tuple((_text(w.get("label")) or "Window",
                  sum(len(_objects(layer.get("blocks"))) for layer in _objects(w.get("layers"))))
                 for w in _objects(view.get("windows")))


def generated_window(label: str) -> bool:
    return bool(re.fullmatch(r"Window [0-9a-f]{8}", label))


def machine(host_id: str = "local", label: str = "") -> str:
    """Only presentation uses this name. Keep the server identity for actions and JSON."""
    return "This computer" if host_id == "local" else _text(label) or host_id


@dataclass(frozen=True)
class Window:
    id: str
    title: str
    folder: str
    marks: tuple[str, ...]
    state: str


@dataclass(frozen=True)
class Block:
    """One terminal. `records`: (state, program, its process) of everything that reports there, also of one that has ended.
    kittymux_working.of_block says what that comes to."""
    id: str
    window: str
    title: str
    folder: str
    records: tuple
    machine: str          # the computer its program runs on, which need not be the server's


@dataclass(frozen=True)
class Session:
    id: str
    label: str
    windows: int | None
    blocks: int | None
    state: str = ""
    block_states: tuple[tuple[str, str], ...] = ()
    rows: tuple[Window, ...] = ()
    terminals: tuple[Block, ...] = ()

    @property
    def counts(self) -> str:
        if self.windows is None or self.blocks is None:
            return "Details unavailable"
        w, b = self.windows, self.blocks
        return f"{w} window{'s' if w != 1 else ''} · {b} block{'s' if b != 1 else ''}"


@dataclass(frozen=True)
class Host:
    id: str
    label: str
    sessions: tuple[Session, ...] = ()
    endpoint: str = ""
    offline: bool = False
    machine: str = ""     # the server's own id, to compare with Block.machine


class Model:
    """One endpoint. The view owns topology and events own activity between snapshots."""

    def __init__(self, endpoint: str):
        self.endpoint = endpoint
        self.views: dict[str, dict] = {}
        self.blocks: dict[tuple[str, str, str], dict] = {}
        self.programs: dict[tuple[str, str, str], dict] = {}
        self.labels: dict[str, str] = {}

    def remove(self, session: str) -> None:
        self.views.pop(session, None)
        self.labels.pop(session, None)
        for key in [key for key in self.blocks if key[1] == session]:
            del self.blocks[key]
            self.programs.pop(key, None)

    def set_view(self, session: str, view: dict) -> list[str]:
        """Replace topology and return new terminal blocks whose status needs a baseline."""
        revision = view.get("revision")
        if (view.get("session_id") != session or not isinstance(revision, int)
                or revision < self.views.get(session, {}).get("revision", -1)):
            return []
        self.views[session] = view
        self.labels[session] = _text(view.get("label")) or self.labels.get(session, "Session")
        members = {
            b["block_id"]: b for w in _objects(view.get("windows")) for layer in _objects(w.get("layers"))
            for b in _objects(layer.get("blocks")) if isinstance(b.get("block_id"), str)
        }
        for key in [key for key in self.blocks if key[1] == session and key[2] not in members]:
            del self.blocks[key]
            self.programs.pop(key, None)
        new = []
        for bid, block in members.items():
            key = (self.endpoint, session, bid)
            if key not in self.blocks:
                self.programs[key] = {}
                self.blocks[key] = {}
                if block.get("creator_name") == _TERMINAL:
                    new.append(bid)
        return new

    def set_records(self, session: str, block: str, records) -> None:
        current = self.blocks.get((self.endpoint, session, block))
        if current is not None:
            for rec in _objects(records):
                self._record(current, rec)

    @staticmethod
    def _record(current: dict, record: dict) -> None:
        rid, state = record.get("id", ""), record.get("state")
        if isinstance(rid, str) and isinstance(state, str) and state in _ACTIVITY:
            app = _text(record.get("effective_app")) or _text(record.get("app"))
            current[rid] = (_ACTIVITY[state], app, _pid(record))

    def event(self, line: bytes | str) -> str | None:
        """Apply a Rex JSON line. Return the session id if a new view is needed."""
        try:
            event = _dict(json.loads(line))
        except (ValueError, RecursionError):
            return None
        if event.get("type") == "event":       # the protocol envelope, if passed through by a CLI version
            event = _dict(event.get("payload"))
        kind, data = event.get("type"), _dict(event.get("payload"))
        session = _dict(data.get("session")) if kind == "session_created" else data
        sid = session.get("session_id")
        if not valid_session_id(sid):
            return None
        if kind == "session_created":
            self.labels[sid] = _text(session.get("label")) or "Session"
            return sid
        if kind == "session_destroyed":
            self.remove(sid)
        if kind == "session_moved" and sid in self.labels:
            label = self.labels.pop(sid)
            before = data.get("before_session_id")
            order = {}
            for key, name in self.labels.items():
                if key == before:
                    order[sid] = label
                order[key] = name
            self.labels = order
            self.labels.setdefault(sid, label)
        if kind != "session_event":
            return None
        event = _dict(data.get("event"))
        kind, data = event.get("type"), _dict(event.get("payload"))
        if kind == "session_view_changed":
            revision = data.get("revision")
            if isinstance(revision, int) and revision > self.views.get(sid, {}).get("revision", -1):
                return sid
        if kind == "block_event" and data.get("creator_name") == _TERMINAL and isinstance(data.get("block_id"), str):
            self._status_event(sid, data)
        return None

    def _status_event(self, sid: str, data: dict) -> None:
        key = (self.endpoint, sid, data["block_id"])
        records = self.blocks.get(key)
        if records is None:
            return
        name, payload = data.get("name"), _dict(data.get("payload"))
        program = self.programs[key]
        if name == "process_changed":
            fg = _dict(payload.get("foreground")) or _dict(payload.get("child"))
            program["name"] = _text(fg.get("name"))
            if cwd := _text(fg.get("cwd")):
                program["cwd"] = cwd
        elif name == "pwd_changed":
            program["cwd"] = _text(payload.get("pwd"))
        elif name == "title_changed":
            program["title"] = _text(payload.get("title"))
        elif name == "program_status_changed":
            self._record(records, _dict(payload.get("record")))
        if name == "program_status_removed" and isinstance(payload.get("ids"), list):
            for rid in payload["ids"]:
                if isinstance(rid, str):
                    records.pop(rid, None)

    def _terminals(self, sid, row: Window, window) -> list[Block]:
        out = []
        for b in (b for layer in _objects(window.get("layers")) for b in _objects(layer.get("blocks")) if isinstance(b.get("block_id"), str)):
            reports = self.blocks[self.endpoint, sid, b["block_id"]].values()
            out.append(Block(b["block_id"], row.id, row.title, row.folder, tuple(reports), _text(b.get("host_id"))))
        return out

    def _window(self, sid, window, states) -> Window:
        blocks = [b for layer in _objects(window.get("layers")) for b in _objects(layer.get("blocks"))
                  if isinstance(b.get("block_id"), str)]
        blocks.sort(key=lambda b: b["block_id"] != window.get("focused_block_id"))
        marks, activity = [], set()
        title, folder = _text(window.get("label")), ""
        for b in blocks:
            bid = b["block_id"]
            key = (self.endpoint, sid, bid)
            program = self.programs[key]
            reports = self.blocks[key].values()
            state = states[bid]
            activity.add(state)
            app = next((app for st, app, _pid in reports if st == state and app), "")
            name = app or program.get("name") or _text(b.get("label"))
            if not marks:
                if not title or generated_window(title):
                    title = program.get("title") or name or "Window"
                path = program.get("cwd") or _text(b.get("cwd"))
                if path.startswith("file://"):
                    path = unquote("/" + path[7:].partition("/")[2])
                folder = _text(path.rstrip("/").rsplit("/", 1)[-1]) or ("/" if path == "/" else "")
            marks.append(kittymux_logos.logo_for_cmdlines([[name]]) if name else "")
        return Window(_text(window.get("window_id")), title or "Window", folder, tuple(marks),
                      next((s for s in _STATES if s in activity), ""))

    def sessions(self) -> tuple[Session, ...]:
        states = {}
        for (_, sid, bid), records in self.blocks.items():
            activity = {r[0] for r in records.values()}
            states.setdefault(sid, {})[bid] = next((s for s in _STATES if s in activity), "")
        out = []
        for sid, name in self.labels.items():
            if sid not in self.views:
                out.append(Session(sid, name, None, None))
                continue
            by_block = states.get(sid, {})
            shown = _objects(self.views[sid].get("windows"))
            rows = tuple(self._window(sid, w, by_block) for w in shown)
            terminals = tuple(b for row, w in zip(rows, shown) for b in self._terminals(sid, row, w))
            state = next((s for s in _STATES if s in by_block.values()), "")
            out.append(Session(sid, name, len(rows), len(by_block), state, tuple(by_block.items()), rows, terminals))
        return tuple(out)


_RT = sys.modules.setdefault("_kittymux_rex_rt", SimpleNamespace(inactive_socket=None))  # (sock_sig, service_procs_path | None, checked_mono)
_INACTIVE_TTL = 300.0


def _default_local_socket_sig() -> tuple | None:
    """Return (path, st_ino, st_mtime_ns) if a default local Rex Unix socket exists, else None.
    Returns ('remote', 0, 0) when REX_HOME explicitly points at a non-Unix URL."""
    home = os.environ.get("REX_HOME", "")
    if home:
        if home.startswith("unix:///"):
            candidates = [Path(home[7:])]
        elif "://" in home:
            return ("remote", 0, 0)
        else:
            candidates = [Path(home)]
    else:
        rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        rex_rt = os.environ.get("REX_RUNTIME_DIR") or os.path.join(rt, "rex")
        candidates = [Path(rex_rt) / "server.sock", Path(rt) / "rex"]
    for cand in candidates:
        try:
            st = cand.stat()
            if stat.S_ISSOCK(st.st_mode):
                return (str(cand), st.st_ino, st.st_mtime_ns)
        except OSError:
            continue
    return None


def _service_cgroup_procs(socket_cg: str) -> Path | None:
    if not socket_cg or not socket_cg.startswith("/"):
        return None
    parent = Path("/sys/fs/cgroup" + socket_cg.rsplit("/", 1)[0])
    if not parent.is_dir():
        return None
    return parent / "rex.service" / "cgroup.procs"


def _local_available(endpoint: str, *, fresh: bool = False) -> bool:
    """Skip missing local sockets and Rex's inactive socket-activated service."""
    if endpoint:
        if not endpoint.startswith("unix:///"):
            return False
        try:
            return stat.S_ISSOCK(Path(endpoint[7:]).stat().st_mode)
        except OSError:
            return False
    sock_sig = _default_local_socket_sig()
    if sock_sig is None:
        _RT.inactive_socket = None
        return False
    if sock_sig[0] == "remote":
        return True
    now = time.monotonic()
    cached = _RT.inactive_socket
    if not fresh and cached is not None and cached[0] == sock_sig:
        procs_path, checked = cached[1], cached[2]
        if procs_path is not None and procs_path.parent.parent.is_dir():
            try:
                if not procs_path.read_text(encoding="utf-8", errors="ignore").strip():
                    return False
            except OSError:
                return False
        elif now - checked < _INACTIVE_TTL:
            return False
    systemctl = shutil.which("systemctl")
    if systemctl is None:
        return True
    try:
        units = subprocess.run([systemctl, "--user", "show", "--property=Id,ActiveState,ControlGroup",
                                "rex.socket", "rex.service"], text=True, capture_output=True, timeout=1)
    except (OSError, subprocess.SubprocessError):
        return True
    states, cgroups = {}, {}
    for unit in units.stdout.strip().split("\n\n"):
        props = dict(line.split("=", 1) for line in unit.splitlines() if "=" in line)
        uid = props.get("Id")
        if uid:
            states[uid] = props.get("ActiveState")
            cgroups[uid] = props.get("ControlGroup", "")
    inactive = states.get("rex.socket") == "active" and states.get("rex.service") in {"inactive", "failed"}
    if inactive:
        _RT.inactive_socket = (sock_sig, _service_cgroup_procs(cgroups.get("rex.socket", "")), now)
        return False
    _RT.inactive_socket = None
    return True


class Client:
    def __init__(self, binary: str, endpoint: str = "", *, local: bool = True):
        self.binary, self.endpoint, self.local = binary, endpoint, local

    @classmethod
    def discover(cls) -> Client | None:
        if os.environ.get("KITTYMUX_REX") == "0":
            return None
        binary = shutil.which("rex")
        return cls(binary, os.environ.get("KITTYMUX_REX_ENDPOINT", "")) if binary else None

    def command(self, *args: str, request_timeout: int = 2) -> list[str]:
        at = ["-S", self.endpoint] if self.endpoint else []
        return [self.binary, "--autostart=false", f"--timeout={request_timeout}s", *at, *args]

    @staticmethod
    def env() -> dict:
        env = dict(os.environ, REX_AUTOSTART="0")
        if runtime := env.get("XDG_RUNTIME_DIR"):
            env.setdefault("REX_RUNTIME_DIR", os.path.join(runtime, "rex"))
        for key in ("REX_SERVER", "REX_SESSION", "REX_BLOCK", "REX_CLIENT"):
            env.pop(key, None)
        return env

    def run(self, *args: str, timeout: float = 4):
        try:
            return subprocess.run(self.command(*args, request_timeout=min(int(timeout) - 1, 10)), env=self.env(),
                                  text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=timeout)
        except (OSError, subprocess.SubprocessError):
            return None

    def json(self, *args: str, timeout: float = 4) -> dict | None:
        result = self.run(*args, timeout=timeout)
        if result is not None and result.returncode == 0:
            try:
                data = json.loads(result.stdout)
                return data if isinstance(data, dict) else None
            except (ValueError, RecursionError):
                pass
        return None

    def can_read(self) -> bool:
        return _local_available(self.endpoint) if self.local or self.endpoint.startswith("unix://") else True

    def status(self) -> dict | None:
        return self.json("server", "status", "--json")

    def sessions(self) -> dict | None:
        return self.json("ls", "--json")

    def view(self, session: str) -> dict | None:
        return self.json("api", "call", "-s", session, "session.view") if valid_session_id(session) else None

    def records(self, session: str, block: str) -> list:
        if not valid_session_id(session) or not re.fullmatch("block:" + _UUID, block):
            return []
        return _objects((self.json("block", "call", "-s", session, "-b", block, "program_status") or {}).get("records"))

    def hosts(self) -> list[tuple[str, str, tuple[str, ...]]]:
        # hosts --json combines the CLI's local and home sources. The scoped API
        # also works when an explicitly selected Unix socket is neither source.
        result = self.json("hosts", "--json") if not self.endpoint else self.json("api", "call", "hosts.list")
        out = []
        for entry in _objects((result or {}).get("hosts")):
            entry = _dict(entry.get("host")) or entry
            hid, label, endpoints = entry.get("id"), _text(entry.get("label")), entry.get("endpoints")
            if isinstance(hid, str) and _HOST.fullmatch(hid) and label and isinstance(endpoints, list):
                addresses = tuple(dict.fromkeys(e for e in endpoints if _allowed_address(e) and e != self.endpoint))
                if addresses:
                    out.append((hid, label, addresses))
        return out

    def for_host(self, host: str) -> Client | None:
        if host == "local":
            return self if _local_available(self.endpoint) else None
        if not isinstance(host, str) or not _HOST.fullmatch(host) or not _local_available(self.endpoint):
            return None
        for hid, _, addresses in self.hosts():
            if hid == host:
                for endpoint in addresses:
                    client = Client(self.binary, endpoint, local=False)
                    if client.can_read() and client.status():
                        return client
        return None

    def view_into(self, model: Model, session: str, stop: threading.Event) -> None:
        view = self.view(session)
        if view:
            for block in model.set_view(session, view):
                if stop.is_set():
                    break
                model.set_records(session, block, self.records(session, block))

    def events(self):
        return subprocess.Popen(self.command("events", "--all", "--json"), env=self.env(),
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def _allowed_address(value) -> bool:
    # The CLI can run an SSH helper on the remote machine. Background discovery
    # uses direct endpoints, where the auto-start flag applies to this client.
    return (isinstance(value, str) and 0 < len(value) <= 512 and not value.startswith("-")
            and not any(ch.isspace() or not ch.isprintable() for ch in value)
            and ("://" not in value or value.startswith(("unix://", "https://", "http://", "tailnet://"))))


def _pid(record) -> int:
    """The process a program's report belongs to, 0 when Rex does not say."""
    pid = _dict(record.get("owner")).get("pid")
    return pid if isinstance(pid, int) and pid > 1 else 0


def valid_host_id(value) -> bool:
    return isinstance(value, str) and (value == "local" or _HOST.fullmatch(value) is not None)


@dataclass(frozen=True)
class ServerSummary:
    state: str
    started_at: str = ""
    login: str = ""
    tailscale: str = ""
    clients: int | None = None
    instance: str = ""

    def uptime(self) -> str:
        try:
            elapsed = max(0, int((datetime.now(timezone.utc) - datetime.fromisoformat(self.started_at)).total_seconds()))
        except (TypeError, ValueError, OverflowError):
            return ""
        hours, mins = divmod(elapsed // 60, 60)
        days, hours = divmod(hours, 24)
        return f"{days}d {hours}h" if days else f"{hours}h {mins}m" if hours else f"{mins}m"


def server_summary() -> ServerSummary:
    client = Client.discover()
    if client is None:
        return ServerSummary("Not installed")
    status = client.status() if _local_available(client.endpoint, fresh=True) else None
    if not status:
        return ServerSummary("Stopped")
    tailscale = _dict(status.get("tailscale"))
    clients = client.json("client", "ls", "--json")
    count = sum(_dict(c.get("info")).get("kind") != "cli" and c.get("connection_state") == "connected"
                for c in _objects(clients.get("clients"))) if clients is not None else None
    return ServerSummary("Running", _text(status.get("started_at")), _text(_dict(tailscale.get("account")).get("login_name")),
                         _text(tailscale.get("state")), count, _text(status.get("instance_id")))


class Follower:
    """One bounded connection worker. Callbacks receive immutable display data."""

    def __init__(self, client: Client, host_id: str, label: str, notify, addresses=()):
        self.client, self.host_id, self.label, self.notify = client, host_id, label, notify
        self.addresses = addresses
        self.stop = threading.Event()
        self.host: Host | None = None
        self.lock = threading.Lock()
        self.proc = None
        self.thread = threading.Thread(target=self._follow, daemon=True)
        self.thread.start()

    def close(self) -> None:
        with self.lock:
            self.stop.set()
            if self.proc is not None:
                self.proc.kill()

    def _publish(self, host: Host | None) -> None:
        if host is None and self.host_id != "local" and self.host is not None:
            host = replace(self.host, offline=True)
        if host != self.host and not self.stop.is_set():
            self.host = host
            self.notify()

    def _follow(self) -> None:
        while not self.stop.is_set():
            candidates = (Client(self.client.binary, addr, local=False) for addr in self.addresses) if self.addresses else (self.client,)
            for client in candidates:
                if self.stop.is_set():
                    return
                if not client.can_read():
                    continue
                try:
                    status = client.status()
                    if not status:
                        continue
                    if status.get("exit_empty") and status.get("session_count") == 0:
                        self._publish(Host(self.host_id, self.label))
                    else:
                        self._read(client, bool(status.get("exit_empty")), _text(status.get("host_id")))
                        self._publish(None)
                    break
                except (OSError, ValueError, subprocess.SubprocessError):
                    self._publish(None)
            else:
                self._publish(None)
            self.stop.wait(_RETRY)

    def _read(self, client: Client, exit_empty: bool, machine: str = "") -> None:
        with self.lock:
            if self.stop.is_set():
                return
            proc = self.proc = client.events()
        endpoint = client.endpoint
        if not endpoint:
            socket_info = _default_local_socket_sig()
            if socket_info and socket_info[0] != "remote":
                endpoint = socket_info[0]
        model = Model(endpoint)
        with proc, selectors.DefaultSelector() as poll:
            try:
                poll.register(proc.stdout, selectors.EVENT_READ)
                # A separate status call emits client_joined once this stream
                # is subscribed. Take the baseline after delivery has started.
                for _ in range(4):
                    if self.stop.is_set():
                        return
                    client.status()
                    if poll.select(0.2):
                        break
                else:
                    return
                if not self._reconcile(client, model, machine):
                    return
                data = b""
                while not self.stop.is_set():
                    if not poll.select(0.5):
                        continue
                    chunk = os.read(proc.stdout.fileno(), 64 * 1024)
                    if not chunk:
                        break
                    *lines, data = (data + chunk).split(b"\n")
                    if len(data) > _MAX_LINE:
                        break
                    for line in lines:
                        if self.stop.is_set():
                            return
                        if len(line) <= _MAX_LINE and (sid := model.event(line)):
                            client.view_into(model, sid, self.stop)
                    self._publish(Host(self.host_id, self.label, model.sessions(), model.endpoint, machine=machine))
                    if exit_empty and not model.labels:
                        return
            finally:
                with self.lock:
                    self.proc = None
                    proc.kill()

    def _reconcile(self, client: Client, model: Model, machine: str = "") -> bool:
        snapshot = client.sessions()
        if snapshot is None:
            return False
        for entry in _objects(snapshot.get("sessions")):
            if self.stop.is_set():
                return False
            sid = entry.get("session_id")
            if valid_session_id(sid):
                model.labels[sid] = _text(entry.get("label")) or "Session"
                client.view_into(model, sid, self.stop)
        self._publish(Host(self.host_id, self.label, model.sessions(), model.endpoint, machine=machine))
        return True


def inventory(client: Client | None, seconds: float = 5.0) -> tuple[list[tuple], bool]:
    """Every terminal of this computer's server: (Block, the command in its foreground, does it run on another computer). For a command
    line: it asks and waits. The command is [] when nothing runs or when it is the agent that reports there.
    (rows, were they all read). No Rex, or a server that is not running, is a complete answer: nothing."""
    if client is None or not client.can_read():
        return [], True
    end, status = time.monotonic() + seconds, client.status()
    listed = client.sessions() if status else None
    if not status or listed is None:
        return [], False
    machine, asks, whole = _text(status.get("host_id")), [], True
    for s in _objects(listed.get("sessions")):
        view = client.view(s.get("session_id")) if time.monotonic() < end else None
        whole = whole and view is not None
        asks += [(s, w, b) for w in _objects((view or {}).get("windows")) for layer in _objects(w.get("layers"))
                 for b in _objects(layer.get("blocks")) if b.get("creator_name") == _TERMINAL]

    def ask(what):
        s, window, b = what
        at = "block", "call", "-s", s["session_id"], "-b", str(b.get("block_id"))
        got = client.json(*at, "process") if time.monotonic() < end else None
        status = client.json(*at, "program_status") if got is not None else None
        if got is None or status is None:
            return None
        runs = None if got.get("last_exit") else _dict(got.get("foreground")) or _dict(got.get("child"))
        records = tuple((_ACTIVITY[r["state"]], _text(r.get("effective_app")) or _text(r.get("app")), _pid(r)) for r in _objects(status.get("records")) if r.get("state") in _ACTIVITY)
        folder = _text(str((runs or {}).get("cwd") or "").rstrip("/").rsplit("/", 1)[-1])
        where, reports = _text(b.get("host_id")), (runs or {}).get("pid") in {pid for _state, _app, pid in records if pid}
        return (Block(b["block_id"], _text(window.get("window_id")), _text(s.get("label")) or "Session", folder, records, where),
                [x for key in ("name", "script") if runs and not reports and (x := _text(runs.get(key)))], bool(machine and where and where != machine))
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as pool:
        rows = list(pool.map(ask, asks))
    return [r for r in rows if r is not None], whole and None not in rows


class Feed:
    """Discover hosts off the UI thread and own their followers until closed."""

    window_rows = block_rows = True

    def __init__(self, notify=lambda: None):
        self.notify = notify
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.lock = threading.Lock()
        self.followers: tuple[Follower, ...] = ()
        self.local: Follower | None = None
        self.local_online = False
        self.thread = threading.Thread(target=self._discover, daemon=True)
        self.thread.start()

    def close(self) -> None:
        with self.lock:
            self.stop.set()
            self.wake.set()
            for follower in (self.local, *self.followers):
                if follower is not None:
                    follower.close()

    def hosts(self) -> tuple[Host, ...]:
        return tuple(host for follower in (self.local, *self.followers)
                     if follower is not None and (host := follower.host) is not None)

    def _local_changed(self) -> None:
        online = self.local is None or self.local.host is not None
        if online != self.local_online:
            self.local_online = online
            self.wake.set()
        self.notify()

    def _discover(self) -> None:
        workers = {}
        try:
            while not self.stop.is_set():
                client = Client.discover()
                if client is not None:
                    with self.lock:
                        if self.stop.is_set():
                            return
                        if self.local is None:
                            self.local = Follower(client, "local", socket.gethostname(), self._local_changed)
                    hosts = client.hosts() if self.local.host is not None else []
                    with self.lock:
                        if self.stop.is_set():
                            return
                        wanted = set(hosts)
                        for key in workers.keys() - wanted:
                            workers.pop(key).close()
                        for key in hosts:
                            hid, label, addresses = key
                            if key not in workers:
                                workers[key] = Follower(client, hid, label, self.notify, addresses)
                        followers = tuple(workers[key] for key in hosts)
                        changed = followers != self.followers
                        self.followers = followers
                    if changed:
                        self.notify()
                self.wake.wait(_RETRY)
                self.wake.clear()
        finally:
            self.close()
