"""Run menu choices in kitty, against the window, tab or pane that was clicked."""
from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACTIONS = ("focus", "rename", "split", "down", "detach", "read", "mute", "copy", "keep", "others", "close")


@lru_cache(maxsize=1)
def shortcuts():
    """Look up actions, so changing a key in the template also changes its hint."""
    import kittymux_keymap
    keys = {}
    for key, action in kittymux_keymap.maps_in(str(ROOT / "kittymux-keys.conf.tpl")):
        tokens = action.split()
        if action == "set_tab_title":
            keys["rename"] = key
        elif action == "launch --location=vsplit --cwd=current":
            keys["split"] = key
        elif action == "launch --location=hsplit --cwd=current":
            keys["down"] = key
        elif "close-kit.py" in action and tokens[-1] == key:
            keys["close" if tokens[-2] == "tab" else "close-pane"] = key
        elif "float-kit.py toggle" in action:
            keys["float"] = key
        elif "mux-zoom.sh" in action:
            keys["zoom"] = key
        elif "barview-kit.py order" in action:
            keys["activity"] = key
        elif "mux-newtab.sh --next" in action:
            keys["new"] = key
        elif "mux-agent-new" in action:
            keys["agent"] = key
    return keys


def tab_data(data, ident, state_dir, origin):
    """The same tab choices when an older kitty uses the external reader."""
    import kittymux_inbox
    import kittymux_keepalive
    import kittymux_modal
    import kittymux_palette
    import kittymux_quiet
    pid = os.getppid()
    for osw in data:
        tabs = osw.get("tabs", [])
        raw = next((t for t in tabs if str(t.get("id")) == ident), None)
        if not raw:
            continue
        panes = [w for w in raw.get("windows", []) if kittymux_modal.modal_kind_of(w) is None]
        ids = {str(w["id"]) for w in panes}
        active = next((w for w in panes if w.get("is_active") or w.get("id") == origin), {})
        folder = active.get("cwd") and not (active.get("user_vars") or {}).get("kittymux_rex_block")
        muted = kittymux_quiet.load_mutes(state_dir, pid)
        unread = any(e.get("pid") == pid and e.get("w") in ids and e.get("status") == "unread"
                     for e in kittymux_inbox.load(state_dir))
        name = next((t["title"] for t in kittymux_palette.tabs_from_ls(data, {}, origin, 0) if str(t["id"]) == ident), "")
        return dict(id=raw["id"], title=name or "Tab", muted=bool(ids) and ids.issubset(muted),
                    folder=bool(folder), others=len(tabs) > 1, detach=len(tabs) > 1, unread=unread,
                    keep=kittymux_keepalive.label(([p.get("cmdline") or [] for p in w.get("foreground_processes", [])], w.get("user_vars")) for w in panes))
    return {}


def folder(window):
    if window is None or getattr(window, "user_vars", {}).get("kittymux_rex_block"):
        return ""
    try:
        return window.get_cwd_of_child() or ""
    except (AttributeError, OSError):
        return ""


def copy_folder(window):
    path = folder(window)
    if path:
        from kitty.clipboard import set_clipboard_string
        set_clipboard_string(path)
    return bool(path)


def ask_tabs(boss, osw, ids, *, other=False, anchor=None):
    """Keep the batch inside the window where the menu opened, even if a tab moved since then."""
    import kittymux_ask
    targets = [tid for tid in dict.fromkeys(ids) if (tab := boss.tab_for_id(tid)) and tab.os_window_id == osw]
    kittymux_ask.ask_close(boss, targets, anchor, batch="others" if other else "all")


def live_pane(boss, osw, tid, wid):
    pane = boss.window_id_map.get(wid)
    tab = boss.tab_for_id(tid)
    if pane and tab and pane.tabref() is tab and tab.os_window_id == osw:
        return pane


def close_pane(boss, osw, tid, wid, again="click ×"):
    """Use the pane header's exact close path, including its busy-agent question."""
    pane = live_pane(boss, osw, tid, wid)
    if pane is not None:
        kit = os.path.join(os.path.dirname(os.path.realpath(__file__)), "close-kit.py")
        boss.run_kitten_with_metadata(kit, args=("window", again), window=pane)


def row_pane(osw, tid, pointer):
    import kittymux_pxbar as px
    hit = px.band_at(osw, *pointer) if pointer else None
    return getattr(hit, "pane", 0) if hit and hit.tab_id == tid else 0


def run_menu(boss, action, args, origin):
    """The external reader gets its target from the opening arguments, never a later hit test."""
    from kittymux_modal import word_after
    tid = int(action.get("tab") or 0)
    wid = word_after(args, "--row-pane")
    if wid and action.get("do") == "close":
        close_pane(boss, int(word_after(args, "--row-window")), tid, int(wid), "right-click it and choose Close")
        return
    run(boss, str(action.get("do")), tid, target_window_id=origin)


def split_pane(boss, window, *, auto: bool, down: bool = False) -> None:
    """Keep a persistent split in Rex, choosing the same pixel axis as kitty's --location=split."""
    if getattr(window, "user_vars", {}).get("kittymux_rex_block"):
        direction = "vertical" if down else "horizontal"
        if auto:
            g = window.geometry
            if g.bottom - g.top > g.right - g.left:
                direction = "vertical"
        cli = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin", "kittymux")
        boss.run_background_process([cli, "rex", "split", "--from-pane", str(window.id), "--dir", direction],
                                    env={"KITTY_WINDOW_ID": str(window.id)})
    else:
        location = "split" if auto else "hsplit" if down else "vsplit"
        boss.combine(f"launch --location={location} --cwd=current", window_for_dispatch=window)


def picked(boss, window, what: str) -> None:
    """One of the palette's own actions (kittymux_palette.KITTY_ACTIONS), at the pane the card was opened from."""
    if window is None:
        return
    if what in ("splitright", "split"):
        split_pane(boss, window, auto=what == "split")
    elif what == "newagent":
        new = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin", "mux-agent-new")
        boss.combine(f"launch --type=overlay --title kittymux-agent-new --cwd=current {new}", window_for_dispatch=window)


def toggle_mute(window_ids, state_dir: str, kitty_pid: int) -> bool:
    """Mute every window, or unmute them all when every one is muted already. Returns the new state (True = muted)."""
    import kittymux_quiet as Q
    ids = [str(w) for w in window_ids]
    muted = Q.load_mutes(state_dir, kitty_pid)
    on = not (ids and all(w in muted for w in ids))
    for w in ids:
        Q.set_muted(state_dir, kitty_pid, w, on)
    return on


def _live_windows(boss, tab) -> list:
    """The tab's windows that are still open. The card opens over the active tab's active window, and kitty runs the kitten's
    handle_result before it takes the card's window out of the tab (it is already gone from boss.window_id_map): on the tab
    you are on, that dying window must not be muted, split or renamed."""
    known = getattr(boss, "window_id_map", None)
    return [w for w in tab if getattr(w, "overlay_parent", None) is None and (known is None or known.get(w.id) is w)]


def _pane(boss, tab, target_window_id=None):
    """The pane an action on the tab means: the window the card was opened over when it is in this tab (kitty passes it),
    else its active window, or, when that is the card itself, the one you were in last."""
    live = _live_windows(boss, tab)
    target = getattr(boss, "window_id_map", {}).get(target_window_id) if target_window_id else None
    if target is not None and target in live:
        return target
    active = tab.active_window
    if active in live:
        return active
    return max(live, key=lambda w: getattr(w, "last_focused_at", 0.0), default=None)


def run(boss, action: str, tab_id: int, state_dir: str | None = None, kitty_pid: int | None = None, target_window_id: int | None = None) -> bool:
    """Run the card's answer inside kitty. False when there was nothing to do (no action, or the tab is gone)."""
    tab = boss.tab_for_id(tab_id) if action in ACTIONS else None
    if tab is None:
        return False
    tm = getattr(boss, "os_window_map", {}).get(tab.os_window_id)
    if action == "keep":
        import kittymux_keepalive
        return kittymux_keepalive.ask(boss, tab_id)
    if action == "others" and tm:
        ask_tabs(boss, tab.os_window_id, [t.id for t in tm if t is not tab], other=True)
        return True
    if action == "detach" and tm and len(tm) > 1:
        boss._move_tab_to(tab=tab)
        return True
    if action == "copy":
        return copy_folder(_pane(boss, tab, target_window_id))
    if action == "read":
        import kittymux_read
        import kittymux_scan
        kittymux_read.mark_read(w.id for w in _live_windows(boss, tab))
        if tm:
            kittymux_scan.refresh_bar(tm)
        return True
    if action in ("others", "detach"):
        return False
    if action == "close":
        import kittymux_ask
        kittymux_ask.ask_close(boss, [tab_id], again="right-click it and choose Close", menu=True)
        return True
    if action == "mute":
        if state_dir is None:
            import kittymux_layout
            state_dir = kittymux_layout.state_dir()
        toggle_mute([w.id for w in _live_windows(boss, tab)], state_dir, os.getpid() if kitty_pid is None else kitty_pid)
        try:
            import kittymux_scan
            tm = boss.os_window_map.get(tab.os_window_id)
            if tm is not None:
                kittymux_scan.refresh_bar(tm)
        except Exception:
            pass
        return True
    if tm is not None:                    # the tab's own OS window: boss.set_active_tab works on the focused one only
        tm.set_active_tab(tab)
    else:
        boss.set_active_tab(tab)          # the user asked for this tab: it is where the prompt or the new pane appears
    if action == "focus":
        return True
    window = _pane(boss, tab, target_window_id)
    if window is None:
        return False
    if action == "rename":
        boss.combine("set_tab_title", window_for_dispatch=window)
    elif action in ("split", "down"):
        split_pane(boss, window, auto=False, down=action == "down")
    return True
