"""Go to Directory (Rex's): browse local directories (or a remote Rex terminal's filesystem via `com.superlogical.terminal.list_dir`) inside the
Rex-style palette card, drill in/out with arrows or Tab/Backspace, and `cd` the origin pane or open a new tab there.

Pure helpers (no kitty imports); unit-tested in tests/test_goto.py."""
from __future__ import annotations

import os
import shlex
from dataclasses import dataclass

import kittymux_palette as P


@dataclass(frozen=True)
class DirListing:
    path: str
    home: str
    status: str            # "ok" | "missing" | "not_dir" | "denied"
    dirs: tuple[str, ...]  # child directory names, sorted (visible first, then dot-dirs)


def display_path(path: str, home: str = "") -> str:
    """Shorten `home` prefix to `~` and clean control chars for display."""
    p = P._text(path, 240)
    h = P._text(home, 240).rstrip("/")
    if h and (p == h or p.startswith(h + "/")):
        return "~" + p[len(h):]
    return p or "/"


def list_local(path: str = "", home: str | None = None) -> DirListing:
    """List subdirectories of a local directory safely (never raises)."""
    h = home if home is not None else os.path.expanduser("~")
    raw = (path or "").strip() or os.getcwd()
    if raw == "~" or raw.startswith("~/"):
        raw = os.path.join(h, raw[2:]) if raw.startswith("~/") else h
    resolved = os.path.abspath(raw)
    if not os.path.exists(resolved):
        return DirListing(resolved, h, "missing", ())
    if not os.path.isdir(resolved):
        return DirListing(resolved, h, "not_dir", ())
    try:
        entries = os.listdir(resolved)
    except PermissionError:
        return DirListing(resolved, h, "denied", ())
    except OSError:
        return DirListing(resolved, h, "missing", ())
    dirs = []
    for name in entries:
        full = os.path.join(resolved, name)
        try:
            if os.path.isdir(full):
                dirs.append(name)
        except OSError:
            continue
    dirs.sort(key=lambda n: (n.startswith("."), n.lower()))
    return DirListing(resolved, h, "ok", tuple(dirs))


def from_rex_result(result: dict) -> DirListing:
    """Normalize a `com.superlogical.terminal.list_dir` response into a DirListing."""
    if not isinstance(result, dict):
        return DirListing("/", "", "missing", ())
    path = str(result.get("path") or "/")
    home = str(result.get("home") or "")
    status = str(result.get("status") or "ok")
    if status not in ("ok", "missing", "not_dir", "denied"):
        status = "missing"
    raw_entries = result.get("entries")
    dirs = []
    for entry in raw_entries if isinstance(raw_entries, list) else []:
        if not isinstance(entry, dict) or entry.get("file"):
            continue
        name = P._text(entry.get("name"), 120)
        if name and "/" not in name and name not in (".", ".."):
            dirs.append(name)
    dirs.sort(key=lambda n: (n.startswith("."), n.lower()))
    return DirListing(path, home, status, tuple(dirs))


def join_child(base: str, name: str) -> str:
    """Join a child directory name cleanly onto `base`, or return parent for `..`."""
    clean = (base or "/").rstrip("/") or "/"
    if name == "..":
        parent = os.path.dirname(clean)
        return parent or "/"
    return ("/" if clean == "/" else clean + "/") + name.strip("/")


def cd_command(path: str) -> str:
    """Shell-safe `cd` line to send to a pane (never injects metacharacters)."""
    return f"cd -- {shlex.quote(path)}\n"


def validate_path(path) -> str | None:
    """Accept a clean absolute directory path (no NUL or newlines) for `kittymux act`."""
    if not isinstance(path, str):
        return None
    p = path.strip()
    if not p or len(p) > 512 or "\x00" in p or "\n" in p or "\r" in p:
        return None
    if not p.startswith("/"):
        return None
    return p


def items(listing: DirListing, *, recent: list[str] | None = None) -> list[dict]:
    """Palette items for the Go to Directory card: current folder action, `..`, subdirectories, and recent/project dirs."""
    out: list[dict] = []
    cur = listing.path
    short = display_path(cur, listing.home)
    out.append(P._item("Here", f"Go to {short}", "cd this pane here", ("↵", "accent"), "", "current",
                       {"op": "goto-cd", "path": cur}))
    parent = join_child(cur, "..")
    if parent != cur:
        it = P._item("Folders", "..", display_path(parent, listing.home), ("↑", "muted"), "", "up",
                     {"op": "goto-cd", "path": parent})
        it["browse_path"] = parent
        out.append(it)
    for name in listing.dirs:
        child = join_child(cur, name)
        it = P._item("Folders", name, "", ("▸", "muted"), "", "dir",
                     {"op": "goto-cd", "path": child})
        it["browse_path"] = child
        out.append(it)
    seen = {cur, parent} | {join_child(cur, d) for d in listing.dirs}
    for r in recent or []:
        if not isinstance(r, str) or not r.startswith("/") or r in seen:
            continue
        seen.add(r)
        label = r.rstrip("/").rsplit("/", 1)[-1] or "/"
        it = P._item("Recent", label, display_path(r, listing.home), ("◦", "muted"), "", "recent",
                     {"op": "goto-cd", "path": r})
        it["browse_path"] = r
        out.append(it)
    return out
