"""What a right-click on a tab offers. The card (python/palette-kit.py) returns `{"op": "tab", "do": <action>, "tab": <id>}` and kitty runs it
here, in its own process, so every action works on THAT tab, never on whatever happens to be focused.

- rename: activate the tab and open kitty's own rename prompt for it
- split: activate the tab and split its active pane to the right, in that pane's folder
- mute: mute every window of the tab, or unmute them when all are muted already (kittymux_quiet, the `kirx mute` store)
- close: the close cross's rule (kittymux_pxbar.close_tab): a busy agent asks on its row first
"""
from __future__ import annotations

import os

ACTIONS = ("rename", "split", "mute", "close")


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


def split_pane(boss, window, *, auto: bool) -> None:
    """Keep a persistent split in Rex, choosing the same pixel axis as kitty's --location=split."""
    if window.user_vars.get("kittymux_rex_block"):
        direction = "horizontal"
        if auto:
            g = window.geometry
            if g.bottom - g.top > g.right - g.left:
                direction = "vertical"
        cli = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin", "kittymux")
        boss.run_background_process([cli, "rex", "split", "--from-pane", str(window.id), "--dir", direction],
                                    env={"KITTY_WINDOW_ID": str(window.id)})
    else:
        location = "split" if auto else "vsplit"
        boss.combine(f"launch --location={location} --cwd=current", window_for_dispatch=window)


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
    return [w for w in tab if known is None or known.get(w.id) is w]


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
    if action == "close":
        import kittymux_pxbar
        kittymux_pxbar.close_tab(boss, tab_id, again="right-click it and choose Close")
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
    tm = getattr(boss, "os_window_map", {}).get(tab.os_window_id)
    if tm is not None:                    # the tab's own OS window: boss.set_active_tab works on the focused one only
        tm.set_active_tab(tab)
    else:
        boss.set_active_tab(tab)          # the user asked for this tab: it is where the prompt or the new pane appears
    window = _pane(boss, tab, target_window_id)
    if window is None:
        return False
    if action == "rename":
        boss.combine("set_tab_title", window_for_dispatch=window)
    elif action == "split":
        boss.combine("launch --location=vsplit --cwd=current", window_for_dispatch=window)
    return True
