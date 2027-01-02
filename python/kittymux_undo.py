"""Undo close: a closed tab or pane keeps running, out of sight, for a moment, and comes back as the very same program in the same place.

kitty can take a window out of its tab without ending it (`detach_window`, what moving a pane to another tab uses): the program, its terminal and
its scrollback go on. A close of ours puts it there instead (`close_tab`, `close_pane`), after every question. When its time is up it is closed
the ordinary way, so kittymux_ending ends what ran in it. Closing its OS window or kitty ends it at once.

Nothing runs here unseen: the sidebar has one row for the newest (`row`), the palette and `kirx undo list` name each one (`items`, the file
closed-<kitty>.json). One timer, for the one that goes first; none when nothing was closed.

Not kept: what closes by itself or through `kitty @`, an overlay, a dock and a pane that has docks, a view of this computer's Rex server (it has
its own undo), and the last tab of an OS window. A view of another machine is kept: only the view ends when its time is up, never what it shows.
State lives in sys.modules["_kittymux_undo_rt"]; each entry holds kitty's own Tab and Window objects."""
from __future__ import annotations

import json
import os
import sys
import time
import types

SETTING = "undo-close"
SECONDS = {"30s": 30, "1m": 60, "5m": 300, "off": 0}
MOST = 10                        # kept at once; the oldest goes first
LONGEST = 1 << 20                # of the list that another kitty left: ten tabs need a few kB
_RT = sys.modules.setdefault("_kittymux_undo_rt", types.SimpleNamespace(kept=[], timer=None, number=0, asked=False))


# ── closing ───────────────────────────────────────────────────────────────────
def seconds() -> int:
    import kittymux_switches
    return SECONDS.get(kittymux_switches.choice(SETTING)[0], 0)


def close_tab(boss, tab) -> None:
    """Close a tab; every question is answered. Instead of `boss.close_tab_no_confirm`."""
    _RT.asked = False
    if not _keep(boss, tab, None):
        boss.close_tab_no_confirm(tab)


def close_pane(boss, window) -> None:
    """Close a pane. Instead of `boss.mark_window_for_close`."""
    tab = window.tabref()
    if tab is None or not _keep(boss, tab, window):
        boss.mark_window_for_close(window)


def took(boss, window) -> bool:
    """`Boss.mark_window_for_close` is about to run (kittymux_ending). True when a person asked kitty itself for it and it is kept instead."""
    if not _RT.asked:
        return False
    _RT.asked = False
    tab = window.tabref()
    return tab is not None and _keep(boss, tab, window)


def _asked(original):
    """Around kitty's own close actions and the answers to its own questions: what they close was asked for by a person, not by `kitty @`."""
    def by_a_person(boss, *args, **how):
        _RT.asked = True
        try:
            return original(boss, *args, **how)
        finally:
            _RT.asked = False
    by_a_person.__name__ = getattr(original, "__name__", "")          # kittymux_ask tells a question by who wants its answer
    return by_a_person


def _tab(original):
    def close_tab_no_confirm(boss, tab):
        if _RT.asked:
            _RT.asked = False
            if _keep(boss, tab, None):
                return None
        return original(boss, tab)
    return close_tab_no_confirm


def _keep(boss, tab, window) -> bool:
    """Take a tab, or one pane of it, out of sight. False when it has to be closed the ordinary way, and then nothing was changed."""
    try:
        tm, stay = tab.tab_manager_ref(), seconds()
        window = taken(tab, window)
        if not stay or tm is None or tab not in tm.tabs or not _may(boss, tm, tab, window):
            return False
        entry = types.SimpleNamespace(number=_RT.number + 1, what="tab" if window is None else "pane", name=_name(tab, window), os_window=tm.os_window_id, tab=tab,
                                      until=time.monotonic() + stay, closed=time.time(), ending=False, windows=(), group=None, index=0, tree=None, layout="",
                                      agent=_agent(tab if window is None else [window]))
    except Exception:
        _log()
        return False
    _RT.number += 1
    _RT.kept.append(entry)                       # from here on it is listed, whatever happens
    try:
        with _focus(boss):
            _hide_tab(tm, entry) if window is None else _hide_pane(entry, window)
        _watch(entry.windows, entry.closed)
    except Exception:
        _log()
        _end(boss, entry)
    for old in [e for e in _RT.kept if not e.ending][:-MOST]:
        _end(boss, old)
    _changed(boss)
    return True


def _docks(tab, window) -> tuple:
    """(is it a dock, has it docks of its own). kitty 0.51 keeps docks beside a tab's ordinary groups, and a pane's go with the pane."""
    group = tab.windows.group_for_window(window)
    return getattr(group, "dock", None) is not None, bool(getattr(group, "docks", ()))


def taken(tab, window):
    """What goes when `window` closes: itself, or None for all of its tab, when it is the only pane."""
    alone = window is not None and window.overlay_parent is None and len(tab.windows.groups) < 2 and not _docks(tab, window)[0]
    return None if alone else window


def _may(boss, tm, tab, window) -> bool:
    if getattr(boss, "shutting_down", False) or getattr(boss, "is_quitting", False):
        return False
    if window is None and len(tm.tabs) < 2:
        return False                             # the OS window goes with it
    if window is not None and (window.overlay_parent is not None or any(_docks(tab, window))):
        return False
    return not any(rex(w) and not elsewhere(w) for w in (tab if window is None else [window]))


def rex(window) -> bool:
    """It shows a program of a Rex server. Closing it ends nothing there."""
    uv = getattr(window, "user_vars", None) or {}
    return bool(uv.get("kittymux_rex_session") and uv.get("kittymux_rex_block"))


def elsewhere(window) -> bool:
    """Its server is not surely on this computer: reached over ssh, or through a port, which may be the near end of a tunnel."""
    server = (getattr(window, "user_vars", None) or {}).get("kittymux_rex_server") or "/"
    return not server.startswith(("/", "unix:"))


def _name(tab, window) -> str:
    import kittymux_rex
    from kittymux_place import clean
    title = (tab.name or tab.title) if window is None else window.title
    if kittymux_rex.generated_window(str(title or "")):                          # Rex's number for it: as the sidebar says it (kittymux_bartext.tab_name)
        import kittymux_bartext
        import kittymux_scan
        agents = [(kittymux_scan._RT.verdicts.get(str(w.id)) or {}).get("agent") for w in (tab if window is None else [window])]
        return next((kittymux_bartext.agent_label(a) for a in agents if a), "shell")
    return clean(str(title or ""))[:60] or ("a tab" if window is None else "a pane")


def _agent(windows) -> bool:
    import kittymux_scan
    return any((kittymux_scan._RT.verdicts.get(str(w.id)) or {}).get("agent") for w in windows)


def _hide_tab(tm, entry) -> None:
    from kitty.fast_data_types import detach_window
    tab = entry.tab
    entry.index = tm.tabs.index(tab)
    if hasattr(tm, "park_os_window_docks"):
        tm.park_os_window_docks(tab)             # a dock belongs to the OS window
    entry.windows = tuple(tab)
    for w in entry.windows:
        detach_window(tm.os_window_id, tab.id, w.id)
    windows = tab.windows
    tab.windows = type(windows)(tab)             # kitty destroys what is in a tab it removes
    if hasattr(windows, "os_window_docks"):
        tab.windows.os_window_docks = windows.os_window_docks
    try:
        tm.remove(tab)
    finally:
        tab.windows = windows


def _hide_pane(entry, window) -> None:
    tab = entry.tab
    group = tab.windows.group_for_window(window)
    entry.index = [g.id for g in tab.windows.groups].index(group.id)
    entry.windows = tuple(group.windows)
    layout = tab.current_layout
    entry.row = list(tab).index(entry.windows[0])
    entry.layout, entry.old = layout.name, group.id
    if layout.name == "splits":
        entry.tree = {**layout.layout_state(), "opts": layout.layout_opts.serialized()}
    entry.group = tab.detach_window(window)


class _focus:
    """What kitty does around a pane that goes: the programs hear of a changed focus once, at the end."""

    def __init__(self, boss):
        self.boss, self.before = boss, boss.active_window

    def __enter__(self):
        self.quiet = self.boss.suppress_focus_change_events() if hasattr(self.boss, "suppress_focus_change_events") else None
        if self.quiet:
            self.quiet.__enter__()

    def __exit__(self, *error):
        if self.quiet:
            self.quiet.__exit__(None, None, None)
        now = self.boss.active_window
        if now is not self.before:
            for w, focused in ((self.before, False), (now, True)):
                if w is not None and not getattr(w, "destroyed", False):
                    w.focus_changed(focused)


# ── bringing back ─────────────────────────────────────────────────────────────
def kept(os_window_id: int = 0) -> list:
    """What can come back, the newest first."""
    return [e for e in reversed(_RT.kept) if not e.ending and (not os_window_id or e.os_window == os_window_id)]


def newest(boss, tm=None):
    """What `undo` brings back: the newest of this OS window, else the newest of all, or None."""
    tm = tm or getattr(boss, "active_tab_manager", None)
    return next(iter((kept(tm.os_window_id) if tm is not None else []) + kept()), None)


def undo(boss, number: int = 0, tm=None) -> bool:
    """Bring back one (`number`), or the `newest`. False when there is nothing."""
    if boss is None:
        from kitty.fast_data_types import get_boss
        boss = get_boss()
    entry = next((e for e in kept() if e.number == number), None) if number else newest(boss, tm)
    if entry is None or entry.until <= time.monotonic() or any(getattr(w, "_kirx_ends", False) for w in entry.windows):
        return False                             # the last: one pane of it was just ended, and kitty would close it again in the tab that came back
    tm = boss.os_window_map.get(entry.os_window)
    if tm is None:
        return False
    _RT.kept.remove(entry)
    _watch(entry.windows, 0)
    try:
        with _focus(boss):
            _show_tab(tm, entry) if entry.what == "tab" else _show_pane(tm, entry)
    except Exception:
        _log()
        _watch(entry.windows, entry.closed)
        _RT.kept.append(entry)                   # never lost: it stays listed and ends like the others
    _changed(boss)
    return entry not in _RT.kept


def windows() -> set[str]:
    """The ids of the windows that are out of sight: to the scanner they are still there, so nothing says they closed."""
    return {str(w.id) for e in _RT.kept for w in e.windows}


def panes() -> list[dict]:
    """Every kept pane as `kitty @ ls` would give it, which does not see them, and whether its tab was closed or only the pane. For `kirx worktree
    put-away`, which asks before it stops a program. Not Ideas, which loses nothing when it ends. It holds command
    lines, so it is only ever said to who asks, never written to a file."""
    from kittymux_closerule import ideas
    found = [(e, w.as_dict()) for e in kept() for w in e.windows if not ideas(w)]
    return [{**{k: d[k] for k in ("id", "pid", "cwd", "user_vars", "foreground_processes")}, "closed": e.what} for e, d in found]


def _place(tm, tab, index: int) -> None:
    for i in range(tm.tabs.index(tab), min(index, len(tm.tabs) - 1), -1):
        tm.swap_tabs(i, i - 1)
    tm.set_active_tab(tab)


def _take_over(original):
    """Both undo and moving a tab replace it. Earlier pane closes follow its splits."""
    def take_over_from(tab, other_tab):
        original(tab, other_tab)
        for pane in _RT.kept:
            if pane.tab is other_tab:
                pane.tab, pane.os_window = tab, tab.os_window_id
                for w in pane.windows:
                    w.change_tab(tab)
    return take_over_from


def _show_tab(tm, entry) -> None:
    new = tm.new_tab(empty_tab=True)
    new.take_over_from(entry.tab)
    for name in ("active_fg", "active_bg", "inactive_fg", "inactive_bg"):
        if hasattr(entry.tab, name):
            setattr(new, name, getattr(entry.tab, name))
    _place(tm, new, entry.index)


def _show_pane(tm, entry) -> None:
    tab = entry.tab
    if tab not in tm.tabs:                       # its tab is gone meanwhile: a tab of its own
        tab = tm.new_tab(empty_tab=True)
        tab.attach_windows(_alive(entry))
        tab.relayout()
        tm.set_active_tab(tab)
        return
    tab.attach_windows(_alive(entry))
    window = entry.windows[0]
    group = tab.windows.group_for_window(window)
    layout = tab.current_layout
    if entry.tree is not None and layout.name == entry.layout:
        back = {**{g.id: g.id for g in tab.windows.groups}, entry.old: group.id}
        layout.set_layout_state(entry.tree, back.get)          # refuses, and leaves it where it is, when other panes came or went
    groups = tab.windows.groups
    groups.remove(group)
    at = min(entry.index, len(groups))
    groups.insert(at, group)
    tab.windows._active_group_idx = at
    row, back = tab.windows.all_windows, [w for w in tab if w in entry.windows]       # the order the sidebar's tiles follow
    row[:] = [w for w in row if w not in back]
    row[min(entry.row, len(row)):0] = back
    tab.relayout()
    tab.set_active_window(window)
    tm.set_active_tab(tab)


def _alive(entry):
    """What kitty's `detach_window` gave, without an overlay that ended meanwhile."""
    alive = {w.id for w in entry.windows}
    group = entry.group
    if hasattr(group, "_replace"):
        return group._replace(windows=tuple(w for w in group.windows if w.id in alive))
    return tuple(w for w in group if w.id in alive)


# ── ending ────────────────────────────────────────────────────────────────────
def expire(timer_id=None) -> None:
    from kitty.fast_data_types import get_boss
    if timer_id is not None and timer_id != _RT.timer:
        return
    _RT.timer = None
    boss, now = get_boss(), time.monotonic()
    for entry in [e for e in _RT.kept if not e.ending and e.until <= now + .05]:
        _end(boss, entry)
    _changed(boss)


def end(boss, wid: int, pid: int) -> bool:
    """End one kept pane before its time. The other panes of its tab can still come back. False when that program is not kept."""
    entry, window = next(((e, w) for e in kept() for w in e.windows if w.id == wid and w.as_dict()["pid"] == pid), (None, None))
    if entry is None:
        return False
    _end(boss, entry, (window,))
    _changed(boss)
    return True


def _end(boss, entry, windows=()) -> None:
    """Close it, or only these panes of it, the ordinary way. It stays in the list of kept ones, unseen, until kitty has let go of its last window."""
    windows = windows or entry.windows
    entry.ending = len(windows) == len(entry.windows)
    for w in windows:
        w._kirx_ends = True
        boss.mark_window_for_close(w)            # kittymux_ending writes down what runs there
    if not entry.windows:
        _RT.kept.remove(entry)


def leaving(boss, os_window_id: int = 0) -> list:
    """Its OS window, or kitty (0), closes: nothing of it is kept any longer. The windows."""
    gone = [e for e in _RT.kept if not os_window_id or e.os_window == os_window_id]
    if not os_window_id:
        _write([])
    elif gone:
        for e in gone:
            for w in e.windows:
                w.os_window_id = 0               # or kitty forgets it with the others of that OS window, and nobody hears of its end
            if not e.ending:
                _end(boss, e)
        # on_os_window_closed runs after GLFW freed the native handle, before kitty
        # removes its manager. Even one bar refresh here can call glfwGetWindowSize.
        _changed(None)
    return [w for e in gone for w in e.windows]


def _watch(windows, closed: float) -> None:
    """Hear of the end of a program out of sight (`Window.actions_on_removal`; kitty itself finds no tab to take it out of), and remember when it
    was closed: that, not its end, is what it is sorted by (kittymux_focushist, kittymux_journal). 0: it is back."""
    import kittymux_scan as scan
    on, journal = bool(closed), scan._journal_rt()
    for w in windows:
        w._kirx_closed = closed
        if on and (record := journal["recs"].get(journal["keys"].get(str(w.id)))):
            record["closed"] = closed
        w.actions_on_removal[:] = [a for a in w.actions_on_removal if getattr(a, "__name__", "") != "_gone"] + ([_gone] if on else [])
        wid = str(w.id)
        if on and (wid in scan._RT.verdicts or wid in getattr(scan._RT, "unread", ())):
            scan._ack_window(wid, auto=True)
            for name in ("unread", "unread_here"):
                getattr(scan._RT, name, set()).discard(wid)


def _gone(window) -> None:
    from kitty.fast_data_types import get_boss
    now = sys.modules[__name__]                  # after a reload, the new code
    entry = next((e for e in _RT.kept if window in e.windows), None)
    try:
        if entry is not None:
            now._let_go(get_boss(), entry, window)
    except Exception:
        _log()


def _let_go(boss, entry, window) -> None:
    """A kept window's program ended, by itself or by us. kitty looks for it in its tabs and finds none, so free its screen here: through a tab
    that exists only during this call."""
    from kitty.fast_data_types import add_tab, attach_window, remove_tab, remove_window
    entry.windows = tuple(w for w in entry.windows if w is not window)
    osw = entry.os_window if entry.os_window in boss.os_window_map else next(iter(boss.os_window_map), 0)
    if osw and (passing := add_tab(osw)):
        try:
            attach_window(osw, passing, window.id)
            remove_window(osw, passing, window.id)
        finally:
            remove_tab(osw, passing)
    if not entry.windows:
        _RT.kept.remove(entry)
    elif not entry.ending:
        # Only a restorable tab needs its WindowList updated. On teardown the
        # manager may already be destroyed and remove_window would redraw it.
        if not any(w.overlay_parent is None and not _docks(entry.tab, w)[0] for w in entry.windows):
            _end(boss, entry)
        elif entry.what == "tab":
            entry.tab.windows.remove_window(window)
            if docks := tuple(w for dock in getattr(entry.tab.windows, "orphaned_docks", ()) for w in dock):
                _end(boss, entry, docks)                   # as kitty does: a dock goes with the pane it is on
    _changed(boss)


def _changed(boss) -> None:
    """The row, the list and the timer follow what is kept."""
    import kittymux_timers
    rows = kept()
    if _RT.timer is not None:
        from kitty.fast_data_types import remove_timer
        remove_timer(_RT.timer)
        _RT.timer = None
    if rows:
        _RT.timer = kittymux_timers.add(__name__, "expire", max(.05, min(e.until for e in rows) - time.monotonic()), False)
    _write(rows)
    if boss is None:
        return
    try:
        import kittymux_scan
        kittymux_scan._flush(time.monotonic())           # what other programs read of its agents follows, though no verdict changed
        for tm in boss.os_window_map.values():
            kittymux_scan.refresh_bar(tm)
    except Exception:
        _log()


def install() -> None:
    from kitty.boss import Boss
    from kitty.tabs import Tab
    from kittymux_barsize import _hook
    _write(kept())                               # one that crashed may have had our number
    _hook(Tab, "take_over_from", _take_over)
    _hook(Boss, "close_tab_no_confirm", _tab)
    for name in ("close_window", "close_window_with_confirmation", "handle_close_window_confirmation", "confirm_tab_close", "handle_close_tab_confirmation"):
        if hasattr(Boss, name):
            _hook(Boss, name, _asked)


def _log() -> None:
    import traceback
    sys.stderr.write("kirx undo: " + traceback.format_exc())


# ── what it says ──────────────────────────────────────────────────────────────
def row(os_window_id: int) -> str:
    """What the sidebar's row names: the newest one of this OS window. "" when there is none."""
    rows = kept(os_window_id)
    return rows[0].name if rows else ""


def path(sdir: str, pid: int) -> str:
    return os.path.join(sdir, f"closed-{pid}.json")


def _write(rows) -> None:
    """The list for the palette and `kirx undo list`, which are other programs. Only its owner can read it."""
    import kittymux_switches
    sdir = kittymux_switches.state_dir()
    name = path(sdir, os.getpid())
    try:
        if not rows:
            os.unlink(name)
            return
        off = time.time() - time.monotonic()
        os.makedirs(sdir, mode=0o700, exist_ok=True)
        with os.fdopen(os.open(name + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump({"v": 1, "closed": [{"id": e.number, "what": e.what, "name": e.name, "agent": e.agent, "closed": e.closed, "until": e.until + off,
                                               "panes": _panes(e.windows)} for e in rows]}, f)
        os.replace(name + ".new", name)
    except FileNotFoundError:
        pass
    except OSError:
        _log()


def _panes(windows) -> list[str]:
    """Their numbers, and the terminals of those kept in Rex: after a crash the next kitty does not open them again (`shut`)."""
    import kittymux_kept
    return [str(w.id) for w in windows] + [v["id"] for w in windows if (v := kittymux_kept.of(w))]


def _records(sdir: str, pid) -> list[dict]:
    """What is in that list, whoever wrote it: kitty reads it while it starts, so never more than a little, and never a pipe."""
    import kittymux_files
    rows = (kittymux_files.read_json(path(sdir, pid), {}, LONGEST)).get("closed")
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def shut(sdir: str, pid) -> set[str]:
    """`_panes` of everything a person had closed in the kitty `pid` when it died."""
    return {name for r in _records(sdir, pid) if isinstance(r.get("panes"), list) for name in r["panes"] if isinstance(name, str)}


def load(sdir: str, pid: int) -> list[dict]:
    """What the kitty `pid` keeps, the newest first."""
    good = lambda r: isinstance(r.get("until"), (int, float)) and isinstance(r.get("name"), str) and isinstance(r.get("what"), str) and "id" in r        # noqa: E731
    return [r for r in _records(sdir, pid) if good(r) and r["until"] > time.time()]


def items(sdir: str, pid: int) -> list:
    """The palette's rows."""
    import kittymux_palette as palette
    out = []
    for r in load(sdir, pid):
        it = palette._item("Just closed", f"Bring back {r['name']}", right="still running", action={"op": "undo-close", "id": r["id"]})
        it["icon"] = "arrow-left"
        it["words"] = "undo close reopen closed " + r["what"]
        out.append(it)
    return out
