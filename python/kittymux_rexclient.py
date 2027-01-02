"""Level 3 local Rex GUI client for kirX: full session workspace sync, server-backed tabs/splits/undo-close, theme sync, and local setup."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import socket
import struct
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

from kittymux_files import read_json
import kittymux_kept
import kittymux_layout
import kittymux_rex
import kittymux_rexattach as RA
import kittymux_switches

VAR_SESSION = "kittymux_rex_session"
VAR_WINDOW = "kittymux_rex_window"
VAR_BLOCK = "kittymux_rex_block"
VAR_SERVER = "kittymux_rex_server"
VAR_AGENT = "kittymux_rex_agent"

INSTALL_URL = "https://www.superlogical.com/rex/docs/installation"
SHELL_FLAVOR = "com.superlogical.terminal.shell"
UNDO_TTL_S = 60.0


@dataclass(frozen=True)
class PanePlan:
    block_id: str
    label: str
    anchor_block_id: str | None = None
    location: str = "tab"       # "tab" | "vsplit" | "hsplit" | "float"
    bias: int = 50
    reuse_kitty_id: int | None = None
    focused: bool = False


@dataclass(frozen=True)
class WindowPlan:
    window_id: str
    label: str
    panes: tuple[PanePlan, ...] = ()
    zoomed_block_id: str | None = None
    focused_block_id: str | None = None
    active: bool = False


@dataclass(frozen=True)
class WorkspacePlan:
    session_id: str
    label: str
    windows: tuple[WindowPlan, ...] = ()
    active_window_id: str | None = None


def _shell_layout(cwd: str = "", *, command: list[str] | tuple[str, ...] | None = None,
                  theme: dict | None = None, interactive: bool = False,
                  env: dict | None = None) -> dict:
    opts: dict = {}
    if cwd:
        opts["cwd"] = cwd
    if command:
        opts["command"] = [str(a) for a in command]
        if interactive:
            opts["interactive"] = True
    if theme:
        opts["theme"] = dict(theme)
    if env:
        opts["env"] = dict(env)
    block: dict = {"flavor": SHELL_FLAVOR}
    if opts:
        block["options"] = opts
    return {"block": block}


def active_theme_args(state_dir: str | None = None) -> dict:
    """Return `terminal.set_theme` args for the active kirX theme, or {} if none is set."""
    try:
        import kittymux_themes
        cur = kittymux_themes.current_name(state_dir or kittymux_layout.state_dir())
        th = kittymux_themes.find_theme(cur) if cur else None
        return build_theme_args(th.colors, th.polarity) if th is not None else {}
    except Exception:
        return {}


def parse_pwd(raw: str) -> str:
    """Normalize a Rex `terminal.pwd` value (plain path or `file://` OSC 7 URL) into a local path."""
    if not isinstance(raw, str) or not raw.strip():
        return ""
    s = raw
    if s.startswith("file://"):
        parsed = urlsplit(s)
        s = unquote(parsed.path)
    return s


def query_block_pwd(ctrl: RA.RexControl, session_id: str, block_id: str) -> str:
    """Rex requires attachment. A rejected request must not become the viewer's cwd."""
    ctrl.call("session.attach", {"session_id": session_id})
    args = {"session_id": session_id, "block_id": block_id, "args": {}}
    pwd = parse_pwd(ctrl.call(f"{RA.TERMINAL_CREATOR}.pwd", args).get("pwd"))
    if not pwd:  # No OSC 7 from this shell. Ask the server about its running process.
        process = ctrl.call(f"{RA.TERMINAL_CREATOR}.process", args)
        pwd = parse_pwd((process.get("foreground") or {}).get("cwd") or (process.get("child") or {}).get("cwd"))
    if not os.path.isabs(pwd) or "\0" in pwd:
        raise RA.ProtocolError("Rex could not determine this pane's folder.")
    return pwd


def is_local_rex_ready(server: str | None = None) -> bool:
    """Fast, zero-autostart check whether the local rex-server Unix socket is present."""
    if os.environ.get("KITTYMUX_REX") == "0":
        return False
    sock = server or RA.default_socket()
    if sock.startswith("unix://"):
        sock = sock[7:]
    if "://" in sock:
        return False
    try:
        return stat.S_ISSOCK(os.stat(sock).st_mode)
    except OSError:
        return False


def _block_labels(window: dict) -> dict[str, str]:
    labels: dict[str, str] = {}
    for layer in window.get("layers") or []:
        if not isinstance(layer, dict):
            continue
        for b in layer.get("blocks") or []:
            if isinstance(b, dict) and isinstance(b.get("block_id"), str):
                labels[b["block_id"]] = str(b.get("label") or "Rex").strip() or "Rex"
    return labels


def _terminal_block_ids(window: dict) -> set[str]:
    out: set[str] = set()
    for layer in window.get("layers") or []:
        if not isinstance(layer, dict):
            continue
        for b in layer.get("blocks") or []:
            if isinstance(b, dict) and b.get("creator_name") == RA.TERMINAL_CREATOR and isinstance(b.get("block_id"), str):
                out.add(b["block_id"])
    return out


def _walk_layout(node: dict | None, terminals: set[str], labels: dict[str, str],
                 existing: dict[str, int], focused_bid: str | None,
                 out: list[PanePlan]) -> str | None:
    """Flatten a Rex split tree into kitty launch steps. Returns the first leaf block_id in this subtree."""
    if not isinstance(node, dict):
        return None
    bid = node.get("block_id")
    if isinstance(bid, str):
        if bid not in terminals:
            return None
        out.append(PanePlan(
            block_id=bid,
            label=labels.get(bid, "Rex"),
            location="tab" if not out else "vsplit",
            reuse_kitty_id=existing.get(bid),
            focused=(bid == focused_bid),
        ))
        return bid
    sp = node.get("split")
    if not isinstance(sp, dict):
        return None
    first_before = _walk_layout(sp.get("before"), terminals, labels, existing, focused_bid, out)
    before_len = len(out)
    first_after = _walk_layout(sp.get("after"), terminals, labels, existing, focused_bid, out)
    if first_before and first_after and len(out) > before_len:
        direction = sp.get("direction")
        loc = "hsplit" if direction == "vertical" else "vsplit"
        raw_ratio = sp.get("ratio", 0.5)
        try:
            ratio = float(raw_ratio)
        except (TypeError, ValueError):
            ratio = 0.5
        bias = max(10, min(90, round((1.0 - ratio) * 100)))
        step = out[before_len]
        out[before_len] = PanePlan(
            block_id=step.block_id,
            label=step.label,
            anchor_block_id=first_before,
            location=loc,
            bias=bias,
            reuse_kitty_id=step.reuse_kitty_id,
            focused=step.focused,
        )
    return first_before or first_after


def plan_workspace(view: dict, existing_blocks: dict[str, int] | None = None) -> WorkspacePlan:
    """Turn a Rex `session.view` payload into an ordered, idempotent kitty tab/split materialization plan."""
    existing = dict(existing_blocks or {})
    sid = str(view.get("session_id") or "")
    slabel = str(view.get("label") or "Rex").strip() or "Rex"
    active_wid = view.get("active_window_id")
    win_plans: list[WindowPlan] = []
    for w in view.get("windows") or []:
        if not isinstance(w, dict) or not isinstance(w.get("window_id"), str):
            continue
        wid = w["window_id"]
        wlabel = str(w.get("label") or "Window").strip() or "Window"
        focused_bid = w.get("focused_block_id")
        zoomed_bid = w.get("zoomed_block_id") or w.get("tiled_zoomed_block_id")
        terminals = _terminal_block_ids(w)
        labels = _block_labels(w)
        panes: list[PanePlan] = []
        layers = [l for l in (w.get("layers") or []) if isinstance(l, dict)]
        tiled = next((l for l in layers if l.get("kind") == "tiled"), None)
        if tiled is not None:
            if isinstance(tiled.get("layout"), dict):
                _walk_layout(tiled["layout"], terminals, labels, existing, focused_bid, panes)
            else:
                for b in tiled.get("blocks") or []:
                    if isinstance(b, dict) and b.get("block_id") in terminals:
                        bid = b["block_id"]
                        anchor = panes[-1].block_id if panes else None
                        panes.append(PanePlan(
                            block_id=bid,
                            label=labels.get(bid, "Rex"),
                            anchor_block_id=anchor,
                            location="tab" if not panes else "vsplit",
                            reuse_kitty_id=existing.get(bid),
                            focused=(bid == focused_bid),
                        ))
        # Non-minimized floating layers also materialize as panes if not yet attached.
        for fl in layers:
            if fl.get("kind") == "tiled" or fl.get("state") == "minimized":
                continue
            for b in fl.get("blocks") or []:
                if isinstance(b, dict) and b.get("block_id") in terminals:
                    bid = b["block_id"]
                    if any(p.block_id == bid for p in panes):
                        continue
                    panes.append(PanePlan(
                        block_id=bid,
                        label=labels.get(bid, "Rex"),
                        location="float",
                        reuse_kitty_id=existing.get(bid),
                        focused=(bid == focused_bid),
                    ))
        if panes:
            win_plans.append(WindowPlan(
                window_id=wid,
                label=wlabel,
                panes=tuple(panes),
                zoomed_block_id=zoomed_bid if isinstance(zoomed_bid, str) else None,
                focused_block_id=focused_bid if isinstance(focused_bid, str) else None,
                active=(wid == active_wid),
            ))
    return WorkspacePlan(
        session_id=sid,
        label=slabel,
        windows=tuple(win_plans),
        active_window_id=active_wid if isinstance(active_wid, str) else None,
    )


def _tokens_path(state_dir: str | None = None) -> Path:
    return Path(state_dir or kittymux_layout.state_dir()) / "rex-tokens.json"


def _read_tokens(state_dir: str | None = None) -> dict:
    try:
        data = json.loads(_tokens_path(state_dir).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


@contextmanager
def _tokens_lock(state_dir: str | None = None):
    p = _tokens_path(state_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    lp = p.with_suffix(".lock")
    fd = os.open(lp, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _write_tokens(data: dict, state_dir: str | None = None) -> None:
    p = _tokens_path(state_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    os.replace(tmp, p)


def _token_key(server: str) -> str:
    return _norm_socket(server)


def _lookup_token_entry(data: dict, server: str):
    """Find the best entry matching `_token_key(server)`. When duplicate alias keys exist from older versions,
    prefer an entry carrying a live undo mark (newest `undo_ts`), else canonical key."""
    key = _token_key(server)
    matches = [(k, v) for k, v in data.items() if isinstance(k, str) and _token_key(k) == key]
    if not matches:
        return key, None
    now = time.time()

    def _rank(item):
        k, v = item
        ts = v.get("undo_ts") if isinstance(v, dict) else None
        cnt = int(v.get("undo_count", 1)) if isinstance(v, dict) and ts is not None else 0
        live = isinstance(ts, (int, float)) and cnt >= 1 and 0.0 <= now - float(ts) <= UNDO_TTL_S
        return (1 if live else 0, float(ts) if isinstance(ts, (int, float)) else -1.0, 1 if k == key else 0)

    return max(matches, key=_rank)


def _drop_aliases(data: dict, key: str) -> None:
    for k in [k for k in data if isinstance(k, str) and _token_key(k) == key]:
        data.pop(k, None)


def load_token(server: str, state_dir: str | None = None) -> str | None:
    _k, entry = _lookup_token_entry(_read_tokens(state_dir), server)
    if isinstance(entry, str) and entry:
        return entry
    if isinstance(entry, dict):
        tok = entry.get("token")
        return tok if isinstance(tok, str) and tok else None
    return None


def save_token(server: str, token: str | None, state_dir: str | None = None, *,
               undo_ts: float | None = None, from_token: str | None = None) -> None:
    if not token:
        return
    with _tokens_lock(state_dir):
        data = _read_tokens(state_dir)
        _old_key, prev = _lookup_token_entry(data, server)
        key = _token_key(server)
        prev_ts = prev.get("undo_ts") if isinstance(prev, dict) else None
        prev_cnt = int(prev.get("undo_count", 1)) if isinstance(prev, dict) and prev_ts is not None else 0
        prev_tok = prev.get("token") if isinstance(prev, dict) else (prev if isinstance(prev, str) else "")
        same_client = bool(from_token and prev_tok and from_token == prev_tok)
        if (undo_ts is None and not same_client and prev_tok and prev_tok != token
                and isinstance(prev_ts, (int, float)) and prev_cnt >= 1
                and 0.0 <= time.time() - float(prev_ts) <= UNDO_TTL_S):
            return
        _drop_aliases(data, key)
        rec: dict = {"token": token}
        if undo_ts is not None:
            rec["undo_ts"] = float(undo_ts)
            rec["undo_count"] = max(1, prev_cnt)
        elif isinstance(prev_ts, (int, float)):
            rec["undo_ts"] = float(prev_ts)
            if prev_cnt >= 1:
                rec["undo_count"] = prev_cnt
        data[key] = rec
        _write_tokens(data, state_dir)


def mark_undo_close(server: str, state_dir: str | None = None, *, now: float | None = None, count: int = 1) -> None:
    """Record `count` undoable Rex closes on `server` so Reopen Closed Pane knows how many entries remain."""
    add = max(1, int(count))
    with _tokens_lock(state_dir):
        data = _read_tokens(state_dir)
        _old_key, entry = _lookup_token_entry(data, server)
        key = _token_key(server)
        tok = entry.get("token") if isinstance(entry, dict) else (entry if isinstance(entry, str) else "")
        if not tok:
            return
        t = float(time.time() if now is None else now)
        prev_ts = entry.get("undo_ts") if isinstance(entry, dict) else None
        prev_cnt = int(entry.get("undo_count", 1)) if isinstance(entry, dict) and prev_ts is not None else 0
        carry = prev_cnt if (isinstance(prev_ts, (int, float)) and 0.0 <= t - float(prev_ts) <= UNDO_TTL_S) else 0
        _drop_aliases(data, key)
        data[key] = {"token": tok, "undo_ts": t, "undo_count": carry + add}
        _write_tokens(data, state_dir)


def clear_undo_mark(server: str, state_dir: str | None = None, *, all_entries: bool = False) -> None:
    with _tokens_lock(state_dir):
        data = _read_tokens(state_dir)
        _old_key, entry = _lookup_token_entry(data, server)
        if isinstance(entry, dict) and "undo_ts" in entry:
            key = _token_key(server)
            _drop_aliases(data, key)
            rem = 0 if all_entries else max(0, int(entry.get("undo_count", 1)) - 1)
            if rem > 0:
                data[key] = {"token": entry["token"], "undo_ts": entry["undo_ts"], "undo_count": rem}
            else:
                data[key] = {k: v for k, v in entry.items() if k not in ("undo_ts", "undo_count")}
            _write_tokens(data, state_dir)


def undo_close_available(server: str | None = None, state_dir: str | None = None, *,
                         now: float | None = None) -> bool:
    """True when at least one undoable Rex close happened on `server` within Rex's 60s reconnect window."""
    srv = server or RA.default_socket()
    _k, entry = _lookup_token_entry(_read_tokens(state_dir), srv)
    if not isinstance(entry, dict):
        return False
    tok = entry.get("token")
    ts = entry.get("undo_ts")
    cnt = int(entry.get("undo_count", 1)) if ts is not None else 0
    if not isinstance(tok, str) or not tok or not isinstance(ts, (int, float)) or cnt < 1:
        return False
    t = time.time() if now is None else now
    return 0.0 <= (t - float(ts)) <= UNDO_TTL_S


def connect_client(server: str | None = None, *, state_dir: str | None = None,
                   use_token: bool = False) -> tuple[RA.RexControl, str]:
    srv = server or RA.default_socket()
    ep = RA.Endpoint.parse(srv)
    tok = load_token(srv, state_dir) if use_token else None
    ctrl = RA.RexControl(ep, reconnect_token=tok)
    if use_token and ctrl.token:
        save_token(srv, ctrl.token, state_dir, from_token=tok)
    return ctrl, srv


def resolve_target_ids(endpoint: RA.Endpoint, query: str) -> tuple[str, str, str]:
    """Resolve a Rex session or block query into `(session_id, window_id, block_id)` for attaching with full user_vars."""
    ctrl = RA.RexControl(endpoint)
    try:
        sid, bid = RA.resolve_block(ctrl, query)
        wid = ""
        view = (ctrl.call("session.attach", {"session_id": sid}) or {}).get("view") or {}
        for w in view.get("windows") or []:
            if isinstance(w, dict) and bid in _terminal_block_ids(w):
                wid = str(w.get("window_id") or "")
                break
        return sid, wid, bid
    finally:
        ctrl.ws.close(graceful=True)


_TLS = threading.local()


def best_effort_close_block(server: str | None, session_id: str, block_id: str, *, sock: str = "") -> None:
    """Clean up a freshly created Rex block if attaching Kitty to it definitely failed (never on an uncertain RC
    timeout, and never if `kitty @ ls` already shows the block attached)."""
    if not session_id or not block_id:
        return
    if getattr(_TLS, "last_launch_timed_out", False):
        return
    if sock:
        ls = _kitty_ls(sock)
        if not ls or block_id in kitty_rex_map(ls):
            return
    try:
        ctrl = RA.RexControl(RA.Endpoint.parse(server or RA.default_socket()))
        try:
            close_block(ctrl, session_id, block_id, undoable=False)
        finally:
            ctrl.ws.close(graceful=True)
    except Exception:
        pass


def resolve_or_create_session(ctrl: RA.RexControl, query: str | None = None, *,
                              create: bool = False, label: str = "", cwd: str = "",
                              command: list[str] | tuple[str, ...] | None = None,
                              theme: dict | None = None, interactive: bool = False) -> tuple[str, dict]:
    """Attach to an existing Rex session by name/ID (or first session), or create a new persistent session."""
    if create:
        payload: dict = {"initial_windows": [{"layout": _shell_layout(cwd, command=command, theme=theme, interactive=interactive)}]}
        if label:
            payload["label"] = label
        created = ctrl.call("session.create", dict(payload, idempotency_key=str(uuid.uuid4())))
        sid = created["session_id"]
        attached = ctrl.call("session.attach", {"session_id": sid})
        return sid, attached["view"]

    sessions = ctrl.call("session.list", {}).get("sessions") or []
    if query:
        matches = [s for s in sessions if RA.match_id(s, "session_id", query)]
        if len(matches) > 1:
            raise RA.ProtocolError("Rex session name is ambiguous; use the full session ID.")
        if not matches:
            raise RA.ProtocolError(f"No Rex session matches {query!r}.")
        sid = matches[0]["session_id"]
    elif sessions:
        sid = sessions[0]["session_id"]
    else:
        payload = {"initial_windows": [{"layout": _shell_layout(cwd, command=command, theme=theme, interactive=interactive)}]}
        if label:
            payload["label"] = label
        created = ctrl.call("session.create", dict(payload, idempotency_key=str(uuid.uuid4())))
        sid = created["session_id"]
    attached = ctrl.call("session.attach", {"session_id": sid})
    return sid, attached["view"]


def create_window(ctrl: RA.RexControl, session_id: str, *, label: str = "", cwd: str = "",
                  command: list[str] | tuple[str, ...] | None = None,
                  theme: dict | None = None, interactive: bool = False) -> tuple[str, str]:
    ctrl.call("session.attach", {"session_id": session_id})
    payload: dict = {
        "session_id": session_id,
        "layout": _shell_layout(cwd, command=command, theme=theme, interactive=interactive),
        "focus": True,
    }
    if label:
        payload["window_label"] = label
    res = ctrl.call("session.new_window", dict(payload, idempotency_key=str(uuid.uuid4())))
    wid = str(res["window_id"])
    bids = [b for b in (res.get("block_ids") or []) if isinstance(b, str)]
    if not bids:
        raise RA.ProtocolError("Rex created a window without a terminal block.")
    return wid, bids[0]


def create_split(ctrl: RA.RexControl, session_id: str, anchor_block_id: str | None = None, *,
                 direction: str = "horizontal", side: str = "after", ratio: float = 0.5,
                 cwd: str = "", command: list[str] | tuple[str, ...] | None = None,
                 theme: dict | None = None, interactive: bool = False) -> str:
    if direction not in ("horizontal", "vertical"):
        raise ValueError("direction must be horizontal or vertical")
    ctrl.call("session.attach", {"session_id": session_id})
    payload: dict = {
        "session_id": session_id,
        "direction": direction,
        "side": side,
        "ratio": ratio,
        "layout": _shell_layout(cwd, command=command, theme=theme, interactive=interactive),
    }
    if anchor_block_id:
        payload["anchor_id"] = anchor_block_id
    res = ctrl.call("session.new_split", dict(payload, idempotency_key=str(uuid.uuid4())))
    bids = [b for b in (res.get("block_ids") or []) if isinstance(b, str)]
    if not bids:
        raise RA.ProtocolError("Rex created a split without a terminal block.")
    return bids[0]


def _idle_local_shell(ctrl: RA.RexControl, pid: int, name: str) -> bool:
    """Foreground == shell alone misses background jobs. Only trust a direct child
    of this Unix peer, sleeping with no children and no script or command args."""
    sock = ctrl.ws.sock
    if sock.family != socket.AF_UNIX or not hasattr(socket, "SO_PEERCRED"):
        return False
    peer, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    proc = Path("/proc") / str(pid)
    argv = proc.joinpath("cmdline").read_bytes().rstrip(b"\0").split(b"\0")
    if uid != os.getuid() or len(argv) != 1 or os.path.basename(os.fsdecode(argv[0])).lstrip("-") != name:
        return False
    fields = proc.joinpath("stat").read_text().rsplit(")", 1)[-1].split()
    return (fields[:2] == ["S", str(peer)]
            and not proc.joinpath("task", str(pid), "children").read_text().strip())


def close_idle_shell(ctrl: RA.RexControl, sid: str, bid: str) -> bool:
    """Called only for a view at a shell prompt. Missing evidence preserves the block."""
    ctrl.call("session.attach", {"session_id": sid})
    target = {"session_id": sid, "block_id": bid}
    args = {**target, "args": {}}
    if ctrl.call(f"{RA.TERMINAL_CREATOR}.program_status", args).get("records") != []:
        return False
    process = ctrl.call(f"{RA.TERMINAL_CREATOR}.process", args)
    child, foreground = process.get("child") or {}, process.get("foreground") or {}
    pid, name = child.get("pid"), child.get("name")
    if (type(pid) is not int or pid <= 0 or pid != foreground.get("pid") or process.get("last_exit")
            or name not in ("bash", "zsh", "fish", "sh", "dash", "ksh")
            or not _idle_local_shell(ctrl, pid, name)):
        return False
    ctrl.call("block.close", {**target, **ctrl.undoable(UNDO_TTL_S)})
    return True


def close_block(ctrl: RA.RexControl, session_id: str, block_id: str, *, undoable: bool = True) -> dict:
    ctrl.call("session.attach", {"session_id": session_id})
    return ctrl.call("block.close", {"session_id": session_id, "block_id": block_id, **(ctrl.undoable(UNDO_TTL_S) if undoable else {})})


def undo_close(ctrl: RA.RexControl) -> dict:
    return ctrl.call("client.undo_close", {})


def rename_window(ctrl: RA.RexControl, session_id: str, window_id: str, label: str) -> dict:
    ctrl.call("session.attach", {"session_id": session_id})
    return ctrl.call("session.set_window_label", {"session_id": session_id, "window_id": window_id, "label": label})


def rename_session(ctrl: RA.RexControl, session_id: str, label: str) -> dict:
    ctrl.call("session.attach", {"session_id": session_id})
    return ctrl.call("session.set_label", {"session_id": session_id, "label": label})


def zoom_block(ctrl: RA.RexControl, session_id: str, block_id: str, zoom: bool | None = None) -> dict:
    ctrl.call("session.attach", {"session_id": session_id})
    payload: dict = {"session_id": session_id, "block_id": block_id}
    if zoom is not None:
        payload["zoom"] = bool(zoom)
    return ctrl.call("session.zoom_block", payload)


def float_block(ctrl: RA.RexControl, session_id: str, block_id: str,
                bounds: tuple[float, float, float, float] = (0.15, 0.12, 0.70, 0.76)) -> dict:
    ctrl.call("session.attach", {"session_id": session_id})
    return ctrl.call("session.float_block", {"session_id": session_id, "block_id": block_id, "bounds": list(bounds)})


def build_theme_args(colors: dict[str, str], polarity: str = "") -> dict:
    """Convert kitty color dict (`foreground`, `background`, `cursor`, `color0`..`color15`) into `terminal.set_theme` args."""
    args: dict = {}
    for k in ("foreground", "background", "cursor"):
        val = colors.get(k)
        if isinstance(val, str) and val.startswith("#") and len(val) == 7:
            args[k] = val
    palette = []
    for idx in range(256):
        val = colors.get(f"color{idx}")
        if isinstance(val, str) and val.startswith("#") and len(val) == 7:
            palette.append(f"{idx}={val}")
    if palette:
        args["palette"] = palette
    if polarity in ("light", "dark"):
        args["scheme"] = polarity
    return args


def sync_theme_to_session(endpoint: RA.Endpoint, session_id: str, colors: dict[str, str], polarity: str = "") -> int:
    """Push kitty's active theme colors to all terminal blocks in a Rex session. Returns number of blocks updated."""
    args = build_theme_args(colors, polarity)
    if not args:
        return 0
    ctrl = RA.RexControl(endpoint)
    updated = 0
    try:
        attached = ctrl.call("session.attach", {"session_id": session_id})
        view = attached.get("view") or {}
        for w in view.get("windows") or []:
            for bid in _terminal_block_ids(w):
                ctrl.call(f"{RA.TERMINAL_CREATOR}.set_theme", {
                    "session_id": session_id,
                    "block_id": bid,
                    "args": args,
                })
                updated += 1
    finally:
        ctrl.ws.close(graceful=True)
    return updated


def kitty_rex_map(ls_data: list[dict]) -> dict[str, int]:
    """Extract `{rex_block_id: kitty_window_id}` from `kitty @ ls` JSON."""
    out: dict[str, int] = {}
    for os_win in ls_data or []:
        for tab in os_win.get("tabs") or []:
            for win in tab.get("windows") or []:
                uv = win.get("user_vars") or {}
                bid = uv.get(VAR_BLOCK)
                wid = win.get("id")
                if isinstance(bid, str) and bid and isinstance(wid, int):
                    out[bid] = wid
    return out


def current_pane_rex_context(ls_data: list[dict], kitty_window_id: int) -> dict[str, str]:
    """Read the Rex session/window/block/server user_vars of a specific kitty window."""
    for os_win in ls_data or []:
        for tab in os_win.get("tabs") or []:
            for win in tab.get("windows") or []:
                if win.get("id") == kitty_window_id:
                    uv = win.get("user_vars") or {}
                    return {
                        "session_id": str(uv.get(VAR_SESSION) or ""),
                        "window_id": str(uv.get(VAR_WINDOW) or ""),
                        "block_id": str(uv.get(VAR_BLOCK) or ""),
                        "server": str(uv.get(VAR_SERVER) or ""),
                    }
    return {"session_id": "", "window_id": "", "block_id": "", "server": ""}


def running_server(ls_data: list, pane: str) -> str:
    ctx = current_pane_rex_context(ls_data, int(pane)) if pane.isdecimal() else {}
    return ctx.get("server") or os.environ.get("KITTYMUX_REX_ENDPOINT") or RA.default_socket()


def _process_age(ctrl, child: dict, foreground: dict) -> int | None:
    """Rex 30 has no start time. Read Linux ticks only for a verified local child."""
    try:
        pid, fg = child.get("pid"), foreground.get("pid")
        if type(pid) is not int or type(fg) is not int or min(pid, fg) <= 0:
            return None
        sock = ctrl.ws.sock
        if sock.family != socket.AF_UNIX or not hasattr(socket, "SO_PEERCRED"):
            return None
        peer, _, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        root = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        task = Path(f"/proc/{fg}/stat").read_text().rsplit(")", 1)[1].split()
        if int(root[1]) == peer and task[3] == root[3]:
            return max(0, int(time.clock_gettime(time.CLOCK_BOOTTIME) - int(task[19]) / os.sysconf("SC_CLK_TCK")))
    except (OSError, ValueError, IndexError, AttributeError):
        pass
    return None


def running(server: str, ls_data: list, *, for_projects: bool = False) -> list[dict]:
    """Terminal blocks without a view in this kitty, including minimized panes."""
    import kittymux_journal as journal
    import kittymux_place

    def label(value, fallback="unknown"):
        text = kittymux_place.clean(value) if isinstance(value, str) else ""
        return journal.redact_argv([text or fallback])[0][:120]

    rows = []
    ctrl = RA.RexControl(RA.Endpoint.parse(server))
    try:
        for session in ctrl.call("session.list", {}).get("sessions") or []:
            sid = session["session_id"]
            visible = {*_local_kitty_rex_map(ls_data, server, sid), *("block:" + b for b in kittymux_kept.shown())}
            ctrl.call("session.attach", {"session_id": sid})
            for block in ctrl.call("session.list_blocks", {"session_id": sid}).get("blocks") or []:
                bid = block["block_id"]
                if block.get("creator_name") != RA.TERMINAL_CREATOR or bid in visible:
                    continue
                args = {"session_id": sid, "block_id": bid, "args": {}}
                try:
                    proc = ctrl.call(f"{RA.TERMINAL_CREATOR}.process", args)
                except RA.ProtocolError:
                    proc = {}
                if proc.get("last_exit") and not proc.get("child"):
                    continue
                child = proc.get("child") or {}
                fg = proc.get("foreground") or {}
                try:
                    records = ctrl.call(f"{RA.TERMINAL_CREATOR}.program_status", args).get("records")
                except RA.ProtocolError:
                    records = None
                states = {r.get("state") for r in records or [] if isinstance(r, dict)}
                state = next((s for s in ("blocked", "error", "working", "done", "idle") if s in states),
                             "running" if fg and records is not None else "unknown")
                # Internal project identity needs the actual path and proof of a live child.
                if for_projects and not child.get("pid"):
                    continue
                age = _process_age(ctrl, child, fg)
                rows.append(dict(session_id=sid, window_id=block.get("window_id") or "", block_id=bid,
                                 name=label(session.get("label"), "Rex"), folder=label(fg.get("cwd") or child.get("cwd")),
                                 program=label(fg.get("name") or child.get("name")), elapsed_seconds=age,
                                 age=journal.human_span(age) if age is not None else "unknown",
                                 state="waiting" if state == "blocked" else state))
                if for_projects:
                    rows[-1]["folder"] = fg.get("cwd") or child.get("cwd") or ""
    finally:
        ctrl.ws.close(graceful=True)
    return sorted(rows, key=lambda r: (r["state"] not in ("waiting", "error"), r["name"].casefold()))


def _kitty_rc(sock: str, *args: str, timeout: float = 6.0) -> tuple[int, str]:
    _TLS.last_rc_timed_out = False
    try:
        p = subprocess.run(["kitty", "@", "--to", sock, *args],
                           capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout.strip()
    except subprocess.TimeoutExpired:
        _TLS.last_rc_timed_out = True
        return -1, ""
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def launch_failed(sock: str, pane: str, message: str = "") -> int:
    """A background key has no stderr visible to the person who pressed it."""
    message = message or "Could not confirm the Rex launch. Check Still running before trying again."
    print(message, file=sys.stderr)
    if sock and pane.isdecimal():
        _kitty_rc(sock, "action", "--match", f"id:{pane}", "show_error Rex " + shlex.quote(message))
    return 1


def _kitty_ls(sock: str) -> list[dict]:
    rc, out = _kitty_rc(sock, "ls")
    if rc != 0 or not out:
        return []
    try:
        data = json.loads(out)
        return data if isinstance(data, list) else []
    except ValueError:
        return []


def _bookmark_path(server: str, state_dir: str | None = None) -> Path:
    # Scope by endpoint without storing connection strings or reconnect tokens.
    key = hashlib.sha256(_norm_socket(server or RA.default_socket()).encode()).hexdigest()[:24]
    return Path(state_dir or kittymux_layout.state_dir()) / f"rex-last-{key}.json"


@contextmanager
def _restore_guard(server, state_dir):
    # The watcher runs in kitty, restore in the CLI. Reject events from the entire
    # restore interval, including those still queued when the CLI releases the lock.
    path = _bookmark_path(server, state_dir).with_suffix(".restore")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            now = time.time_ns()
            os.utime(fd, ns=(now, now))
    finally:
        os.close(fd)


def remember_pane(server: str, sid: str, wid: str, bid: str, state_dir: str | None = None,
                  *, focused_ns: int | None = None) -> None:
    if not kittymux_rex.valid_target(sid, wid, bid):
        return
    path = _bookmark_path(server, state_dir)
    stamp = focused_ns if focused_ns is not None else time.time_ns()
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False)
        try:
            with tmp:
                json.dump({"session_id": sid, "window_id": wid, "block_id": bid}, tmp)
            os.utime(tmp.name, ns=(stamp, stamp))
            # Serialize the compare and rename across CLI and watcher processes.
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                if focused_ns is not None:
                    guard = path.with_suffix(".restore")
                    if guard.exists():
                        with guard.open() as lock:
                            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                            if stamp <= os.fstat(lock.fileno()).st_mtime_ns:
                                return
                if not path.exists() or path.stat().st_mtime_ns <= stamp:
                    os.replace(tmp.name, path)
            finally:
                os.close(fd)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    except (OSError, ValueError):
        pass  # An unwritable state directory must never break focus or a launch.


def launch_attached_pane(sock: str, bin_path: str, server: str, session_id: str,
                         window_id: str, block_id: str, *,
                         location: str = "tab", tab_title: str = "Rex",
                         pane_title: str = "Rex", anchor_kitty_id: int | None = None,
                         bias: int = 50, agent: str = "", restoring: bool = False) -> int | None:
    """Launch one kitty tab/split/float attached to a Rex terminal block with Rex metadata user_vars."""
    cmd, kept = ["launch"], kittymux_kept.of_block(block_id)
    if kept is not None and kept["shown"]:
        print("kirx rex: that terminal is open in another window already", file=sys.stderr)
        return None
    if restoring:
        cmd.append("--keep-focus")
    if agent:
        cmd += ["--var", f"{VAR_AGENT}={agent}"]
    if location == "tab":
        cmd += ["--type=tab", *([] if kept else [f"--tab-title={tab_title}"])]
    elif location == "float":
        cmd += ["--type=os-window", "--os-window-class=kittymux-float", f"--title={pane_title}"]
    else:
        cmd += ["--type=window", f"--location={location}", f"--bias={bias}"]
        if anchor_kitty_id is not None:
            cmd += ["--match", f"window_id:{anchor_kitty_id}", "--next-to", f"id:{anchor_kitty_id}"]
    if kept is not None:                          # one of ours comes back as the ordinary pane it was
        cmd += [f"--env={kittymux_kept.SHOW}={kittymux_kept.was(kept)}", f"--cwd={kittymux_kept.cwd(kept)}"]
    else:
        cmd += [f"--title={pane_title}", "--var", f"{VAR_SESSION}={session_id}", "--var", f"{VAR_WINDOW}={window_id}",
                "--var", f"{VAR_BLOCK}={block_id}", "--var", f"{VAR_SERVER}={server}",
                "--", str(Path(bin_path).with_name("kirx")), "rex", "attach", "-S", server, "--", block_id]
    rc, out = _kitty_rc(sock, *cmd, timeout=8.0)
    _TLS.last_launch_timed_out = bool(getattr(_TLS, "last_rc_timed_out", False))
    if rc != 0 or not out.isdecimal():
        return None
    if not restoring and kept is None:
        remember_pane(server, session_id, window_id, block_id)
    return int(out)


def open_workspace_in_kitty(sock: str, bin_path: str, server: str, view: dict, *, agent: str = "",
                            state_dir: str | None = None, restoring: bool = False) -> dict:
    """Materialize a Rex session's full window/split layout inside kitty (idempotent for already-attached blocks). A kept pane that any
    window shows stays there: one terminal is never on the screen twice."""
    ls_data = _kitty_ls(sock)
    existing = _local_kitty_rex_map(ls_data, server, view.get("session_id"))
    plan = plan_workspace(view, existing)
    block_to_kitty = dict(existing)
    elsewhere = {"block:" + b for b in kittymux_kept.shown()} - set(existing)
    opened: list[int] = []
    reused: list[int] = []
    failed: list[str] = []
    focus_kitty_id: int | None = None

    for wp in plan.windows:
        tab_first_kitty: int | None = None
        win_focus_kitty: int | None = None
        for pane in wp.panes:
            if pane.block_id in elsewhere:
                continue
            if pane.reuse_kitty_id is not None:
                kid = pane.reuse_kitty_id
                reused.append(kid)
            else:
                loc = pane.location
                anchor_kid = block_to_kitty.get(pane.anchor_block_id) if pane.anchor_block_id else tab_first_kitty
                if loc in ("vsplit", "hsplit") and anchor_kid is None:
                    loc = "tab"
                kid = launch_attached_pane(
                    sock, bin_path, server, plan.session_id, wp.window_id, pane.block_id,
                    location=loc, tab_title=wp.label, pane_title=pane.label,
                    anchor_kitty_id=anchor_kid, bias=pane.bias, agent=agent, restoring=restoring,
                )
                if kid is None:
                    failed.append(pane.block_id)
                    continue
                opened.append(kid)
            block_to_kitty[pane.block_id] = kid
            if tab_first_kitty is None and pane.location != "float":
                tab_first_kitty = kid
            if pane.focused:
                win_focus_kitty = kid
        if wp.zoomed_block_id and wp.zoomed_block_id in block_to_kitty:
            zkid = block_to_kitty[wp.zoomed_block_id]
            _kitty_rc(sock, "goto-layout", "--match", f"id:{zkid}", "stack")
        if wp.active:
            focus_kitty_id = win_focus_kitty if restoring and wp.focused_block_id else (win_focus_kitty or tab_first_kitty)

    if focus_kitty_id is not None:
        if _kitty_rc(sock, "focus-window", "--match", f"id:{focus_kitty_id}")[0] == 0:
            for wp in plan.windows:
                for pane in wp.panes:
                    if block_to_kitty.get(pane.block_id) == focus_kitty_id:
                        remember_pane(server, plan.session_id, wp.window_id, pane.block_id, state_dir)
    return {
        "session_id": plan.session_id,
        "label": plan.label,
        "opened": opened,
        "reused": reused,
        "failed": failed,
        "focused": focus_kitty_id,
    }


def local_status(server: str | None = None) -> dict:
    """Read-only (`REX_AUTOSTART=0`) status of the local Rex personal server & persistence services."""
    binary = shutil.which("rex") or ""
    sock = server or RA.default_socket()
    sock_exists = False
    try:
        sock_exists = stat.S_ISSOCK(os.stat(sock).st_mode)
    except OSError:
        sock_exists = False
    summary = kittymux_rex.server_summary() if binary else kittymux_rex.ServerSummary("Not installed")
    sessions_count = 0
    if summary.state == "Running":
        c = kittymux_rex.Client.discover()
        if c:
            ls = c.sessions()
            sessions_count = len((ls or {}).get("sessions") or [])
    systemd_state = "unavailable"
    linger = "unknown"
    if systemctl := shutil.which("systemctl"):
        try:
            for unit in ("rex.socket", "rex.service"):
                r = subprocess.run([systemctl, "--user", "is-enabled", unit],
                                   capture_output=True, text=True, timeout=2)
                val = (r.stdout or r.stderr).strip()
                if r.returncode == 0 or val == "enabled":
                    systemd_state = f"enabled ({unit})"
                    break
                if val:
                    systemd_state = val
        except (OSError, subprocess.SubprocessError):
            pass
    if loginctl := shutil.which("loginctl"):
        try:
            user = os.environ.get("USER") or str(os.getuid())
            r = subprocess.run([loginctl, "show-user", user, "-p", "Linger", "--value"],
                               capture_output=True, text=True, timeout=2)
            if r.returncode == 0 and r.stdout.strip():
                linger = r.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return {
        "installed": bool(binary),
        "binary": binary,
        "socket": sock,
        "socket_exists": sock_exists,
        "state": summary.state,
        "uptime": summary.uptime(),
        "sessions": sessions_count,
        "systemd_unit": systemd_state,
        "linger": linger,
        "install_url": INSTALL_URL,
    }


def run_setup(*, start: bool = False, install_service: bool = False,
              enable_linger: bool = False, setup_skills: bool = False) -> tuple[int, list[str]]:
    """Explicit user-triggered local personal server setup (never touches Tailscale or remote hosts)."""
    binary = shutil.which("rex")
    if not binary:
        return 1, [
            "rex binary not found on PATH.",
            f"Install Rex (personal server for Linux): {INSTALL_URL}",
        ]
    log: list[str] = []
    if install_service:
        p = subprocess.run([binary, "server", "install"], capture_output=True, text=True, timeout=15)
        if p.returncode != 0:
            return 1, [f"rex server install failed: {(p.stderr or p.stdout).strip()}"]
        log.append("installed rex systemd user service")
    if start:
        p = subprocess.run([binary, "server", "start"], capture_output=True, text=True, timeout=15)
        if p.returncode != 0:
            return 1, [f"rex server start failed: {(p.stderr or p.stdout).strip()}"]
        log.append("started local rex server")
    if enable_linger:
        loginctl = shutil.which("loginctl")
        if not loginctl:
            log.append("loginctl not found; skipped linger")
        else:
            p = subprocess.run([loginctl, "enable-linger"], capture_output=True, text=True, timeout=10)
            if p.returncode != 0:
                return 1, [f"loginctl enable-linger failed: {(p.stderr or p.stdout).strip()}"]
            log.append("enabled systemd linger for current user")
    if setup_skills:
        p = subprocess.run([binary, "skill", "setup"], capture_output=True, text=True, timeout=15)
        if p.returncode != 0:
            return 1, [f"rex skill setup failed: {(p.stderr or p.stdout).strip()}"]
        log.append("configured Rex agent skills (OSC 7501 / 7577 resume)")
    if not log:
        st = local_status()
        log.append(f"rex: {st['state']} (socket: {st['socket']}, systemd: {st['systemd_unit']}, linger: {st['linger']})")
        log.append("pass --start, --install-service, --linger, and/or --skills to apply local setup")
    return 0, log


def restore_workspaces(sock: str, bin_path: str, server: str | None = None, *,
                       all_sessions: bool = False, state_dir: str | None = None) -> dict:
    """Reattach live Rex workspaces into `sock` (idempotent; skips already-attached blocks; serialized per Kitty socket)."""
    srv = server or RA.default_socket()
    if not server and not is_local_rex_ready(srv):
        return {"restored": [], "opened": 0, "reused": 0, "failed": 0, "sessions": 0, "skipped": "server unavailable"}
    sdir = Path(state_dir or kittymux_layout.state_dir())
    sdir.mkdir(parents=True, exist_ok=True)
    lock_path = sdir / f"rex-restore-{hashlib.sha1(sock.encode()).hexdigest()[:12]}.lock"
    lfd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(lfd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"restored": [], "opened": 0, "reused": 0, "failed": 0, "sessions": 0, "skipped": "restore already running"}
        ctrl, srv = connect_client(srv)
        views: list[dict] = []
        try:
            sessions = ctrl.call("session.list", {}).get("sessions") or []
            chosen = sessions
            bookmark = None
            missing = {"restored": [], "opened": 0, "reused": 0, "failed": 0, "sessions": 0,
                       "skipped": "Last pane unavailable. Open kirx palette to choose a Rex session."}
            if not all_sessions:
                path = _bookmark_path(srv, state_dir)
                if path.exists():
                    bookmark = read_json(path, {}, limit=512)
                    sid, wid, bid = (bookmark.get(k) for k in ("session_id", "window_id", "block_id"))
                    if not kittymux_rex.valid_target(sid, wid, bid):
                        return missing
                    chosen = [s for s in sessions if s.get("session_id") == sid]
                    if not chosen:
                        return missing
                elif len(sessions) > 1:
                    return dict(missing, skipped="No recent pane. Open kirx palette to choose a Rex session.")
            for s in chosen:
                sid = s.get("session_id")
                if isinstance(sid, str) and sid:
                    att = ctrl.call("session.attach", {"session_id": sid})
                    view = att.get("view") or {}
                    if bookmark:
                        window = next((w for w in view.get("windows", []) if w.get("window_id") == wid), None)
                        if (view.get("session_id") != sid or not window or bid not in _terminal_block_ids(window)):
                            return missing
                        view["active_window_id"] = wid
                        window["focused_block_id"] = bid
                    if view:
                        views.append(view)
        finally:
            ctrl.ws.close(graceful=True)
        restored: list[dict] = []
        opened_total = 0
        reused_total = 0
        with _restore_guard(srv, state_dir):
            for view in views:
                res = open_workspace_in_kitty(sock, bin_path, srv, view, state_dir=state_dir, restoring=True)
                restored.append(res)
                opened_total += len(res["opened"])
                reused_total += len(res["reused"])
        return {
            "restored": restored,
            "opened": opened_total,
            "reused": reused_total,
            "failed": sum(len(r["failed"]) for r in restored),
            "sessions": len(views),
        }
    finally:
        try:
            fcntl.flock(lfd, fcntl.LOCK_UN)
        finally:
            os.close(lfd)


def live_block_ids(server: str | None = None) -> set[str] | None:
    """Return all live terminal block IDs on `server`, or None if the server cannot be reached (read-only)."""
    srv = server or RA.default_socket()
    if not server and not is_local_rex_ready(srv):
        return None
    try:
        ctrl = RA.RexControl(RA.Endpoint.parse(srv))
    except (OSError, ValueError, RA.ProtocolError):
        return None
    ids: set[str] = set()
    try:
        for s in ctrl.call("session.list", {}).get("sessions") or []:
            sid = s.get("session_id")
            if not isinstance(sid, str) or not sid:
                continue
            view = (ctrl.call("session.attach", {"session_id": sid}) or {}).get("view") or {}
            for w in view.get("windows") or []:
                if isinstance(w, dict):
                    ids |= _terminal_block_ids(w)
    except (OSError, ValueError, RA.ProtocolError):
        return None
    finally:
        ctrl.ws.close(graceful=True)
    return ids


def viewer_executable(proc, argv0):
    """An upgrade unlinks the old image. Trust the kernel path only for our two launchers."""
    root = Path(__file__).resolve().parents[1] / "native"
    native = {str(root / d / "target/release/kirx-rex-attach") for d in ("", "rex-attach")}  # also pre-workspace panes
    if argv0 not in native and not re.fullmatch(r"python3(\.\d+)?", os.path.basename(os.path.realpath(argv0))):
        return False
    actual = os.readlink(proc / "exe")
    if actual.endswith(" (deleted)"):
        return actual == os.path.realpath(argv0) + " (deleted)"
    return os.path.samefile(proc / "exe", argv0)


def attach_child(w):
    """Match the attach launch, its executable and the whole foreground process group."""
    uv = w.get("user_vars") or {}
    srv, block = uv.get(VAR_SERVER), uv.get(VAR_BLOCK)
    if not srv or not block:
        return False
    cmd = w.get("cmdline") or []
    if len(cmd) != 8 or cmd[2:] != ["rex", "attach", "-S", srv, "--", block]:
        return False
    if os.path.realpath(cmd[1]) != str(Path(__file__).resolve().parents[1] / "bin" / "kittymux"):
        return False
    try:
        pid = w["pid"]
        if {p["pid"] for p in w["foreground_processes"]} != {pid}:
            return False
        proc = Path("/proc", str(pid))
        if (proc / "cmdline").read_bytes().split(b"\0")[:-1] != [os.fsencode(t) for t in cmd]:
            return False
        if not viewer_executable(proc, cmd[0]):
            return False
    except (OSError, KeyError):
        return False
    return True


def _norm_socket(raw: str) -> str:
    s = (raw or "").strip()
    if s.startswith("unix://"):
        return s[7:]
    if s.startswith("unix:"):
        return s[5:]
    return s


def _local_kitty_rex_map(ls_data: list[dict], local_socket: str, session_id: str | None = None) -> dict[str, int]:
    """Extract `{rex_block_id: kitty_window_id}` for panes belonging to `local_socket` (excluding remote Rex panes)."""
    want = _norm_socket(local_socket)
    out: dict[str, int] = {}
    for os_win in ls_data or []:
        for tab in os_win.get("tabs") or []:
            for win in tab.get("windows") or []:
                uv = win.get("user_vars") or {}
                bid = uv.get(VAR_BLOCK)
                wid = win.get("id")
                if not isinstance(bid, str) or not bid or not isinstance(wid, int):
                    continue
                pane_srv = _norm_socket(str(uv.get(VAR_SERVER) or ""))
                if session_id and (uv.get(VAR_SESSION) != session_id or
                                   (pane_srv or _norm_socket(RA.default_socket())) != want):
                    continue
                if not pane_srv or pane_srv == want:
                    out[bid] = wid
    return out


def rex_health(ls_data: list[dict] | None = None, server: str | None = None,
               state_dir: str | None = None) -> dict:
    """Comprehensive read-only local Rex diagnostics for `kittymux doctor`."""
    st = local_status(server)
    sdir = state_dir or kittymux_layout.state_dir()
    version = ""
    api_revision: int | None = None
    terminfo_ready = False
    skills_current = 0
    if st["installed"]:
        c = kittymux_rex.Client.discover()
        if c is not None:
            if st["state"] == "Running":
                ver = c.json("api", "call", "server.version", timeout=3)
                if isinstance(ver, dict):
                    version = str(ver.get("rex_version") or "")
                    rev = ver.get("api_revision")
                    api_revision = int(rev) if isinstance(rev, int) else None
            ti = c.run("terminfo", "status", timeout=3)
            if ti is not None and ti.returncode == 0 and "xterm-rex" in (ti.stdout or ""):
                terminfo_ready = True
            sk = c.run("skill", "status", timeout=3)
            if sk is not None and sk.returncode == 0:
                skills_current = sum(1 for ln in (sk.stdout or "").splitlines() if "skill" in ln and "current" in ln)
    stale_blocks: list[tuple[int, str]] = []
    if ls_data and st["state"] == "Running":
        attached = _local_kitty_rex_map(ls_data, st["socket"])
        if attached:
            live = live_block_ids(server)
            if live is not None:
                stale_blocks = [(wid, bid) for bid, wid in attached.items() if bid not in live]
    return {
        **st,
        "version": version,
        "api_revision": api_revision,
        "terminfo_ready": terminfo_ready,
        "skills_current": skills_current,
        "persist_on": kittymux_switches.enabled("rex-persist", sdir),
        "autoreattach_on": kittymux_switches.enabled("rex-autoreattach", sdir),
        "stale_blocks": stale_blocks,
    }
