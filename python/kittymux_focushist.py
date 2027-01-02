"""Back, Forward and Reopen Closed Pane, the way Rex has them: a history of the panes you focused (across tabs and OS windows of one
kitty) that you can walk like a browser's, and the panes you closed, newest first, so one key brings the last one back in its folder.

The history is kitty-process state. It lives in a namespace registered in `sys.modules` (`_kittymux_focus_rt`), so a hot reload of this file
keeps it, and the callbacks are installed into kitty's global watchers AND every live window's own copy (`install`, called by the scanner on
every config load). A running kitty gets the feature on `kittymux upgrade`: no restart, because kitty caches the `watcher` module for good.

Pure parts (History, closed records) take plain ids and dicts and are unit-tested; the kitty parts (`back`, `forward`, `reopen`) take the boss.
Only a key press or a palette pick calls them: focus never moves on its own."""
from __future__ import annotations

import os
import sys
import threading
import time
import types

HIST_MAX = 100                     # pane focuses remembered (oldest dropped)
DWELL_S = 0.25                     # a pane focused for less than this was passed through, not visited
CLOSED_MAX = 20                    # closed panes remembered
CLOSED_MAX_AGE_S = 6 * 3600        # a pane closed longer ago than this is not offered back
CWDS_MAX = 256                     # fallback cap on wid -> cwd if any window ever misses on_close

_RT = sys.modules.setdefault("_kittymux_focus_rt", types.SimpleNamespace(
    history=None,                  # History, created on first use
    closed=[],                     # newest last: [{cwd, tab, os, near, title, t}]
    cwds={},                       # wid -> the last folder we saw it in (a closing shell may already be gone from /proc)
    callbacks=None,                # (focus, close) installed by the current version of this file
    closed_lock=threading.Lock(),
))
if not hasattr(_RT, "closed_lock"):
    _RT.closed_lock = threading.Lock()


if not hasattr(_RT, "bookmarks"):
    _RT.bookmarks = {}
    _RT.bookmark_lock = threading.Lock()
    _RT.bookmark_worker = None

BOOKMARK_MAX = 64


def _drain_bookmarks():
    import kittymux_rexclient as RC
    while True:
        with _RT.bookmark_lock:
            if not _RT.bookmarks:
                _RT.bookmark_worker = None
                return
            args, stamp = _RT.bookmarks.pop(next(iter(_RT.bookmarks)))
        try:
            RC.remember_pane(*args, focused_ns=stamp)
        except Exception:
            pass  # One bad endpoint must not strand the rest of the queue.


def _queue_bookmark(server, sid, wid, bid):
    import kittymux_rexclient as RC
    if not RC.kittymux_rex.valid_target(sid, wid, bid):
        return
    # Reinsert at the tail so sessions sharing a bookmark drain in focus order.
    key = (RC._norm_socket(server), sid)
    with _RT.bookmark_lock:
        _RT.bookmarks.pop(key, None)
        if len(_RT.bookmarks) >= BOOKMARK_MAX:
            _RT.bookmarks.pop(next(iter(_RT.bookmarks)))
        _RT.bookmarks[key] = ((server, sid, wid, bid), time.time_ns())
        if _RT.bookmark_worker is None:
            worker = threading.Thread(target=_drain_bookmarks, daemon=True)
            worker.start()
            _RT.bookmark_worker = worker


class History:
    """A browser-style history of window ids: `visit` on every focus, `step` to walk it. Walking does not fork it; focusing something new
    while back in the history drops the forward part, like a browser."""

    def __init__(self, limit: int = HIST_MAX):
        self.ids: list[int] = []
        self.index = -1
        self.limit = limit
        self.walking: int | None = None             # the id `step` is moving focus to: its focus event is not a new visit
        self.walk_t = 0.0
        self.last_t: float | None = None            # when the last entry was visited (None: a walk landed there)

    def visit(self, wid: int, now: float | None = None) -> None:
        """One focus. With `now` (seconds, monotonic), a pane focused for less than DWELL_S was only passed through (kitty shows the target tab's
        active pane for an instant before the one asked for) and is replaced, not kept."""
        if self.walking is not None:
            if wid == self.walking:
                self.walking, self.last_t = None, None
                return
            if now is not None and now - self.walk_t < DWELL_S:
                return                              # passing through on the way to the pane we are walking to
            self.walking = None                     # focus went somewhere else: a real visit
        if 0 <= self.index < len(self.ids) and self.ids[self.index] == wid:
            return
        if (now is not None and self.last_t is not None and now - self.last_t < DWELL_S
                and self.index == len(self.ids) - 1 and self.index > 0):
            self.ids.pop()                          # the previous entry was only passed through
            self.index -= 1
            if self.ids[self.index] == wid:
                self.last_t = now
                return
        del self.ids[self.index + 1:]
        if self.ids and self.ids[-1] == wid:
            self.index = len(self.ids) - 1
            self.last_t = now
            return
        self.ids.append(wid)
        if len(self.ids) > self.limit:
            del self.ids[: len(self.ids) - self.limit]
        self.index = len(self.ids) - 1
        self.last_t = now

    def step(self, direction: int, alive, now: float | None = None) -> int | None:
        """The window to focus going back (-1) or forward (+1), skipping ids `alive(id)` rejects; None at the end. Moves the cursor."""
        i = self.index + (1 if direction > 0 else -1)
        while 0 <= i < len(self.ids):
            wid = self.ids[i]
            if wid != self.current() and alive(wid):
                self.index, self.walking = i, wid
                if now is not None:
                    self.walk_t = now
                return wid
            i += 1 if direction > 0 else -1
        return None

    def current(self) -> int | None:
        return self.ids[self.index] if 0 <= self.index < len(self.ids) else None

    def forget(self, wid: int) -> None:
        """A closed window leaves the history; the cursor stays on the same entry (or the one before it)."""
        if wid not in self.ids:
            return
        out: list[int] = []
        index = -1
        for j, x in enumerate(self.ids):
            if x != wid and not (out and out[-1] == x):  # removing an id can put two copies of its neighbour side by side: keep one
                out.append(x)
            if j <= self.index:
                index = len(out) - 1
        self.ids, self.index = out, index
        if self.walking == wid:
            self.walking = None

    def can(self, direction: int, alive) -> bool:
        i = self.index + (1 if direction > 0 else -1)
        while 0 <= i < len(self.ids):
            if self.ids[i] != self.current() and alive(self.ids[i]):
                return True
            i += 1 if direction > 0 else -1
        return False


def history() -> History:
    """The kitty's history. After a hot reload the object is an instance of the OLD class: its entries move into a new one, so nothing is lost."""
    old = _RT.history
    if isinstance(old, History):
        return old
    h = History()
    if old is not None:
        try:
            h.ids = [int(x) for x in getattr(old, "ids", [])][-h.limit:]
            h.index = min(int(getattr(old, "index", len(h.ids) - 1)), len(h.ids) - 1)
        except (TypeError, ValueError):
            h.ids, h.index = [], -1
    _RT.history = h
    return h


# ── closed panes (pure) ────────────────────────────────────────────────────────
def remember_closed(closed: list, rec: dict, now: float, limit: int = CLOSED_MAX) -> list:
    """Add one closed pane (newest last), dropping old and surplus ones. A record needs a folder: without one there is nothing to reopen."""
    if not isinstance(rec, dict) or not rec.get("cwd"):
        return closed
    out = [c for c in closed if now - float(c.get("t", 0)) <= CLOSED_MAX_AGE_S]
    out.append(dict(rec, t=now))
    return sorted(out, key=lambda c: c["t"])[-limit:]


def take_closed(closed: list, now: float) -> tuple[dict | None, list]:
    """(the newest closed pane still worth offering, the list without it)."""
    keep = [c for c in closed if now - float(c.get("t", 0)) <= CLOSED_MAX_AGE_S]
    if not keep:
        return None, []
    return keep[-1], keep[:-1]


def launch_plan(rec: dict, tab_alive: bool, near_alive: bool, any_window: bool) -> list[str]:
    """The `launch` arguments that bring a closed pane back: in its own tab next to the pane that was beside it, else a new tab, else a new OS window.
    The folder is passed as given (it was the pane's own), the shell is the user's default (kitty's `launch` with no command)."""
    args = ["launch", f"--cwd={rec['cwd']}"]
    if tab_alive and rec.get("tab"):
        args.append(f"--match=id:{int(rec['tab'])}")
        if near_alive and rec.get("near"):
            args += [f"--next-to=id:{int(rec['near'])}", "--location=split"]
        return args
    return args + (["--type=tab"] if any_window else ["--type=os-window"])


# ── kitty side ────────────────────────────────────────────────────────────────
def _chrome(window) -> bool:
    """Panes kittymux draws (overlays, the panel dock) are not places you were."""
    try:
        import kittymux_modal
        return kittymux_modal.is_overlay(window) or kittymux_modal.is_dock(window)
    except Exception:
        return getattr(window, "overlay_parent", None) is not None


def _cwd_of(window) -> str:
    try:
        screen = getattr(window, "screen", None)
        url = getattr(screen, "last_reported_cwd", None) if screen is not None else None
        if url:
            from kitty.utils import path_from_osc7_url
            path = path_from_osc7_url(url)
            if path and os.path.isdir(path):
                return path
    except Exception:
        pass
    try:
        import kittymux_panecwd
        path = kittymux_panecwd.cwd(window.child)
        if path and os.path.isdir(path):
            return path
    except Exception:
        pass
    return ""


def on_focus(boss, window, data) -> None:
    try:
        if not data.get("focused") or _chrome(window):
            return
        # Kitty defers watcher callbacks. Switching tabs can briefly focus
        # the tab's old pane first. By delivery it has already lost focus,
        # even if the event loop took longer than DWELL_S to get here.
        if not getattr(window, "is_focused", True):
            return
        history().visit(window.id, time.monotonic())
        uv = getattr(window, "user_vars", None) or {}
        if uv.get("kittymux_rex_block"):
            import kittymux_rexclient as RC
            _queue_bookmark(uv.get(RC.VAR_SERVER), uv.get(RC.VAR_SESSION), uv.get(RC.VAR_WINDOW), uv[RC.VAR_BLOCK])
        cwd = _cwd_of(window)
        if cwd:
            _RT.cwds.pop(window.id, None)
            _RT.cwds[window.id] = cwd
            if len(_RT.cwds) > CWDS_MAX:
                wmap = getattr(boss, "window_id_map", None)
                if isinstance(wmap, dict):
                    for wid in [k for k in _RT.cwds if k not in wmap]:
                        _RT.cwds.pop(wid, None)
                import kittymux_bounded
                kittymux_bounded.cap_newest(_RT.cwds, CWDS_MAX)
    except Exception:
        pass


def on_close(boss, window, data) -> None:
    try:
        wid = window.id
        history().forget(wid)
        remembered = _RT.cwds.pop(wid, "")
        if _chrome(window):
            return
        tab = window.tabref() if callable(getattr(window, "tabref", None)) else None
        near = next((w.id for w in (tab.windows if tab is not None else []) if w.id != wid and not getattr(w, "_kirx_closed", False) and not _chrome(w)), None) if tab is not None else None
        uv = getattr(window, "user_vars", None) or {}
        rec = {"cwd": _cwd_of(window) or remembered, "tab": getattr(tab, "id", None), "os": getattr(window, "os_window_id", None),
               "near": near, "title": str(getattr(window, "title", "") or "")[:120],
               "rex_block": str(uv.get("kittymux_rex_block") or ""),
               "rex_server": str(uv.get("kittymux_rex_server") or "")}
        with _RT.closed_lock:
            _RT.closed = remember_closed(_RT.closed, rec, getattr(window, "_kirx_closed", 0) or time.time())
    except Exception:
        pass


def install() -> None:
    """Put our two callbacks into kitty's global watchers (new windows) and every live window's own copy, replacing an older version's."""
    try:
        from kitty.fast_data_types import get_boss
        from kitty.window import global_watchers
    except Exception:
        return
    old = _RT.callbacks or ()
    new = (on_focus, on_close)
    gw = global_watchers()                      # a config reload rebuilds kitty's global watchers without us: checked on every call (cheap)
    if old == new and on_focus in gw.on_focus_change and on_close in gw.on_close:
        return
    boss = get_boss()
    if boss is None:
        return
    lists = [gw]
    lists += [w.watchers for w in getattr(boss, "all_windows", []) if getattr(w, "watchers", None) is not None]
    for ws in lists:
        for attr, fn, prev in (("on_focus_change", on_focus, old[0] if old else None), ("on_close", on_close, old[1] if old else None)):
            cbs = getattr(ws, attr, None)
            if cbs is None:
                continue
            if prev is not None and prev in cbs:
                cbs.remove(prev)
            if fn not in cbs:
                cbs.append(fn)
    _RT.callbacks = new
    active = getattr(boss, "active_window", None)
    if active is not None and history().current() is None and not _chrome(active):
        history().visit(active.id)


def _alive(boss):
    def ok(wid: int) -> bool:
        w = boss.window_id_map.get(wid)
        return w is not None and not getattr(w, "destroyed", False) and not getattr(w, "_kirx_closed", False) and not _chrome(w)
    return ok


def step(boss, direction: int) -> bool:
    """Focus the previous (-1) or next (+1) pane in the history. False when there is none (nothing moves)."""
    wid = history().step(direction, _alive(boss), time.monotonic())
    if wid is None:
        return False
    boss.set_active_window(wid, switch_os_window_if_needed=True)
    return True


def _try_rex_undo(boss, server: str = "", rec: dict | None = None) -> bool:
    """If an undoable Rex close happened within 60s for `server`, launch `kittymux rex undo-close` asynchronously
    on THIS Kitty's socket. Never blocks Kitty's main thread; `rec` must already be removed from `_RT.closed` before
    spawning, and if the child exits non-zero, `rec` is restored under `_RT.closed_lock`."""
    try:
        import subprocess
        import kittymux_rexclient as RC
        srv = server or None
        if not RC.undo_close_available(srv):
            return False
        if not srv and not RC.is_local_rex_ready():
            return False
        listening = getattr(boss, "listening_on", "") or ""
        if not listening:
            return False
        here = os.path.dirname(os.path.realpath(__file__))
        bin_path = os.path.join(os.path.dirname(here), "bin", "kittymux")
        if not os.path.isfile(bin_path):
            return False
        cmd = [sys.executable, bin_path, "rex", "undo-close"]
        if srv:
            cmd += ["-S", srv]
        env = dict(os.environ, KITTY_LISTEN_ON=listening)
        proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        if rec is not None:
            def _watch_result():
                try:
                    if proc.wait() != 0:
                        with _RT.closed_lock:
                            if rec not in _RT.closed:
                                _RT.closed = remember_closed(_RT.closed, rec, float(rec.get("t") or time.time()))
                except Exception:
                    pass
            threading.Thread(target=_watch_result, daemon=True).start()
        else:
            try:
                import kittymux_scan
                kittymux_scan.track_child(proc)
            except Exception:
                pass
        return True
    except Exception:
        return False


def reopen(boss) -> bool:
    """Bring the last closed pane back in its folder (see `launch_plan`), using Rex undo-close when the newest
    closed pane was Rex-backed and still has a live undo mark. What is kept out of sight for a moment comes back as it was (kittymux_undo),
    when nothing else was closed after it."""
    import kittymux_undo
    kept = kittymux_undo.newest(boss)
    if kept is not None and all(c["t"] <= kept.closed for c in _RT.closed) and kittymux_undo.undo(boss, kept.number):
        return True
    with _RT.closed_lock:
        rec, rest = take_closed(_RT.closed, time.time())
        if rec is None:
            return _try_rex_undo(boss)
        _RT.closed = rest
    if rec.get("rex_block") and _try_rex_undo(boss, rec.get("rex_server") or "", rec=rec):
        return True
    tab = boss.tab_for_id(rec["tab"]) if rec.get("tab") else None
    near = boss.window_id_map.get(rec["near"]) if rec.get("near") else None
    anchor = near or (tab.active_window if tab is not None else None) or getattr(boss, "active_window", None)
    if anchor is None:
        anchor = next(iter(getattr(boss, "all_windows", [])), None)
    if not os.path.isdir(rec["cwd"]):
        rec = dict(rec, cwd=os.path.expanduser("~"))
    args = launch_plan(rec, tab is not None, near is not None and near.tabref() is tab, anchor is not None)
    if anchor is None:
        boss.call_remote_control(None, tuple(args))
    else:
        boss.call_remote_control(anchor, tuple(args))
    return True


def state(boss) -> dict:
    """What the palette shows: whether Back / Forward / Reopen would do anything."""
    alive = _alive(boss)
    now = time.time()
    return {"back": history().can(-1, alive), "forward": history().can(1, alive),
            "closed": sum(1 for c in _RT.closed if now - float(c.get("t", 0)) <= CLOSED_MAX_AGE_S)}
