"""Name one pane, and stop when the name matches two.

A kitty window number belongs to one process and changes when a session is restored. `kitty:<pid>:<window>`
is where the pane is right now. `kid:<16 hex>` is the `kittymux_id` user variable, which a restored window
keeps. Resolution tries that id, then one current address, then one window number, then one title. Two
matches is an error that names both. Docks are not panes.
"""
from __future__ import annotations

import os
import re
import secrets

KID = re.compile(r"kid:[0-9a-f]{16}\Z")
ADDR = re.compile(r"kitty:([1-9][0-9]*):([1-9][0-9]*)\Z")
_KINDS = frozenset({"pane", "dock", "overlay"})


class Missing(Exception):
    """No pane has this name."""


class Ambiguous(Exception):
    """More than one pane has this name. `candidates` is the rows, in the order they were given."""

    def __init__(self, candidates: list):
        self.candidates = candidates
        super().__init__(f"{len(candidates)} panes")


def address(pid, window_id) -> str:
    """The pane's current address. Raises ValueError when either number is not a positive integer."""
    pid_n, wid_n = int(pid), int(window_id)
    if pid_n < 1 or wid_n < 1 or isinstance(pid, bool) or isinstance(window_id, bool):
        raise ValueError("pid and window id must be positive")
    return f"kitty:{pid_n}:{wid_n}"


def new_kid() -> str:
    """A fresh persistent id. 16 hex characters, so it fits a kitty user variable and cannot be a flag."""
    return "kid:" + secrets.token_hex(8)


def ensure_kid(window) -> str:
    """The window's `kittymux_id`, creating one when it has none. '' when the window cannot store it.
    An id that is already set is left untouched: kitty's setter fires a watcher on every write."""
    current = ""
    try:
        current = str((getattr(window, "user_vars", None) or {}).get("kittymux_id") or "")
    except Exception:
        current = ""
    if KID.fullmatch(current):
        return current
    kid = new_kid()
    try:
        window.set_user_var("kittymux_id", kid)
    except Exception:
        return ""
    return kid


def _group_of(window):
    """The window's group: the object carries one, or kitty's tab list names it (`tab.windows.group_for_window`)."""
    group = getattr(window, "group", None)
    if group is not None:
        return group
    tabref = getattr(window, "tabref", None)
    if not callable(tabref):
        return None
    try:
        tab = tabref()
    except Exception:
        return None
    windows = getattr(tab, "windows", None) if tab is not None else None
    finder = getattr(windows, "group_for_window", None) if windows is not None else None
    if not callable(finder):
        return None
    try:
        return finder(window)
    except Exception:
        return None


def window_kind(window) -> str:
    """`overlay` over another pane, `dock` when the group is docked to an edge, otherwise `pane`.

    A live kitty window has no `.group`. The dock flag lives on the group kitty's tab list returns.
    """
    try:
        parent = getattr(window, "overlay_parent", None)
    except Exception:
        parent = None
    if parent is not None:
        return "overlay"
    group = _group_of(window)
    if group is not None and getattr(group, "dock", None) is not None:
        return "dock"
    return "pane"


def _member(pid, tab: dict, window: dict) -> dict | None:
    wid = window.get("window_id")
    try:
        wid_n = int(wid)
    except (TypeError, ValueError):
        return None
    if isinstance(wid, bool) or wid_n < 1:
        return None
    kind = window.get("kind") if window.get("kind") in _KINDS else "pane"
    kid = str(window.get("kid") or "")
    title = str(window.get("full_title") or window.get("title") or tab.get("title") or "")
    return {
        "id": address(pid, wid_n),
        "kid": kid if KID.fullmatch(kid) else "",
        "pid": int(pid),
        "window_id": wid_n,
        "tab_id": tab.get("tab_id"),
        "title": title,
        "kind": kind,
        "active": bool(window.get("active")),
    }


def members_of(doc: dict, alive=None) -> list:
    """One row per pane in a tabs.json document. `alive(pid)` drops a kitty that is gone. Docks stay out."""
    rows = []
    for win in (doc or {}).get("windows") or []:
        if not isinstance(win, dict):
            continue
        try:
            pid = int(win.get("kitty_pid"))
        except (TypeError, ValueError):
            continue
        if isinstance(win.get("kitty_pid"), bool) or pid < 1 or (alive is not None and not alive(pid)):
            continue
        for tab in win.get("tabs") or []:
            if not isinstance(tab, dict):
                continue
            windows = tab.get("members") if isinstance(tab.get("members"), list) else tab.get("windows")
            for window in windows or []:
                if not isinstance(window, dict):
                    continue
                row = _member(pid, tab, window)
                if row is not None and row["kind"] == "pane":
                    rows.append(row)
    return rows


def _pick(rows: list, query: str):
    if len(rows) == 1:
        return rows[0]
    if not rows:
        raise Missing(query)
    raise Ambiguous(rows)


def resolve(rows: list, query: str) -> dict:
    """The one pane `query` names. `Missing` when it names none, `Ambiguous` when it names several."""
    query = (query or "").strip()
    if not query:
        raise Missing(query)
    if KID.fullmatch(query):
        return _pick([r for r in rows if r.get("kid") == query], query)
    if ADDR.fullmatch(query):
        return _pick([r for r in rows if r.get("id") == query], query)
    if query.isascii() and query.isdecimal():
        try:
            wid = int(query)
        except ValueError:
            wid = None
        if wid is not None:
            return _pick([r for r in rows if r.get("window_id") == wid], query)
    return _pick([r for r in rows if r.get("title") == query], query)


def pid_alive(pid: int) -> bool:
    """True when this machine still has that process. A missing /proc (not Linux) keeps the row."""
    proc = "/proc"
    if not os.path.isdir(proc):
        return True
    return os.path.isdir(os.path.join(proc, str(int(pid))))
