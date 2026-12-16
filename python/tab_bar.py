# Custom kitty tab bar.
#
# Horizontal (bottom/top):  [session] ▌1:title ┃ 2:title ┃ 3:title●      cwd  branch
# Vertical   (left/right):  shadcn/cmux-style rows —
#
#     SESSION                     <- header row (tab 1 only; needs tab_title_max_lines 3)
#   ▌ ◉ active title          ●   <- accent rail + filled row, agent glyph, status dot
#   ▌   ⎇ main · 2 panes  1
#     ◉ other title
#       ⎇ feat/x · waiting    2
#
# Every colour is derived from the live kitty theme (kittymux_theme), so the
# bar follows theme switches. Status dot: working / waiting (needs you) / done.

import json
import os
import re
import shlex
import subprocess
import sys
import types
import time
from pathlib import Path

from kitty.fast_data_types import Screen, get_boss, get_options, wcswidth
from kitty.tab_bar import DrawData, ExtraData, TabBarData, as_rgb
from kitty.utils import color_as_int

# The token/agent modules live next to this file (repo checkout) or, when the
# installer copied/symlinked them, in the kitty config dir.
_here = globals().get("__file__")
_own = os.path.dirname(os.path.realpath(_here)) if _here else ""
if _own and _own not in sys.path:       # kittymux_reload sits next to this file: findable before prefer_own orders the path
    sys.path.insert(0, _own)
import importlib  # noqa: E402
import kittymux_reload  # noqa: E402
# A running kitty keeps the kittymux_reload it first imported, perhaps from before prefer_own existed: `import` hands back
# that copy. Refresh it before calling into it, or the bar fails to load and kitty draws its plain one (test_reload).
try:
    kittymux_reload = importlib.reload(kittymux_reload)
except Exception:
    pass
kittymux_reload.prefer_own(_here)
import kittymux_agents  # noqa: E402
import kittymux_barsize  # noqa: E402
import kittymux_changes  # noqa: E402
import kittymux_deck  # noqa: E402
import kittymux_features  # noqa: E402
import kittymux_git  # noqa: E402
import kittymux_launcher  # noqa: E402
import kittymux_layout  # noqa: E402
import kittymux_panetitle  # noqa: E402
import kittymux_place  # noqa: E402
import kittymux_progress  # noqa: E402
import kittymux_reload  # noqa: E402
import kittymux_scan  # noqa: E402
import kittymux_state  # noqa: E402
import kittymux_bartext  # noqa: E402
import kittymux_theme  # noqa: E402
import kittymux_groups  # noqa: E402
import kittymux_pxbar  # noqa: E402
import kittymux_switches  # noqa: E402
import kittymux_titles  # noqa: E402

# kitty re-runs this file on every config reload, but Python keeps imported modules
# for the life of the process — so after an upgrade a running kitty would keep serving
# the OLD helpers to the NEW tab bar (AttributeError on any name added since). Reload
# EVERY kittymux module the process has imported, dependencies first (kittymux_reload):
# a hand-kept list missed the helpers that are only imported on first use.
try:
    importlib.reload(kittymux_reload)
    kittymux_reload.reload_all()
except Exception:
    pass
try:
    kittymux_scan.restart()          # the scan timer must run the reloaded code, and never stack
    kittymux_barsize.install()       # drag-to-resize + spacer-aware tab hit test (idempotent; the
except Exception:                    # watcher's on_load only runs once per kitty process)
    pass

_SESSION_SOFT_MAX = 16
_GENERIC_TITLES = {"kitty", "zsh", "bash", "fish", "sh", "node"}
_EDITOR_NAMES = {"nvim", "vim", "vi", "hx", "helix", "micro"}
_APP_LABELS = {
    "claude": "Claude",
    "codex": "Codex",
    "nvim": "nvim",
    "vim": "vim",
    "hx": "hx",
    "helix": "hx",
    "lazygit": "lazygit",
    "git": "git",
    "ssh": "ssh",
    "python": "python",
    "python3": "python",
    "node": "node",
    "bun": "bun",
}

_ICON_BRANCH = ""   # nerd-font git-branch
_ICON_FOLDER = ""   # nerd-font folder
_ICON_SHELL = "\uf489"  # nerd-font terminal (oct-terminal): every plain shell tab gets an icon too, as in Rex
_RAIL = "▌"
_COLLAPSE, _EXPAND = "«", "»"   # sidebar collapse / expand button glyphs (kittymux_layout.toggle_collapsed)
COMPACT_MAX_COLS = kittymux_layout.COMPACT_MAX_COLS   # a vertical bar at most this wide draws compact one-line rows
_DOT = "●"


# ── palette (derived from the live kitty theme) ──────────────────────────────
_PAL_CACHE: dict = {"key": None, "pal": None}
_ATTACH_CACHE: dict = {"at": -1.0, "on": False}       # kittymux_layout.attached, read at most once a second (it stats a file)


def _attached() -> bool:
    """An attached bar client draws over this kitty's vertical bar (kittymux_layout.attached): the bar keeps its place and its own
    background, and draws no tabs. The scanner redraws the bar when this changes (kittymux_scan._sync_attached)."""
    now = time.monotonic()
    if now - _ATTACH_CACHE["at"] >= 1.0:
        _ATTACH_CACHE["at"] = now
        try:
            _ATTACH_CACHE["on"] = kittymux_layout.attached(kittymux_features.state_dir(), os.getpid())
        except Exception:
            _ATTACH_CACHE["on"] = False
    return _ATTACH_CACHE["on"]


def _draw_attached(draw_data, screen, tab, index: int, extra_data, pal) -> int:
    """A vertical tab while the client is attached: kitty's own bar background and divider, one row, no text. The client's pixels sit on
    top, so you see one sidebar that belongs to the window, not two."""
    y0 = screen.cursor.y
    bar = _rgb(pal.bar)
    native = _native_edge(draw_data.os_window_id)
    if index == 1 and not extra_data.for_layout:
        _sep_column(screen, 0, screen.lines, bar, pal, native)
    _paint_rows(screen, y0, 1, bar)
    _sep_column(screen, y0, 1, bar, pal, native)
    if not extra_data.for_layout:
        _dump_row(tab.tab_id, attached=True)
    screen.cursor.y = y0
    screen.cursor.bg = bar
    screen.cursor.fg = 0
    screen.cursor.bold = False
    return screen.cursor.x


# ── per-redraw memo ──────────────────────────────────────────────────────────
# kitty draws the whole vertical bar tab by tab, ~10×/s while an agent works. Most of what a tab needs (the theme palette, the merged pane
# state and its file stamps, the keyboard mode, the usage alert, a tab's rolled-up verdict) is the same for every tab in that pass, so it is
# computed once per pass instead of once per tab (profile with 23 tabs: ~9 os.stat and 3 verdict roll-ups PER tab). A pass starts when tab 1 is
# drawn; nothing here outlives it, so a state change is picked up by the very next pass.
_MEMO: dict = {}
_MISS = object()


def _new_pass() -> None:
    _publish_progress()                      # the previous pass's OSC 9;4, then this pass refills `_PROG["cur"]`
    _MEMO.clear()


# OSC 9;4 for the panel. Not a timer: published once per bar pass, and only when the tuples changed.
_PROG: dict = {"cur": {}, "sig": None}


def _remember_progress(tab) -> None:
    try:
        rep = _tab_progress(tab)
        if rep:
            _PROG["cur"][int(tab.tab_id)] = rep
    except Exception:
        pass


def _publish_progress() -> None:
    snap = _PROG["cur"]
    _PROG["cur"] = {}
    try:
        sig = tuple(sorted((int(k), v[0], int(v[1])) for k, v in snap.items()))
    except Exception:
        sig = ()
    if sig == _PROG["sig"]:
        return
    try:
        kittymux_progress.save_reports(_PANES_JSON.with_name(f"progress-{os.getpid()}.json"), snap)
        _PROG["sig"] = sig                    # only once it is on disk: a failed write is tried again next pass
    except Exception:
        pass


def _per_pass(fn):
    name = fn.__name__

    def wrapper(*args):
        key = (name, args)
        hit = _MEMO.get(key, _MISS)
        if hit is _MISS:
            hit = _MEMO[key] = fn(*args)
        return hit
    wrapper.__wrapped__ = fn                                  # type: ignore[attr-defined]
    wrapper.__name__ = name
    return wrapper


def _palette(draw_data: DrawData) -> "kittymux_theme.Palette":
    hit = _MEMO.get("palette", _MISS)
    if hit is _MISS:
        hit = _MEMO["palette"] = _palette_uncached(draw_data)
    return hit


def _palette_uncached(draw_data: DrawData) -> "kittymux_theme.Palette":
    try:
        o = get_options()
        colors = {
            "background": color_as_int(draw_data.default_bg),
            "foreground": color_as_int(o.foreground),
        }
        abc = o.active_border_color
        if abc is not None:
            colors["active_border_color"] = color_as_int(abc)
        ibc = o.inactive_border_color
        if ibc is not None:
            colors["inactive_border_color"] = color_as_int(ibc)
        for n in range(1, 16):
            colors[f"color{n}"] = int(o.color_table[n]) & 0xFFFFFF
    except Exception:
        colors = {}
    key = (tuple(sorted(colors.items())), os.environ.get("KITTYMUX_ACCENT", ""))
    if _PAL_CACHE["key"] != key:
        _PAL_CACHE["key"] = key
        _PAL_CACHE["pal"] = kittymux_theme.from_colors(colors)
    return _PAL_CACHE["pal"]


def _rgb(value: int) -> int:
    return as_rgb(value)


@_per_pass
def _bar_hot() -> bool:
    """True while the pointer is over the bar's drag handle or dragging it."""
    try:
        import kittymux_barsize
        return kittymux_barsize.is_hot()
    except Exception:
        return False


@_per_pass
def _kb_mode() -> str:
    """Name of the active kitty keyboard mode (e.g. 'leader'), or ''."""
    try:
        return get_boss().mappings.current_keyboard_mode_name or ""
    except Exception:
        return ""


@_per_pass
def _features() -> dict:
    """Which optional pieces are on (kittymux_features: env > flag file > default), resolved once per pass."""
    try:
        return kittymux_features.resolve_all()
    except Exception:
        return dict(kittymux_features.DEFAULTS)


def _glyph(state: str) -> str:
    """A state's glyph; the spinner holds still when the `motion` switch is off."""
    return kittymux_agents.state_glyph(state, animate=_features().get("motion", True))


@_per_pass
def _facts(cwd: str):
    """Project / worktree / inner path / branch of a directory — once per pass and per directory (reads .git/HEAD only)."""
    return kittymux_place.facts(cwd, kittymux_git.info(cwd))


def _tab_hue(cwd: str, pal):
    """The project's hue (cached per name by kittymux_theme), or None when hue is off or the tab has no directory."""
    if not cwd or not _features()["hue"]:
        return None
    # a project's colour must never read as a state: stay clear of the waiting / alert / working / done hues
    return kittymux_theme.project_hue(_facts(cwd).project, pal.accent, pal.surface_hi,
                                      avoid=(pal.waiting, pal.alert, pal.working, pal.done))


_TITLE_KEY_CACHE: dict = {}      # tab id → (what the title depends on, the key): derived data only, no timers — a reload simply empties it


@_per_pass
def _title_keys(os_window_id: int) -> dict:
    """tab id → the title that tab shows, for every tab of this OS window (once per pass). Computing one takes a title
    clean-up and an agent lookup, ×N tabs ×10 redraws/s while a spinner runs — so a key is reused until something it
    depends on changes (the name, the window title, the directory, the foreground process)."""
    global _TITLE_KEY_CACHE
    out: dict = {}
    fresh: dict = {}
    try:
        tm = get_boss().os_window_map.get(os_window_id)
        for t in (tm.tabs if tm else []):
            cwd, foreground, last_cmd = _active_window_info(t.id)
            title = _title_of(t)
            sig = (t.name, title, cwd, last_cmd, repr(foreground), _features().get("titles", True))
            hit = _TITLE_KEY_CACHE.get(t.id)
            if hit is not None and hit[0] == sig:
                key = hit[1]
            else:
                # what kitty hands the bar as the tab's title (Tab.data_for_tab_bar): the name you gave it, else the window's title
                info = _agent_from_fg(foreground)          # the row draws "web", not "Claude:web": compare what is DRAWN
                key = _shown_title(types.SimpleNamespace(title=t.name or title, tab_id=t.id), 40, info, cwd)
            fresh[t.id] = (sig, key)
            out[t.id] = key
    except Exception:
        pass
    _TITLE_KEY_CACHE = fresh                               # tabs that went away drop out here
    return out


@_per_pass
def _twins(os_window_id: int) -> frozenset:
    """Tabs that show the same title as another tab of this OS window — their project name is emphasised."""
    if not _features()["collide"]:
        return frozenset()
    return kittymux_place.colliding(_title_keys(os_window_id))


def _piece_cells(piece) -> int:
    """Cells a subtitle piece takes when drawn: the layout picture, pane chips, or plain text (the folder line itself: 0)."""
    if isinstance(piece, _MiniMap):
        return len(piece)
    if isinstance(piece, list):
        return sum(_cells(t) for t, _c in piece)
    if isinstance(piece, _Place):
        return 0
    return _cells(piece)


class _Place:
    """The folder line of a vertical tab. Laid out at DRAW time: the room left by the state word is only known there."""
    __slots__ = ("facts", "hide", "hide_wt", "style", "emphasised", "hue")

    def __init__(self, facts, hide, hide_wt, style, emphasised, hue):
        self.facts, self.hide, self.hide_wt, self.style, self.emphasised, self.hue = facts, hide, hide_wt, style, emphasised, hue


def _place_piece(tab, cwd: str, pal, active: bool, os_window_id: int) -> "_Place":
    f = _facts(cwd)
    title = _title_keys(os_window_id).get(tab.tab_id, "")
    hue = _tab_hue(cwd, pal)
    emphasised = tab.tab_id in _twins(os_window_id)
    return _Place(f, kittymux_place.redundant(title, f), kittymux_place.worktree_named(title, f),
                  kittymux_place.style(pal, active, hue, emphasised), emphasised, hue)


_BAR_DUMP = os.environ.get("KITTYMUX_BAR_DUMP") == "1"      # test hook (tests/smoke_place.sh): what each tab's folder line drew
_dump_rows: dict = {}


def _dump_row(tab_id: int, **row) -> None:
    if not _BAR_DUMP:
        return
    try:
        _dump_rows.setdefault(str(tab_id), {}).update(row)
        path = os.path.join(kittymux_features.state_dir(), "bar-dump.json")
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w") as f:
            json.dump(_dump_rows, f)
        os.replace(tmp, path)
    except Exception:
        pass


def _mute(brand: int, pal) -> int:
    """Inactive brand mark: the brand colour receded toward the bar background
    (stays legible on any theme, unlike scaling channels toward black)."""
    return kittymux_theme.blend(brand, pal.bg, 0.6)


# ── text helpers ─────────────────────────────────────────────────────────────
def _truncate(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    if limit <= 1:
        return text[:limit]
    return text[: limit - 1] + "…"


def _cells(text: str) -> int:
    return max(0, wcswidth(text))


def _fit(text: str, width: int) -> str:
    """Truncate to `width` terminal cells, marking the cut with …"""
    if width <= 0:
        return ""
    if _cells(text) <= width:
        return text
    out, used = "", 0
    for ch in text:
        w = _cells(ch)
        if used + w > width - 1:
            break
        out += ch
        used += w
    return out + "…"


def _basename(value: str) -> str:
    return os.path.basename(value) or value


def _strip_spinner(title: str) -> str:
    return kittymux_agents.strip_title_prefix(title)


def _compact_session_name(session_name: str) -> str:
    session_name = session_name.strip()
    if not session_name:
        return "—"

    parts = [part for part in session_name.replace("_", "-").split("-") if part]
    if len(session_name) > _SESSION_SOFT_MAX and len(parts) > 1:
        initials = "".join(part[0] for part in parts)
        if 1 < len(initials) <= 5:
            return initials

    return _truncate(session_name, _SESSION_SOFT_MAX)


def _group_label(index: int, tab, prev_tab) -> str | None:
    """Session-folder heading for this tab, or None when it continues the group above.

    The header names the focused session (`active_session_name`), not tab 1's. Tab 1 still needs
    a heading when it belongs to a different session."""
    this = getattr(tab, "session_name", "") or ""
    if index <= 1:
        if this == (getattr(tab, "active_session_name", "") or ""):
            return None
    elif prev_tab is None or this == (getattr(prev_tab, "session_name", "") or ""):
        return None
    label = _compact_session_name(this)
    return "Other tabs" if label == "—" else label


def _title_from_cmdline(cmdline: list[str]) -> str:
    if not cmdline:
        return ""

    argv = [_basename(arg) for arg in cmdline]
    lowered = [arg.lower() for arg in argv]

    if "--" in cmdline:
        tail = cmdline[cmdline.index("--") + 1:]
        tail_label = _title_from_cmdline(tail)
        if tail_label:
            return tail_label

    for name in ("nvim", "vim", "hx", "helix", "claude", "codex"):
        if name in lowered:
            return _APP_LABELS[name]

    for item in reversed(lowered):
        if item in _APP_LABELS and item not in {"node"}:
            return _APP_LABELS[item]

    first = lowered[0].lstrip("-")
    return _APP_LABELS.get(first, first)


# draw_tab runs twice per tab per redraw (kitty measures, then draws) and the
# foreground-process read is not free — cache it briefly.
_AWI_CACHE: dict[int, tuple[float, tuple[str, list[list[str]], str], bool]] = {}
_AWI_TTL = 0.25


def _leader_cmdlines(window) -> list[list[str]] | None:
    """Command line of the pty's foreground process-group leader — two cheap syscalls
    (tcgetpgrp + one /proc read). kitty's own `foreground_processes` also lists every
    member of the group, which walks ALL of /proc (~7 ms each; 88% of our draw time in a
    20-tab profile). The leader is enough: wrappers (`trmw -- claude`, `node …/codex`)
    still carry the agent's name in their arguments."""
    fd = getattr(window.child, "child_fd", None)
    if fd is None:
        return None
    pgrp = os.tcgetpgrp(fd)
    if pgrp <= 0:
        return None
    with open(f"/proc/{pgrp}/cmdline", "rb") as f:
        args = [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a]
    return [args] if args else None


_SLOW_TTL = 3.0        # the /proc-scanning fallback is cached much longer


def _base_window(window):
    """The pane an overlay sits on. A palette, the Usage card, peek or one of kitty's own kittens is the tab's active window
    while it is up; the row must keep naming the pane under it (it read "kittymux-usage" with a shell's mark)."""
    for _ in range(4):                                   # an overlay over an overlay: walk down, but never forever
        try:
            parent = getattr(window, "overlay_parent", None)
        except Exception:
            parent = None
        if parent is None:
            break
        window = parent
    return window


def _title_of(tab) -> str:
    """The tab's title as the bar should show it: kitty's (the active window's), or the pane's under an overlay."""
    title = getattr(tab, "title", "") or ""
    try:
        t = get_boss().tab_for_id(getattr(tab, "tab_id", None) or getattr(tab, "id", None))
        w = t.active_window if t else None
        if w is not None and getattr(w, "overlay_parent", None) is not None and not getattr(t, "name", ""):
            return _base_window(w).title or title
    except Exception:
        pass
    return title


def _active_window_info(tab_id: int) -> tuple[str, list[list[str]], str]:
    now = time.monotonic()
    hit = _AWI_CACHE.get(tab_id)
    if hit is not None and now - hit[0] < (_SLOW_TTL if hit[2] else _AWI_TTL):
        return hit[1]
    result: tuple[str, list[list[str]], str] = ("", [], "")
    slow = False
    try:
        tab = get_boss().tab_for_id(tab_id)
        window = _base_window(tab.active_window) if tab else None
        if window:
            cwd = window.child.current_cwd or window.child.cwd or ""
            last_cmd = getattr(window, "last_cmd_cmdline", "") or ""
            try:
                foreground = _leader_cmdlines(window)
            except Exception:
                foreground = None
            if foreground is None:                       # unusual pty state: use kitty's scan, rarely
                slow = True
                foreground = []
                for process in window.child.foreground_processes:
                    cmdline = process.get("cmdline") or []
                    if cmdline:
                        foreground.append(list(cmdline))
            result = (cwd, foreground, last_cmd)
    except Exception:
        pass
    if len(_AWI_CACHE) > 64:
        for k in [k for k, v in _AWI_CACHE.items() if now - v[0] > 10.0]:
            del _AWI_CACHE[k]
    _AWI_CACHE[tab_id] = (now, result, slow)
    return result


def _best_process_label(foreground: list[list[str]], last_cmd: str) -> str:
    labels = [_title_from_cmdline(cmdline) for cmdline in foreground]
    labels = [label for label in labels if label]

    # Editors and agent CLIs are the user-facing app, even when wrapped by trmw,
    # node, shell integration, or helper processes.
    for preferred in ("nvim", "vim", "hx", "Claude", "Codex"):
        if preferred in labels:
            return preferred

    if last_cmd:
        try:
            last_label = _title_from_cmdline(shlex.split(last_cmd))
            if last_label and last_label not in _GENERIC_TITLES:
                return last_label
        except ValueError:
            pass

    for label in labels:
        if label not in _GENERIC_TITLES:
            return label

    return labels[-1] if labels else ""


def _clean_visible_title(title: str) -> str:
    title = kittymux_place.clean(title)         # whatever the program in the window set: no control characters reach the screen
    if title.startswith("[") and "] " in title:
        title = title.split("] ", 1)[1]

    if title.startswith("!scratch"):
        return "scratch"

    title = _strip_spinner(title)
    title = title.replace("$HOME", "~")
    if "/" in title:
        title = title.rstrip("/").split("/")[-1] or title
    return title


_APP_TITLES = frozenset(_APP_LABELS) | _EDITOR_NAMES
_AGENT_FALLBACK = kittymux_agents.FALLBACK


def _agent_from_fg(foreground: list[list[str]]) -> tuple[str, int, str] | None:
    """(glyph, brand_rgb, name) for the foreground agent CLI, else None.
    brand_rgb is a plain 0xRRGGBB int — tag it with as_rgb() only at draw time."""
    for cmdline in foreground:
        name = kittymux_agents.agent_in(cmdline)
        if name:
            agent = kittymux_agents.AGENTS.get(name, _AGENT_FALLBACK)
            return agent.glyph, agent.brand, name
    return None


def _tool_glyph(foreground: list) -> str:
    """Quiet glyph for a recognised non-agent tool (editor, git, ssh, …), else ''."""
    name = kittymux_agents.tool_in(foreground)
    return kittymux_agents.TOOLS.get(name, "") if name else ""


def _agent_info(tab_id: int) -> tuple[str, int, str] | None:
    return _agent_from_fg(_active_window_info(tab_id)[1])


_PANES_JSON = (Path(os.environ.get("KITTYMUX_STATE",
               os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state"))
               + "/kittymux")) / f"panes-{os.getpid()}.json")
_SCAN_JSON = _PANES_JSON.with_name(f"scan-{os.getpid()}.json")
_PANES_CACHE: dict = {"mtime": (0.0, 0.0), "data": {}}
_STALE_AFTER = 15.0  # legacy arg of resolve_status; the watcher's verdict (kittymux_state) normally decides


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


@_per_pass
def _panes_state() -> dict:
    """Hook status (panes-<pid>.json) merged with the scanner's verdicts (scan-<pid>.json),
    re-read only when either file changed."""
    stamp = (_mtime(_PANES_JSON), _mtime(_SCAN_JSON))
    if stamp != _PANES_CACHE["mtime"]:
        _PANES_CACHE["data"] = kittymux_agents.merge_scan(_read_json(_PANES_JSON), _read_json(_SCAN_JSON))
        _PANES_CACHE["mtime"] = stamp
    return _PANES_CACHE["data"]


@_per_pass
def _close_ask(tab_id: int) -> str:
    """The close guard's short question for this tab, when one of its panes is asking; '' otherwise (and always when the guard never ran)."""
    guard = sys.modules.get("kittymux_closeguard")
    if guard is None:
        return ""
    try:
        tab = get_boss().tab_for_id(tab_id)
        return guard.short_for([w.id for w in tab.windows]) if tab is not None else ""
    except Exception:
        return ""


def _tab_verdict(tab_id: int) -> tuple[str, dict | None]:
    """(state, entry) for a tab: every pane rolled up (kittymux_agents.tab_verdict), plus the
    entry of the pane that decided it (its message says what the agent wants)."""
    try:
        tab = get_boss().tab_for_id(tab_id)
        window = _base_window(tab.active_window) if tab else None
        if window is None:
            return "", None
        has_agent = _agent_from_fg(_active_window_info(tab_id)[1]) is not None
        panes = _panes_state()
        state, wid = kittymux_agents.tab_verdict(panes, [w.id for w in tab.windows], window.id,
                                                 has_agent, time.monotonic(), _STALE_AFTER)
        return state, panes.get(wid)
    except Exception:
        return "", None


class _MiniMap(tuple):
    """Cells (char, fg_rgb, bg_rgb) of a tab's layout picture — a subtitle piece drawn as it is, colours and all."""


_STATE_TINT = {"working": "working", "waiting": "waiting", "limited": "waiting", "error": "alert"}


@_per_pass
def _pane_count(tab_id: int, fallback: int) -> int:
    try:
        return get_boss().tab_for_id(tab_id).windows.num_groups
    except Exception:
        return fallback


def _pane_map(tab_id: int, pal, cols: int):
    """A to-scale picture of a split tab's panes (one row of quadrant blocks), each pane tinted by its state, the focused
    pane brighter. None when the tab is not split or its geometry is unavailable."""
    try:
        tab = get_boss().tab_for_id(tab_id)
        boss = get_boss()
        groups = list(tab.windows.iter_all_layoutable_groups(only_visible=True))
        wins = [boss.window_id_map[g.main_window_id] for g in groups]
        if len(wins) < 2:
            return None
        width = 8 if cols >= 26 else 6
        grid = kittymux_deck.complete_minimap(tuple((g.main_window_id, g.geometry.left, g.geometry.top, g.geometry.right, g.geometry.bottom)
                                                   for g in groups), width, 1)
        if not grid:
            return None
        now = time.monotonic()
        panes = _panes_state()
        focused = tab.windows.active_group.main_window_id if tab.windows.active_group is not None else 0
        colors = {}
        for i, w in enumerate(wins):
            state = kittymux_agents.fresh_verdict(panes.get(str(w.id)), now)
            tint = getattr(pal, _STATE_TINT[state]) if state in _STATE_TINT else (
                kittymux_theme.blend(pal.done, pal.bg, 0.6) if state == "done" else kittymux_theme.blend(pal.fg, pal.bg, 0.32))
            if w.id == focused:
                tint = kittymux_theme.blend(pal.fg, tint, 0.28)
            elif i % 2:
                tint = kittymux_theme.blend(pal.bg, tint, 0.2)           # neighbours in one colour still read as two panes
            colors[w.id] = tint
        return _MiniMap((ch, colors[a], colors[b]) for ch, a, b in grid[0])
    except Exception:
        return None


def _pane_chips(tab_id: int, pal, active: bool) -> list[tuple[str, int]]:
    """Runs [(text, rgb)] for a split tab: each agent pane as its logo plus its state mark, e.g.
    `⠋  !` — so a question in a split you are not in is visible. [] when it has no agent panes."""
    try:
        tab = get_boss().tab_for_id(tab_id)
        chips = kittymux_agents.pane_chips(_panes_state(), [w.id for w in tab.windows], time.monotonic())
    except Exception:
        return []
    runs: list[tuple[str, int]] = []
    for name, state in chips:
        agent = kittymux_agents.AGENTS.get(name, _AGENT_FALLBACK)
        if runs:
            runs.append((" ", pal.faint))
        runs.append((agent.glyph, agent.brand if active else _mute(agent.brand, pal)))
        mark = "" if state == "idle" else _glyph(state)
        if mark:
            runs.append((mark, _state_color(state, pal)))
    return runs


def _agent_status(tab_id: int) -> str:
    """working | waiting | limited | done | idle | "" for the tab (all its panes). A scanner
    verdict (screen + hooks) wins; see kittymux_agents.resolve_status for the fallbacks."""
    return _tab_verdict(tab_id)[0]


def _agent_waiting(tab_id: int) -> bool:
    return _agent_status(tab_id) in kittymux_agents.NEEDS_YOU


_CHANGES_CACHE: dict = {"mtime": 0.0, "data": {}}


@_per_pass
def _changes_summary(wid: str) -> str:
    """`7 files +142 −30` for the finished run of window `wid` (cached by `kittymux checkpoint`; re-read only when the file changed), else ''. Takes the id, not the entry:
    the per-pass memo keys on its arguments, which must be hashable."""
    if not wid:
        return ""
    path = kittymux_changes.path_for(str(_PANES_JSON.parent), os.getpid())
    stamp = _mtime(Path(path))
    if stamp != _CHANGES_CACHE["mtime"]:
        _CHANGES_CACHE["data"], _CHANGES_CACHE["mtime"] = kittymux_changes.load(str(_PANES_JSON.parent), os.getpid()), stamp
    return kittymux_changes.format_summary((_CHANGES_CACHE["data"].get(wid) or {}).get("summary"))


_RISK: dict = {}


def _risk_table() -> dict:
    """Which flags switch each agent's approvals off (assets/agent-risk.json + the user's ~/.config/kittymux/risk.json), read once per config load."""
    if "table" not in _RISK:
        here = globals().get("__file__")
        shipped = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(here))), "assets", "agent-risk.json") if here else ""
        user = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "kittymux", "risk.json")
        _RISK["table"] = kittymux_launcher.load_risk(shipped, user)
    return _RISK["table"]


def _runs_without_approvals(info, foreground: list) -> bool:
    """True when the agent in this tab was started with one of its documented approval-bypass flags (a risk worth a glyph)."""
    if not info:
        return False
    argv = next((c for c in foreground if kittymux_agents.agent_in(c) == info[2]), [])
    return bool(kittymux_launcher.risk_of(_risk_table(), info[2], argv))


_USAGE_CACHE = (Path(os.environ["KITTYMUX_STATE"])
    if os.environ.get("KITTYMUX_STATE") else
    Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state")))
    / "kittymux") / "agent-usage.json"
_usage_state: list = [0.0, None]  # [checked_at, (provider, pct) | None]
_USAGE_SPAWN_AT = 0.0


@_per_pass
def _usage_alert() -> tuple[str, int] | None:
    """(provider, pct) of the worst cached quota window >= 85%, else None.
    Spawns a collector at most once a minute when the cache is stale; never
    blocks redraws."""
    global _USAGE_SPAWN_AT
    now = time.time()
    try:
        mtime = _USAGE_CACHE.stat().st_mtime
    except OSError:
        mtime = 0.0
    if now - mtime > 300 and now - _USAGE_SPAWN_AT > 60:
        _USAGE_SPAWN_AT = now
        try:
            subprocess.Popen(
                ["python3", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                         "kittymux_usagecollect.py"), "--collect-only"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass
    if now - _usage_state[0] > 15:
        _usage_state[0] = now
        worst = None
        try:
            data = json.loads(_USAGE_CACHE.read_text())
            for p in data.get("providers", []):
                for r in p.get("rows", []):
                    pct = int(r.get("pct", 0) or 0)
                    if pct >= 85 and (worst is None or pct > worst[1]):
                        worst = (str(p.get("name", "")), pct)
        except (OSError, ValueError):
            pass
        _usage_state[1] = worst
    return _usage_state[1]


def _tidy_title(title: str, agent: str | None, cwd: str) -> str:
    """What the row is CALLED (kittymux_titles): the task, or the project when the title is only a product name or an agent's reply."""
    if not title or not _features().get("titles", True):
        return title
    try:
        out = kittymux_titles.tidy(title, agent, _facts(cwd).project if cwd else "").text
    except Exception:
        return title
    return out or title


_UNCUT = 400                         # `_compact_title`'s limit when something later does the one and only cut (a word boundary, not mid-word)


def _shown_title(tab, limit: int, info, cwd: str) -> str:
    """The title a row draws, at most `limit` cells: with the `titles` switch on, the whole title is tidied FIRST (a clean-up must see the real text, not one
    already cut with an ellipsis) and cut ONCE, at a word; off, it is the old path exactly (`_compact_title` cuts, the agent prefix goes)."""
    agent = info[2] if info else None
    if not _features().get("titles", True):
        return kittymux_agents.strip_agent_prefix(_compact_title(tab, limit), agent)
    whole = kittymux_agents.strip_agent_prefix(_compact_title(tab, _UNCUT), agent)
    return kittymux_titles.shorten(_tidy_title(whole, agent, cwd), limit, _cells)


def _compact_title(tab: TabBarData, limit: int) -> str:
    title = _clean_visible_title(_title_of(tab))
    cwd, foreground, last_cmd = _active_window_info(tab.tab_id)
    process_label = _best_process_label(foreground, last_cmd)
    agent = _agent_from_fg(foreground)
    if agent and kittymux_agents.is_default_title(title, agent[2]):
        title = ""        # only the agent's own product name ("Claude Code" on a freshly resumed session): nothing about THIS conversation

    if process_label in _EDITOR_NAMES:
        cwd_name = _basename(cwd.rstrip("/")) if cwd else ""
        title = f"{process_label}:{cwd_name}" if cwd_name else process_label
    elif process_label in {"Claude", "Codex"}:
        if not title or title.lower() in _GENERIC_TITLES:
            cwd_name = _basename(cwd.rstrip("/")) if cwd else ""
            title = f"{process_label}:{cwd_name}" if cwd_name else process_label
        elif not title.lower().startswith(process_label.lower()):
            title = f"{process_label}: {title}"
    elif title:
        # Stale title: names an app that no longer owns the foreground.
        head = re.split(r"[:\s]", title.strip(), maxsplit=1)[0].lower()
        if head in _APP_TITLES and process_label.lower() != head:
            if process_label and process_label not in _GENERIC_TITLES:
                title = process_label
            elif cwd:
                title = _basename(cwd.rstrip("/"))
    if not title or title.lower() in _GENERIC_TITLES:
        cwd_name = _basename(cwd.rstrip("/")) if cwd else ""
        if agent and process_label and cwd_name:
            title = f"{process_label}:{cwd_name}"          # the logo says which agent; the title says where (the draw strips the prefix)
        else:
            title = process_label or cwd_name or "~"

    if title.lower() in {"zsh", "bash", "fish", "sh"}:
        title = _basename(cwd.rstrip("/")) if cwd else "~"

    return _truncate(title, limit)


def _git_anchor(cwd: str) -> tuple[str, str]:
    """(label, branch): project[:worktree]/inner-path inside a repo, else the ~ path.
    Reads .git/HEAD directly (kittymux_git) — no subprocess on the draw path."""
    return kittymux_git.label(cwd)


def _os_window_active_cwd(tab_id: int) -> str:
    # cwd of the active window in the OS window that owns this tab bar
    try:
        boss = get_boss()
        tab_obj = boss.tab_for_id(tab_id)
        tm = boss.os_window_map.get(tab_obj.os_window_id) if tab_obj else None
        active = tm.active_tab if tm else None
        window = _base_window(active.active_window) if active else None
        if window is None:
            return ""
        return window.child.current_cwd or window.child.cwd or ""
    except Exception:
        return ""


def _short_cwd(cwd: str, limit: int) -> str:
    return kittymux_git.short_path(cwd, None, limit)


def _title_limit(max_tab_length: int, index: int, session_name: str, is_active: bool,
                 marks_w: int) -> int:
    chrome = len(f"{index}:") + 1 + 3 + marks_w  # edge+icon column is always 3
    if index == 1:
        chrome += len(session_name) + 3

    budget = max(6, max_tab_length - chrome)
    if max_tab_length >= 42:
        preferred = 34 if is_active else 26
    elif max_tab_length >= 30:
        preferred = 28 if is_active else 22
    elif max_tab_length >= 22:
        preferred = 22 if is_active else 16
    elif max_tab_length >= 16:
        preferred = 16 if is_active else 12
    else:
        preferred = 12 if is_active else 8

    return max(6, min(preferred, budget))


# ── horizontal bar ───────────────────────────────────────────────────────────
def _draw_cwd_anchor(screen: Screen, tab_id: int, pal) -> None:
    cwd = _os_window_active_cwd(tab_id)
    if not cwd:
        return
    path, branch = _git_anchor(cwd)

    path = _truncate(path, 34)
    branch_label = _truncate(branch, 18) if branch else ""
    alert = _usage_alert()
    alert_text = f" ⚠ {alert[0]} {alert[1]}%" if alert else ""
    text_w = len(path) + 2  # leading space + icon + space
    if branch_label:
        text_w += len(branch_label) + 3  # '  ' + icon + ' '
    text_w += _cells(alert_text)

    right_x = screen.columns - text_w - 1
    if right_x - screen.cursor.x < 2:
        return
    screen.cursor.x = right_x
    screen.cursor.bold = False
    screen.cursor.bg = 0

    screen.cursor.fg = _rgb(pal.faint)
    screen.draw(" ")
    screen.cursor.fg = _rgb(pal.muted)
    screen.draw(" " + path)
    if branch_label:
        screen.cursor.fg = _rgb(pal.faint)
        screen.draw("  ")
        screen.cursor.fg = _rgb(pal.done)
        screen.draw(" " + branch_label)
    if alert:
        screen.cursor.fg = _rgb(pal.alert)
        screen.cursor.bold = True
        screen.draw(alert_text)


def _draw_horizontal(max_title_length, screen, tab, index, extra_data, pal) -> int:
    session_name = _compact_session_name(getattr(tab, "session_name", "") or "")

    # Session name prefix before the first tab
    mode = _kb_mode() if index == 1 else ""
    if index == 1 and mode:
        screen.cursor.bg = _rgb(pal.accent)
        screen.cursor.fg = _rgb(pal.bg)
        screen.cursor.bold = True
        screen.draw(f" {mode.upper()} ")
        screen.cursor.bold = False
        screen.cursor.bg = 0
        screen.draw(" ")
    elif index == 1:
        screen.cursor.bg = 0
        screen.cursor.fg = _rgb(pal.faint)
        screen.draw("[")
        screen.cursor.fg = _rgb(pal.info) if session_name != "—" else _rgb(pal.muted)
        screen.draw(session_name)
        screen.cursor.fg = _rgb(pal.faint)
        screen.draw("] ")
        _total, counts = _session_stats(tab)
        for text, color, bold in _attention_parts(counts, pal):
            screen.cursor.fg = _rgb(color)
            screen.cursor.bold = bold
            screen.draw(text)
        screen.cursor.bold = False

    last = extra_data.next_tab is None
    cwd, foreground, _last_cmd = _active_window_info(tab.tab_id)
    info = _agent_from_fg(foreground)
    state = _tab_state(tab)
    marks_w = 2 if state else 0
    title_limit = _title_limit(max_title_length, index, session_name, tab.is_active, marks_w)
    title = _shown_title(tab, title_limit, info, cwd)

    chip = _rgb(pal.surface_hi) if tab.is_active else 0
    screen.cursor.bg = chip
    x0 = screen.cursor.x
    screen.cursor.fg = _rgb(pal.accent) if tab.is_active else _rgb(pal.faint)
    screen.cursor.bold = False
    screen.draw(_RAIL if tab.is_active else " ")
    if info:
        glyph, brand, _name = info
        screen.cursor.fg = _rgb(brand if tab.is_active else _mute(brand, pal))
        screen.draw(glyph)
    else:
        tool = _tool_glyph(foreground)
        if tool:
            screen.cursor.fg = _rgb(pal.muted if tab.is_active else pal.faint)
            screen.draw(tool)
    if screen.cursor.x < x0 + 3:
        screen.cursor.x = x0 + 3

    asking = _close_ask(tab.tab_id)               # closing a busy agent asks here first (kittymux_closeguard): the question takes the title's place
    if asking:
        screen.cursor.fg = _rgb(pal.waiting)
        screen.cursor.bold = True
        screen.draw(f"{index}:{asking}")
    else:
        screen.cursor.fg = _rgb(pal.text) if tab.is_active else _rgb(pal.muted)
        screen.cursor.bold = tab.is_active
        screen.draw(f"{index}:{title}")
    screen.cursor.bold = False
    if _BAR_DUMP and not extra_data.for_layout:
        _dump_row(tab.tab_id, alert=asking)               # test hook
    if state:
        screen.cursor.fg = _rgb(_state_color(state, pal))
        screen.cursor.bold = state in kittymux_agents.NEEDS_YOU
        screen.draw(" " + _glyph(state))
        screen.cursor.bold = False
    screen.draw(" " if tab.is_active else "")

    if not last:
        screen.cursor.fg = _rgb(pal.line)
        screen.cursor.bg = 0
        screen.draw(" │ ")
    else:
        screen.cursor.bg = 0
        _draw_cwd_anchor(screen, tab.tab_id, pal)

    screen.cursor.bold = False
    return screen.cursor.x


# ── vertical bar ─────────────────────────────────────────────────────────────
def _paint_rows(screen: Screen, y0: int, n: int, bg: int) -> None:
    """Repaint n rows from y0 with `bg` (0 = the bar's default background).
    Kitty pre-fills a vertical tab's rows with kitty's own tab colours; we
    replace that so the palette is ours end to end."""
    screen.cursor.bg = bg
    for r in range(n):
        y = y0 + r
        if y >= screen.lines:
            break
        screen.cursor.x = 0
        screen.cursor.y = y
        screen.draw(" " * screen.columns)
    screen.cursor.x = 0
    screen.cursor.y = y0


def _paint_edges(screen: Screen, y0: int, n: int, bar: int, right: int) -> None:
    """Turn a full-width row fill into an inset card: the bar's colour back in column 0 and in the column just left
    of the divider (`right` - 1) through the bar's last column (kitty's own divider leaves that one to us), so the
    active tab reads as a block floating in the bar."""
    screen.cursor.bg = bar
    for r in range(n):
        y = y0 + r
        if y >= screen.lines:
            break
        screen.cursor.y = y
        for x in (0, *range(right - 1, screen.columns)):     # left margin; right margin through the bar's edge
            screen.cursor.x = x
            screen.draw(" ")
    screen.cursor.y = y0


SEP_COLS = 2        # the divider takes the bar's last two columns: content stays left of them
SEP_EIGHTS = 2      # each hairline is this many eighths of a cell wide (2 → ~4 px at a 15 px cell; ~8 px for the pair)
_LEFT_BLOCK = {1: "▏", 2: "▎", 3: "▍"}          # the left n/8 of a cell
_LEFT_REST = {1: "▉", 2: "▊", 3: "▋"}           # the left (8-n)/8 of a cell: painted in the fill colour it leaves the right n/8 to the background


def _sep_column(screen: Screen, y0: int, n: int, bg: int, pal, native: bool = False) -> None:
    """The divider between the bar and the panes: two full-height hairlines side by side — tone 700 at the bar's inner edge, tone 950
    right next to it (see kittymux_theme.shade). Cell N-2 holds the 700 line at its RIGHT edge (a left-(8-n)/8 block in the tab's fill
    over a 700 background), cell N-1 the 950 line at its LEFT edge (a left n/8 block on the pane background, so it reads as the pane's
    own edge). Both light up in the accent while the edge is being dragged. The mouse hit area is centred on the seam between them
    (kittymux_layout.in_grab_zone)."""
    if native:
        return          # kitty's own border renderer draws the divider (kittymux_barsize._borders_hook); the bar's last column stays blank
    hot = _bar_hot()
    inner = _rgb(pal.accent if hot else pal.sep_700)
    outer = _rgb(kittymux_theme.shade(pal.accent, 950) if hot else pal.sep_950)
    for r in range(n):
        y = y0 + r
        if y >= screen.lines:
            break
        screen.cursor.y = y
        screen.cursor.x = screen.columns - SEP_COLS
        screen.cursor.bg, screen.cursor.fg = inner, bg
        screen.draw(_LEFT_REST[SEP_EIGHTS])
        screen.cursor.bg, screen.cursor.fg = _rgb(pal.bg), outer
        screen.draw(_LEFT_BLOCK[SEP_EIGHTS])


# While a tab with OSC 9;4 progress is drawn: ((row, row + 1), x_from, x_to, None, line_colour): the hairline. Text drawn into those
# cells keeps the fill behind it instead of the row's colour (kittymux_progress). Reset by every _draw_vertical.
_fill: tuple | None = None


def _put(screen: Screen, x: int, text: str, fg: int, bold: bool = False) -> int:
    screen.cursor.x = x
    screen.cursor.fg = fg
    screen.cursor.bold = bold
    f = _fill
    if f and text and f[0][0] <= screen.cursor.y < f[0][1] and f[1] <= x < f[2]:
        split, cx = 0, x
        while split < len(text) and cx < f[2]:
            cx += max(0, wcswidth(text[split]))
            split += 1
        if f[3] is None:                                # progress hairline: underline the cells it covers
            screen.cursor.decoration, screen.cursor.decoration_fg = 1, f[4]
            screen.draw(text[:split])
            screen.cursor.decoration = 0
        else:
            bg = screen.cursor.bg
            screen.cursor.bg = f[3]
            screen.draw(text[:split])
            screen.cursor.bg = bg
        screen.draw(text[split:])
    else:
        screen.draw(text)
    return screen.cursor.x


def _tab_progress(tab) -> tuple[str, int] | None:
    try:
        return kittymux_progress.of_tab(tab, get_boss().window_id_map)
    except Exception:
        return None


def _tab_state(tab: TabBarData) -> str:
    """working | waiting | limited | done (any pane runs an agent) · unread (any other tab with fresh output) · ''."""
    st = _agent_status(tab.tab_id)
    if st:
        return "" if st == "idle" else st
    if tab.needs_attention or tab.has_activity_since_last_focus:
        return "unread"
    return ""


def _state_color(state: str, pal) -> int | None:
    """Calm palette: only `waiting` shouts; done recedes; unread is barely there."""
    return {
        "working": pal.working,
        "waiting": pal.waiting,
        "limited": pal.waiting,
        "error": pal.alert,
        "done": kittymux_theme.blend(pal.done, pal.bg, 0.65),
        "unread": pal.faint,
    }.get(state)


def _session_stats(tab: TabBarData) -> tuple[int, dict[str, int]]:
    """(tabs in the active session, {state: agent tabs in it}). The counts cover EVERY tab of the
    window — an agent in another session still asks for you."""
    try:
        boss = get_boss()
        tab_obj = boss.tab_for_id(tab.tab_id)
        tm = boss.os_window_map.get(tab_obj.os_window_id) if tab_obj else None
        if tm is None:
            return 0, {}
        active = tab.active_session_name
        total = sum(1 for t in tm.tabs if t.created_in_session_name == active)
        counts: dict[str, int] = {}
        for t in tm.tabs:
            st = _agent_status(t.id)
            if st in ("waiting", "limited", "error", "done"):
                counts[st] = counts.get(st, 0) + 1
        return total, counts
    except Exception:
        return 0, {}


_ROW_WORD_COLOR = {"working": "working", "waiting": "waiting", "done": "done", "limited": "waiting", "error": "alert"}


def _state_word(state: str, pal) -> tuple[str, int] | None:
    """The word that leads an agent row's second line, as Rex and the panel say it (kittymux_agents.STATE_WORDS), in its full state
    colour: (`Working`, working) · (`Needs you`, waiting) · (`Finished`, done) · (`Limited`/`Error`, alert). None for no agent, idle, unread."""
    role = _ROW_WORD_COLOR.get(state)
    word = kittymux_agents.STATE_WORDS.get(state, "")
    return (word, getattr(pal, role)) if role and word else None


_HEADER_WORDS = {"waiting": ("needs you", "need you"), "limited": ("limited", "limited"), "error": ("error", "errors"),
                 "done": ("finished", "finished")}


def _attention_words(counts: dict[str, int], pal) -> list[tuple[str, int, bool]]:
    """The header's counts said in words (`1 needs you`, `3 finished`), each in its state colour — what Rex's header says. The bar
    draws these when they fit whole and falls back to the glyph badges (`_attention_parts`) when they do not."""
    parts = []
    for state in ("waiting", "limited", "error", "done"):
        n = counts.get(state)
        if n:
            one, many = _HEADER_WORDS[state]
            parts.append((f"{n} {one if n == 1 else many}", _state_color(state, pal), state in kittymux_agents.NEEDS_YOU))
    return parts


def _attention_parts(counts: dict[str, int], pal) -> list[tuple[str, int, bool]]:
    """Right-aligned header badges, each with the SAME glyph and colour its tabs carry:
    `! 2` waiting, `⊘ 1` limited, `✕ 1` error, `✓ 3` finished unseen — (text, rgb, bold)."""
    parts = []
    for state in ("waiting", "limited", "error", "done"):
        if counts.get(state):
            parts.append((f"{_glyph(state)} {counts[state]}  ", _state_color(state, pal),
                          state in kittymux_agents.NEEDS_YOU))
    return parts


def _button(screen: Screen, y: int, rows: int, x0: int, width: int, glyph: str, pal) -> None:
    """The collapse/expand button: just the glyph, centred in its `width` cells (no fill — the hit area,
    kittymux_layout.in_toggle_zone, is invisible and a good deal bigger than the glyph)."""
    screen.cursor.y = y + (rows - 1) // 2
    screen.cursor.bg = _rgb(pal.bar)
    _put(screen, x0 + width // 2, glyph, _rgb(pal.text), True)


def _process_start() -> float:
    """When this kitty process started (epoch seconds), from /proc; 0.0 if unknown (→ no new glyphs)."""
    try:
        with open("/proc/self/stat") as f:
            ticks = int(f.read().rsplit(")", 1)[1].split()[19])
        with open("/proc/stat") as f:
            btime = next(int(line.split()[1]) for line in f if line.startswith("btime"))
        return btime + ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, StopIteration, IndexError):
        return 0.0


_MASCOT_OK: dict = {}


def _mascot_ready() -> bool:
    """Draw the mascot glyph only if this kitty has loaded the font that has it (see glyph_font_loaded)."""
    if "ok" not in _MASCOT_OK:
        fonts = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
        # the fingerprint of the font this kitty loaded lives in sys.modules: a config reload re-runs this file but must not forget it (see glyph_font_loaded)
        store = sys.modules.setdefault("_kittymux_font_rt", types.SimpleNamespace(remembered={})).remembered
        _MASCOT_OK["ok"] = kittymux_agents.glyph_font_loaded(os.path.join(fonts, "fonts", "kittymux-icons.ttf"), _process_start(), store)
    return _MASCOT_OK["ok"]


def _draw_header(screen: Screen, y: int, rows: int, cols: int, tab, pal, bar: int, compact: bool) -> None:
    """The first tab's header. Full bar: the session's name over `host · N tabs  ! 1`, and the collapse button at the right
    (a bare glyph; its hit area, kittymux_layout.in_toggle_zone, is a good deal larger).
    Rail: the expand button across the top, the attention badges under it."""
    total, counts = _session_stats(tab)
    screen.cursor.bg = bar
    if compact:
        # `»` on top, the attention badges underneath (the whole two-row header is the button)
        _button(screen, y, 1, 1, cols - 4, _EXPAND, pal)
        badge = " ".join(f"{_glyph(st)}{counts[st]}" for st in ("waiting", "limited", "error", "done") if counts.get(st))
        if badge and rows > 1:
            screen.cursor.y = y + 1
            screen.cursor.bg = bar
            _put(screen, 1, _fit(badge, cols - 3), _rgb(pal.waiting), True)
        return
    # Rex-style: the focused session's name, in full weight, over this machine and how many tabs (it said `TABS` / `N tabs`).
    name = _compact_session_name(getattr(tab, "active_session_name", "") or getattr(tab, "session_name", "") or "")
    unnamed = name == "—"                              # no session: the machine names the bar, the count sits underneath
    name = (_host() or "Tabs") if unnamed else name
    btn_x = cols - kittymux_layout.TOGGLE_CELLS
    mascot = _mascot_ready()
    room = btn_x - 3 - (2 if mascot else 0)
    screen.cursor.y = y
    if mascot:
        _put(screen, 1, kittymux_agents.MASCOT_GLYPH, _rgb(pal.text), True)
    _put(screen, 3 if mascot else 1, _fit(name, max(4, room)), _rgb(pal.text), True)
    info_y = y + (1 if rows > 1 else 0)
    parts = _attention_parts(counts, pal)
    badge_cells = sum(_cells(t) for t, _c, _b in parts)
    count_txt = (f"{_host()} · {total} tabs" if rows > 1 and not unnamed else f"{total} tabs") if total else ""
    x = 1
    screen.cursor.y = info_y
    screen.cursor.bg = bar
    words = _attention_words(counts, pal)
    end = btn_x - 1
    later = sum(2 + _cells(t.rstrip()) for t, _c, _b in parts[1:])        # the badges that would follow the first word
    if rows > 1 and count_txt and words and 1 + _cells(count_txt) + 3 + _cells(words[0][0]) + later <= end:
        # Rex's header line: `10 tabs · 1 needs you · 2 finished`, each count in its state colour, the most urgent first. What
        # does not fit in words stays a glyph badge (`✓ 2`), so no count is ever dropped.
        x = _put(screen, 1, count_txt, _rgb(pal.faint))
        rest = list(zip(words, parts))
        while rest:
            (text, color, bold), badge = rest[0]
            tail = sum(2 + _cells(b[0].rstrip()) for _w, b in rest[1:])
            if x + 3 + _cells(text) + tail > end:
                break
            x = _put(screen, x, " · ", _rgb(pal.faint))
            x = _put(screen, x, text, _rgb(color), bold)
            rest.pop(0)
        parts = [badge for _w, badge in rest]
        x += 2
    elif rows > 1 and count_txt:
        host_room = max(1, btn_x - 4 - badge_cells)   # the host, then the two-cell gap `_put` returns before the badges
        x = _put(screen, 1, _fit(count_txt, host_room), _rgb(pal.faint)) + 2
    elif rows == 1 and count_txt and room - _cells(name) - 2 >= _cells(count_txt):
        x = _put(screen, 1 + _cells(name) + 2, count_txt, _rgb(pal.faint)) + 2
    for text, color, bold in parts:
        if x + _cells(text) > btn_x - 1:
            break
        x = _put(screen, x, text, _rgb(color), bold)
    _button(screen, y, rows, btn_x, 3, _COLLAPSE, pal)


_HOST = ""


def _host() -> str:
    """This machine's short name, for the header's second line (Rex shows the host under the session)."""
    global _HOST
    if not _HOST:
        import socket
        # KITTYMUX_HOST names it instead (a recording: tools/record-demo.sh must not show the author's machine)
        _HOST = (os.environ.get("KITTYMUX_HOST") or socket.gethostname() or "this machine").split(".")[0]
    return _HOST


@_per_pass
def _native_edge(os_window_id: int) -> bool:
    return kittymux_barsize.native_edge_active(os_window_id)


def _draw_vertical(draw_data, screen, tab, index, extra_data, pal) -> int:
    global _fill
    _fill = None
    cols = screen.columns
    y0 = screen.cursor.y
    native = _native_edge(draw_data.os_window_id)
    sep_cols = 1 if native else SEP_COLS      # native divider: only a blank spacer column is left; the cell divider takes two
    # A slim rail (kittymux_layout "compact", ≤ 12 columns): one line per tab — logo,
    # a few title characters, status — no session header, no subtitle.
    compact = cols <= COMPACT_MAX_COLS
    # The first tab also draws the header: two rows (a comfortable click target for the collapse /
    # expand button) when the bar is tall enough, else one. The rail has one for its expand button too.
    want_header = index == 1
    hdr_rows = kittymux_layout.header_rows(screen.lines, draw_data.max_tab_title_lines, compact) if want_header else 0
    lines_avail = (hdr_rows + 1) if compact else min(max(1, draw_data.max_tab_title_lines),
                                                       screen.lines - y0)
    # Session folders (Rex's sidebar groups): where a tab's kitty session differs from the tab above it, a heading row
    # with that session's name goes first (`Other tabs` for tabs in no session). Tab 1 gets one too when its
    # session is not the focused session the header names. Drawn in the layout pass too, so kitty counts the row.
    label = None if compact or lines_avail < 3 else _group_label(index, tab, getattr(extra_data, "prev_tab", None))
    if label:
        _paint_rows(screen, y0, 1, _rgb(pal.bar))
        screen.cursor.y = y0
        _put(screen, 1, "\u2304 " + _fit(label, max(4, cols - 4 - sep_cols)), _rgb(pal.faint), True)
        screen.cursor.bold = False
        _sep_column(screen, y0, 1, _rgb(pal.bar), pal, native)
        y0 += 1
        screen.cursor.y = y0
        lines_avail -= 1
    active = tab.is_active
    # Full bar: the active tab is an inset card (one bar-coloured column each side, Rex-style), so content sits one
    # column further in: the waiting stripe at 0, the logo at 2, the title at 4. The rail keeps its tight layout.
    ins = 0 if compact else 1
    gx, tx = 1 + ins, 3 + ins

    cwd, foreground, _last_cmd = _active_window_info(tab.tab_id)
    info = _agent_from_fg(foreground)
    state = _tab_state(tab)
    state_fg = _state_color(state, pal)

    # insights beside the state glyph: how long it has been waiting / working / done-unseen (the scanner and this bar share one monotonic clock)
    verdict_entry = _tab_verdict(tab.tab_id)[1] or {}
    age = "" if compact else kittymux_agents.state_age(state, verdict_entry.get("ts_state"), time.monotonic(),
                                                       reset_at=verdict_entry.get("reset_at"), wall=time.time())
    risky = (not compact) and _runs_without_approvals(info, foreground)

    subtitle: list = []
    if compact:
        pass                                                 # the slim rail draws no subtitle: skip the folder/branch work (and the twin scan) altogether
    elif cwd and _features()["folder"]:
        subtitle.append((_place_piece(tab, cwd, pal, active, draw_data.os_window_id), pal.faint))
    else:                                                    # folder off: the line this bar always drew
        branch = _git_anchor(cwd)[1] if cwd else ""
        if branch:
            subtitle.append((f"{_ICON_BRANCH} {branch}", pal.muted if active else pal.faint))
        elif cwd:
            subtitle.append((f"{_ICON_FOLDER} {_short_cwd(cwd, 24)}", pal.muted if active else pal.faint))
        if subtitle and not extra_data.for_layout:
            _dump_row(tab.tab_id, legacy=True, pieces=[[subtitle[0][0], "legacy"]])
    # the folder line would only repeat a `~` title, so it hides — but only while the tab really is at home (a stale `~` title must not hide where it went)
    home_only = _clean_visible_title(_title_of(tab)).strip() == "~" and bool(cwd) and os.path.realpath(cwd) == os.path.realpath(os.path.expanduser("~"))
    place_is_folder = bool(subtitle) and all(isinstance(t, _Place) for t, _c in subtitle)
    if not compact and kittymux_bartext.show_program(info is not None, bool(subtitle), home_only, place_is_folder):
        subtitle = []
        # the app it runs, else the shell itself (the label skips shells: they are what every tab runs)
        program = kittymux_place.clean(_best_process_label(foreground, _last_cmd) or next(
            (_basename(c[0]).lstrip("-") for c in foreground or () if c), ""))
        if program:
            subtitle.append((program, pal.muted if active else pal.faint))
    pane_count = _pane_count(tab.tab_id, tab.num_windows)
    if pane_count > 1:
        pane_map = _pane_map(tab.tab_id, pal, cols)
        chips = [] if pane_map else _pane_chips(tab.tab_id, pal, active)
        # A count survives even when a narrow row cannot fit the map or its sampling loses a pane.
        subtitle.insert(0, (f"{pane_count}p", pal.faint))
        if pane_map or chips:
            subtitle.append((pane_map, pal.faint) if pane_map else (chips, pal.faint))
    msg = kittymux_agents.resolve_msg(_tab_verdict(tab.tab_id)[1], state)
    asking = _close_ask(tab.tab_id)               # closing a busy agent asks on this row first (kittymux_closeguard)
    if asking:
        msg = asking
    # Identity stays in its own row even when an alert arrives. The title's state glyph
    # remains visible when the height cap leaves no room for the separate alert row.
    if msg and hdr_rows > 1 and not compact:
        hdr_rows = 1
    if state == "done" and not compact:
        done_text = _changes_summary(str((_tab_verdict(tab.tab_id)[1] or {}).get("wid", "")))
        if done_text and done_text != "no changes":
            subtitle.insert(0, (done_text, pal.done))   # a finished tab says what the agent changed
    word = None if compact else _state_word(state, pal)
    if word:
        subtitle.insert(0, word)              # Rex's second line: the state in words leads, the place follows
    if _BAR_DUMP and not extra_data.for_layout:
        _dump_row(tab.tab_id, word=word[0] if word else "")
    if risky:
        subtitle.insert(0, ("⚠", pal.alert))  # started with its approvals off: visible without opening anything

    header = hdr_rows > 0
    want_sub = lines_avail >= hdr_rows + 2 and bool(subtitle) and not compact
    want_alert = bool(msg) and not compact and lines_avail >= hdr_rows + 1 + int(want_sub) + 1
    n_rows = hdr_rows + 1 + int(want_sub) + int(want_alert)
    n_rows = min(n_rows, lines_avail)

    bar = _rgb(pal.bar)
    row_bg = _rgb(pal.surface_hi) if active else bar
    mode = _kb_mode() if header else ""
    if header:
        # the header never takes the tab's fill; an armed keyboard mode (leader) turns
        # it into an accent block so you always know you're in it
        _paint_rows(screen, y0, hdr_rows, _rgb(pal.accent) if mode else bar)
        _paint_rows(screen, y0 + hdr_rows, n_rows - hdr_rows, row_bg)
    else:
        _paint_rows(screen, y0, n_rows, row_bg)
    if active and not compact:                       # the card: the bar's colour back at both edges
        _paint_edges(screen, y0 + hdr_rows, n_rows - hdr_rows, bar, cols - sep_cols)
    # OSC 9;4 progress: the percent in the tab number's place, coloured only when it needs you (paused) or failed. No fill: a
    # tinted block across the card read as a glitch next to the state colours (wave 3.1).
    progress = None if compact else _tab_progress(tab)
    if progress:
        p_state, p_pct = progress
        x_from, x_to = 1, cols - sep_cols - ins
        k = kittymux_progress.fill_cells(x_to - x_from, p_state, p_pct)
        tint = {"error": pal.alert, "paused": pal.waiting}.get(p_state, pal.accent)
        if k:
            # a hairline under the card's last line (a coloured underline), not a tinted block: a block read as a second
            # selection; the accent's one meaning is "where you are", so progress is a thin line, as in the deck and the shell
            last = min(y0 + n_rows, screen.lines) - 1
            screen.cursor.bg = row_bg
            screen.cursor.x, screen.cursor.y = x_from, last
            screen.cursor.decoration, screen.cursor.decoration_fg = 1, _rgb(tint)
            screen.draw(" " * k)
            screen.cursor.decoration = 0
            _fill = ((last, last + 1), x_from, x_from + k, None, _rgb(tint))
    if index == 1 and not extra_data.for_layout:
        # one full-height separator line, drawn once; each tab re-asserts its rows
        _sep_column(screen, 0, screen.lines, bar, pal, native)

    y = y0
    if header and mode:
        screen.cursor.y = y
        screen.cursor.bg = _rgb(pal.accent)
        badge = f" {mode.upper()} "
        x = _put(screen, 0, badge, _rgb(pal.bg), True)
        _put(screen, x + 1, kittymux_launcher.mode_hint(mode, max(0, cols - x - 2)), _rgb(pal.bg))
        y += hdr_rows
    elif header:
        _draw_header(screen, y, hdr_rows, cols, tab, pal, bar, compact)
        y += hdr_rows

    # Title row: [rail][glyph][space] title ............ dot
    screen.cursor.bg = row_bg
    screen.cursor.y = y
    # rail: accent on the active tab; a waiting tab keeps a stripe in the waiting colour
    stripe = state in kittymux_agents.NEEDS_YOU and not active
    rail = stripe or (active and compact)
    if rail or not (active and not compact):             # the card's left edge (column 0) stays the bar's colour
        _put(screen, 0, _RAIL if rail else " ",
                 _rgb(pal.waiting if stripe else pal.accent))          # limited too: one colour for "needs you", alert is for errors
    if info:
        glyph, brand, _n = info
        _put(screen, gx, glyph, _rgb(brand if active else _mute(brand, pal)))
    elif _tool_glyph(foreground):
        _put(screen, gx, _tool_glyph(foreground), _rgb(pal.muted if active else pal.faint))
    elif not compact:
        _put(screen, gx, _ICON_SHELL, _rgb(pal.muted if active else pal.faint))
    title_room = cols - tx - 1 - sep_cols - ins
    prog_label = ""
    if progress and not want_sub and not compact:
        prog_label = kittymux_progress.label(*progress)
        title_room -= _cells(prog_label) + 1      # the percent sits left of the age and the state glyph
    if age and state_fg is not None and cols >= 6:
        title_room -= _cells(age) + 1             # the age sits just left of the state glyph
    if compact:
        # the slim rail is icons only: the logo (or tool glyph), the tab number, the state mark — no title
        if not info and not _tool_glyph(foreground):
            _put(screen, 1, "›", _rgb(pal.faint))
        hue = _tab_hue(cwd, pal)
        number = pal.muted if active else pal.faint
        if hue is not None:                                  # the rail has no room for a name: the project's hue is its only cue
            number = hue if active else kittymux_theme.blend(hue, pal.bar, 0.6)
        _put(screen, 3, str(index), _rgb(number))
    elif title_room >= 3:
        title = _shown_title(tab, max(4, title_room), info, cwd)
        title = title if _features().get("titles", True) else _fit(title, title_room)
        if title_room >= 4:                              # three cells keep the tilde: `Home` would lose its last letter under the mark
            title = kittymux_bartext.display_title(title)  # the home folder by name, not a bare tilde
        _put(screen, tx, title,
             _rgb(pal.text) if active else _rgb(pal.muted), bold=active)
        if _BAR_DUMP and not extra_data.for_layout:
            _dump_row(tab.tab_id, title=title)                    # test hook: the title row as drawn
    if age and state_fg is not None and cols >= 6:
        _put(screen, cols - 1 - sep_cols - ins - 1 - _cells(age), age, _rgb(state_fg if state in kittymux_agents.NEEDS_YOU else pal.faint),
             bold=state in kittymux_agents.NEEDS_YOU)
    if state_fg is not None and cols >= 6:
        # full bar: state mark at the right edge; rail: tucked right after the number so the row reads as one cluster
        _put(screen, 5 if compact else cols - 1 - sep_cols - ins, _glyph(state), _rgb(state_fg),
             bold=state in kittymux_agents.NEEDS_YOU)
    if prog_label:
        idx_fg = {"error": pal.alert, "paused": pal.waiting}.get(progress[0], pal.text if active else pal.muted)
        glyph_x = cols - 1 - sep_cols - ins
        age_cells = (_cells(age) + 1) if age and state_fg is not None and cols >= 6 else 0
        _put(screen, glyph_x - age_cells - _cells(prog_label), prog_label, _rgb(idx_fg))
    title_y = y

    if want_sub and n_rows > (2 if header else 1):
        y += 1
        screen.cursor.bg = row_bg
        screen.cursor.y = y
        if stripe:
            _put(screen, 0, _RAIL, _rgb(pal.waiting))
        idx, idx_fg = str(index), pal.faint
        if progress:
            idx = kittymux_progress.label(*progress)
            idx_fg = {"error": pal.alert, "paused": pal.waiting}.get(progress[0], pal.text if active else pal.muted)
        _put(screen, cols - sep_cols - ins - _cells(idx), idx, _rgb(idx_fg))
        room = cols - tx - 1 - _cells(idx) - sep_cols - ins
        # The state word (waiting/working) outranks the branch/path: reserve
        # its room first and give the rest to the leading pieces.
        tail = [p for p in subtitle if isinstance(p[0], str) and p[0] in ("working", "waiting")]
        lead = [p for p in subtitle if p not in tail]
        reserve = sum(_cells(t) + 2 for t, _c in tail)
        x = tx
        for i, (text, color) in enumerate(lead):
            sep = "  " if i else ""
            avail = room - (x - tx) - reserve - _cells(sep)
            if avail <= 1:
                break
            if isinstance(text, _MiniMap):                   # the layout picture: cells with their own fg AND bg
                if len(text) <= avail:
                    x = _put(screen, x, sep, _rgb(color))
                    for ch, fg, bg in text:
                        screen.cursor.x, screen.cursor.fg, screen.cursor.bg = x, _rgb(fg), _rgb(bg)
                        screen.draw(ch)
                        x += 1
                    screen.cursor.bg = row_bg
                continue
            if isinstance(text, _Place):                     # the folder line: laid out to the room that is really left —
                # `avail` already has this piece's separator taken off; what is drawn AFTER it (the layout picture, pane
                # chips, "N panes") keeps its cells unless that would squeeze the folder line out
                place_room = kittymux_place.place_room(avail, [_piece_cells(p[0]) for p in lead[i + 1:]])
                runs = kittymux_place.layout(text.facts, place_room, icon=_ICON_FOLDER, branch_icon=_ICON_BRANCH,
                                             hide_project=text.hide, hide_worktree=text.hide_wt, cells=_cells)
                if runs:
                    x = _put(screen, x, sep, _rgb(color))
                    for run, role in runs:
                        fg, bold = text.style[role]
                        x = _put(screen, x, run, _rgb(fg), bold)
                    screen.cursor.bold = False               # never leave bold on the cursor for what is drawn next (the divider)
                    if not extra_data.for_layout:
                        _dump_row(tab.tab_id, legacy=False, pieces=[[r, k] for r, k in runs], emphasised=text.emphasised,
                                  hue=text.hue, hidden=text.hide, hidden_wt=text.hide_wt, avail=avail, room=place_room)
                continue
            if isinstance(text, list):                       # pane chips: coloured runs, drawn whole or not at all
                if sum(_cells(t) for t, _c in text) <= avail:
                    x = _put(screen, x, sep, _rgb(color))
                    for run, run_color in text:
                        x = _put(screen, x, run, _rgb(run_color))
                continue
            x = _put(screen, x, sep + _fit(text, avail), _rgb(color))
        for text, color in tail:
            sep = "  " if x > tx else ""
            avail = room - (x - tx) - _cells(sep)
            if avail >= _cells(text):
                x = _put(screen, x, sep + text, _rgb(color))

    _sep_column(screen, y0, hdr_rows, bar, pal, native)                     # the header rows never take the tab's fill
    _sep_column(screen, y0 + hdr_rows, n_rows - hdr_rows, bar if (active and not compact) else row_bg, pal, native)

    last_row = y if want_sub else title_y
    if want_alert:
        last_row += 1
        screen.cursor.y, screen.cursor.bg = last_row, row_bg
        if stripe:
            _put(screen, 0, _RAIL, _rgb(pal.waiting))
        _put(screen, tx, _fit(kittymux_place.clean(msg), max(1, cols - tx - 1 - sep_cols - ins)), _rgb(pal.waiting if asking else state_fg), True)
        screen.cursor.bold = False
        if not extra_data.for_layout:
            _dump_row(tab.tab_id, alert=kittymux_place.clean(msg))
    elif _BAR_DUMP and not extra_data.for_layout:
        _dump_row(tab.tab_id, alert="")                   # test hook: an alert that went away is gone from the dump too
    # Tabs are separated by their blank row alone (no hairline): spacing, not rules, as in Rex's sidebar.
    if extra_data.next_tab is not None and not extra_data.for_layout and last_row + 1 < screen.lines:
        _sep_column(screen, last_row + 1, 1, bar, pal, native)

    # Leave the cursor on the last used row (kitty measures height from it),
    # and never leak our colours into kitty's later erase/draw calls.
    screen.cursor.y = last_row
    screen.cursor.bg = bar
    screen.cursor.fg = 0
    screen.cursor.bold = False
    _fill = None
    return screen.cursor.x


# ── the pixel tab bar (the pxbar switch, plan 015) ───────────────────────────
# The bar is a picture (kittymux_barpx) kitty shows as the OS window's background image; these cells stay blank in the
# default background so it shows through. Every row comes from the same helpers the cell bar uses.


@_per_pass
def _pxbar_on() -> bool:
    try:
        return kittymux_switches.enabled("pxbar")
    except Exception:
        return False


def _agent_label(name: str) -> str:
    """An agent's name on a row: the bar's short label where it has one ("Claude"), else the product's own ("Antigravity")."""
    return _APP_LABELS.get(name) or kittymux_agents.product_label(name)


def _px_row(tab, pal) -> "kittymux_groups.Row":
    cwd, foreground, _last_cmd = _active_window_info(tab.tab_id)
    info = _agent_from_fg(foreground)
    state = _tab_state(tab)
    entry = _tab_verdict(tab.tab_id)[1] or {}
    age = kittymux_agents.state_age(state, entry.get("ts_state"), time.monotonic(),
                                    reset_at=entry.get("reset_at"), wall=time.time())
    title = kittymux_bartext.display_title(_shown_title(tab, 80, info, cwd))
    facts = _facts(cwd) if cwd else None
    mark, tint, path = "", None, ""
    if info:
        _glyph_, brand, name = info
        mark, tint = kittymux_agents.brand_of(name), brand
        if not title or (facts and title.lower() == facts.project.lower()) or (cwd and title == os.path.basename(os.path.realpath(cwd))):
            title = _agent_label(name)                             # no task title yet: the agent, not the folder the label already names
    else:
        tool = kittymux_agents.tool_in(foreground)
        mark = kittymux_agents.TOOL_MARKS.get(tool or "", "")
        tint = kittymux_agents.TOOL_TINTS.get(mark)
        if tool and facts and title and _features().get("titles", True):
            # Strip redundant `:project` / ` - project` suffix (e.g. `nvim:kitsunesnipe` under group `kitsunesnipe`)
            title = kittymux_bartext.strip_project_suffix(title, facts.project)
            if cwd:                                     # `nvim:t3-f159fd72-983b…` in a worktree: the folder is the row's place, not its name
                title = kittymux_bartext.strip_project_suffix(title, os.path.basename(os.path.realpath(cwd)))
        if not tool:
            # a plain shell says what it runs, and only where it is INSIDE its project: the group label already names it
            shell = next((_basename(c[0]).lstrip("-") for c in foreground or () if c), "") or "shell"
            home = os.path.realpath(os.path.expanduser("~"))
            if not title or title in ("~", "Home") or (facts and title.lower() == facts.project.lower()) \
                    or (cwd and title == os.path.basename(os.path.realpath(cwd))) or (cwd and os.path.realpath(cwd) == home):
                title = shell
            if facts:
                path = "/".join(p for p in (facts.worktree, facts.inner) if p)
    ask = kittymux_place.clean(_close_ask(tab.tab_id) or "")          # the close guard asking on this row comes first
    msg = ask or kittymux_place.clean(kittymux_agents.resolve_msg(entry or None, state) or "")
    meta, tone = "", ""
    if state == "waiting":
        meta, tone = msg, "waiting"
    elif state == "error":
        meta, tone = msg or "Failed", "alert"
    elif state == "limited":
        meta, tone = msg or "Usage limit", "waiting"
    elif state == "working" and ask:
        meta, tone, age = ask, "waiting", ""
    elif state == "working":
        doing = kittymux_place.clean(entry.get("activity") or "")      # what it is doing (plan 016 §2), else the state word
        meta, tone, age = (doing or "Working") + (f" · {age}" if age else ""), "working", ""
    elif state == "done":
        summary = _changes_summary(str(entry.get("wid", "")))
        meta, tone = (summary, "diff") if summary and summary != "no changes" else ("", "")
    stack = _px_stack(tab.tab_id, mark)
    if not info and stack:                   # a shell in front of an agent: the agent that matters most leads the tile
        lead = stack[0]
        mark, stack = lead, stack[1:]
        who = next((n for n in kittymux_agents.AGENTS if kittymux_agents.brand_of(n) == lead), "")
        tint = kittymux_agents.AGENTS[who].brand if who else None
        if who and path is not None and not kittymux_agents.tool_in(foreground):
            title = _agent_label(who)                                # the shell in front said "sh": name the agent that leads
    return kittymux_groups.Row(
        tab_id=tab.tab_id, title=title, project=_px_project(facts), branch=facts.branch if facts else "",
        state=state, active=bool(tab.is_active), mark=mark, tint=tint, meta=meta, meta_tone=tone,
        age=age if state in ("waiting", "limited", "done") or (info and state in ("", "idle")) else "", path=path,
        progress=_tab_progress(tab), stack=stack, phase=_px_phase(state),
        muted=str(entry.get("wid", "")) in _px_mutes())


@_per_pass
def _px_mutes() -> frozenset:
    """The muted windows of this kitty (`kittymux mute`), read once per pass: a muted agent stays listed, never needs you."""
    try:
        import kittymux_quiet
        return frozenset(kittymux_quiet.load_mutes(kittymux_features.state_dir(), os.getpid()))
    except Exception:
        return frozenset()


def _px_project(facts) -> str:
    """A group's label: the project, or "home" for tabs in your home folder (a lone "~" reads as a glitch), "other" without a folder."""
    if not facts:
        return "other"
    return "home" if facts.project in ("~", "") else facts.project


def _px_phase(state: str) -> int:
    """The pixel bar's working mark stays still (phase 0), so nothing redraws just to animate it."""
    return 0


_STACK_ORDER = {"waiting": 0, "limited": 1, "error": 2, "working": 3, "done": 4}


def _px_stack(tab_id: int, lead_mark: str) -> tuple:
    """The marks of the agents in this tab's OTHER panes, the one that needs you first: the badge on the row's tile.
    A shell beside an agent adds nothing; a tab with one pane has no badge."""
    try:
        t = get_boss().tab_for_id(tab_id)
        wins = list(t) if t is not None else []
        if len(wins) < 2:
            return ()
        import kittymux_closeguard
        active = t.active_window.id if t.active_window is not None else 0
        found = []
        for wid, (st, agent) in kittymux_closeguard.window_states(wins).items():
            mark = kittymux_agents.brand_of(agent) if agent else ""
            if mark and int(wid) != active:
                found.append((_STACK_ORDER.get(st, 9), mark))
        return tuple(m for _o, m in sorted(found))
    except Exception:
        return ()


def _draw_px(draw_data, screen, tab, index, extra_data, pal) -> int:
    osw = draw_data.os_window_id
    if index == 1 and not extra_data.for_layout:
        try:
            tm = get_boss().os_window_map.get(osw)
            if tm is not None and not kittymux_barsize.bar_shown(tm):
                # kitty's TabBar.update draws a hidden bar too (refresh_bar on every agent state change, an OSC 11
                # background change): publishing here would put the picture back behind the terminal as a ghost sidebar
                if kittymux_pxbar.active(osw):
                    kittymux_pxbar.clear(osw)
            else:
                rows = [_px_row(t, pal) for t in tm.tab_bar_data] if tm is not None else []
                groups = kittymux_groups.group(rows, expanded=kittymux_pxbar.expanded())
                kittymux_pxbar.prune_expanded(g.project for g in groups)
                groups.extend(kittymux_groups.rex_groups(kittymux_pxbar.rex_hosts()))
                kittymux_pxbar.publish(osw, groups, pal, _host(), animate=False)
        except Exception:
            _log_exception(tab, index)
            _MEMO[("px_failed", osw)] = True              # this pass draws the cell bar: never a blank bar behind a bug
            kittymux_pxbar.clear(osw)
    if _MEMO.get(("px_failed", osw)):
        return _draw_vertical(draw_data, screen, tab, index, extra_data, pal)
    screen.cursor.bg = 0                                  # the default background: the picture shows through
    screen.cursor.fg = 0
    screen.cursor.x = 0
    screen.draw(" " * screen.columns)
    return screen.cursor.x


# ── tabs.json ────────────────────────────────────────────────────────────────
# The scanner writes it (kittymux_scan → kittymux_tabsnap), for every kitty whether or not its bar is
# drawing; the bar no longer does. A trailing timer armed by the old writer before a hot reload can
# still fire into this module: it does nothing.


def _tabs_flush(timer_id) -> None:
    """Left for a timer armed before the reload. tabs.json is the scanner's now."""
    return None


# ── entry point ──────────────────────────────────────────────────────────────
_PROFILE = os.environ.get("KITTYMUX_PROFILE") == "1"     # opt-in: per-draw timing → tab_bar-profile.log
_prof = {"n": 0, "total": 0.0, "max": 0.0, "since": 0.0}


def _profile_record(elapsed: float) -> None:
    try:
        p = _prof
        p["n"] += 1
        p["total"] += elapsed
        p["max"] = max(p["max"], elapsed)
        now = time.monotonic()
        if p["since"] == 0.0:
            p["since"] = now
        if p["n"] >= 200:
            _ERR_LOG.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            plog = _ERR_LOG.parent / "tab_bar-profile.log"
            if plog.exists() and plog.stat().st_size > 64 * 1024:
                plog.write_text("")
            with os.fdopen(os.open(plog, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as f:
                f.write(f"draw_tab calls={p['n']} avg_ms={p['total'] / p['n'] * 1000:.3f} "
                        f"max_ms={p['max'] * 1000:.3f} calls_per_sec={p['n'] / max(now - p['since'], 1e-6):.1f}\n")
            p.update(n=0, total=0.0, max=0.0, since=0.0)
    except Exception:
        pass


def draw_tab(
    draw_data: DrawData,
    screen: Screen,
    tab: TabBarData,
    before: int,
    max_title_length: int,
    index: int,
    is_last: bool,
    extra_data: ExtraData,
) -> int:
    if not _PROFILE:
        return _draw_tab(draw_data, screen, tab, before, max_title_length, index, is_last, extra_data)
    t0 = time.perf_counter()
    try:
        return _draw_tab(draw_data, screen, tab, before, max_title_length, index, is_last, extra_data)
    finally:
        _profile_record(time.perf_counter() - t0)


def _draw_tab(
    draw_data: DrawData,
    screen: Screen,
    tab: TabBarData,
    before: int,
    max_title_length: int,
    index: int,
    is_last: bool,
    extra_data: ExtraData,
) -> int:
    x0, y0 = screen.cursor.x, screen.cursor.y
    try:
        kittymux_scan.ensure_started()          # idempotent: a no-op once the timer runs
        if index == 1:
            _new_pass()                          # a new redraw pass starts at tab 1: nothing memoised before it is reused
        _remember_progress(tab)                  # every tab, including the rail: the panel reads this file, the bar does not have to draw the fill
        pal = _palette(draw_data)
        attached = draw_data.tab_bar_edge in ("left", "right") and _attached()
        px = draw_data.tab_bar_edge == "left" and _pxbar_on() and not attached      # the client covers the bar: one sidebar, not two
        if index == 1 and not extra_data.for_layout and not px and kittymux_pxbar.active(draw_data.os_window_id):
            kittymux_pxbar.clear(draw_data.os_window_id)          # switch off, client attached, or the bar left the left edge
        if attached:
            end = _draw_attached(draw_data, screen, tab, index, extra_data, pal)
        elif px:
            end = _draw_px(draw_data, screen, tab, index, extra_data, pal)
        elif draw_data.tab_bar_edge in ("left", "right"):
            if _BAR_DUMP and not extra_data.for_layout:
                _dump_row(tab.tab_id, attached=False)
            end = _draw_vertical(draw_data, screen, tab, index, extra_data, pal)
        else:
            end = _draw_horizontal(max_title_length, screen, tab, index, extra_data, pal)
        screen.cursor.bold = False
        return end
    except Exception:
        # Never let a bug turn the whole bar into kitty's anonymous fallback. Record
        # the traceback (kitty's own stderr is usually /dev/null) and draw a plain but
        # still readable tab so the bar degrades gracefully.
        _log_exception(tab, index)
        screen.cursor.x, screen.cursor.y = x0, y0
        return _draw_safe(draw_data, screen, tab, index, max_title_length)


_ERR_LOG = Path(os.environ.get("KITTYMUX_STATE") or (
    os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")) + "/kittymux") / "tab_bar-error.log"
_ERR_SEEN: dict = {}


_ERR_DEDUPE = float(os.environ.get("KITTYMUX_ERR_DEDUPE", "60"))     # seconds; tests set 0 to see every repeat


def _log_exception(tab, index: int) -> None:
    """Append the current traceback to tab_bar-error.log (deduplicated, bounded)."""
    try:
        import traceback
        text = traceback.format_exc()
        key = text.strip().splitlines()[-1] if text.strip() else ""
        import kittymux_bounded
        if kittymux_bounded.seen_within(_ERR_SEEN, key, time.monotonic(), _ERR_DEDUPE):
            return
        _ERR_LOG.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if _ERR_LOG.exists() and _ERR_LOG.stat().st_size > 64 * 1024:
            _ERR_LOG.write_text("")
        fd = os.open(_ERR_LOG, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%F %T')} pid={os.getpid()} tab={index} "
                    f"active={getattr(tab, 'is_active', '?')}\n{text}\n")
    except Exception:
        pass


def _draw_safe(draw_data, screen, tab, index: int, max_title_length: int) -> int:
    """Last-resort renderer: numbered title in the tab's own kitty colours. Cannot
    depend on anything the main renderer uses."""
    try:
        screen.cursor.bg = as_rgb(int(draw_data.tab_bg(tab)))
        screen.cursor.fg = as_rgb(int(draw_data.tab_fg(tab)))
        screen.cursor.bold = bool(tab.is_active)
        room = max(4, min(max_title_length, screen.columns - 2))
        text = f" {index}:{' '.join(_title_of(tab).split())}"
        screen.draw(text[:room] + ("…" if len(text) > room else "") + " ")
        screen.cursor.bold = False
        return screen.cursor.x
    except Exception:
        return screen.cursor.x
