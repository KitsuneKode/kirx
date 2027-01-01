"""Floating panes (Rex's), without forking kitty: a floating pane is the SAME kitty window (same pty, same process, same remote control) moved
into an OS window of its own whose class is `kittymux-float`, which the window manager floats over the kitty it came from.

kitty has no floating layer (two overlapping windows draw in order but the earlier one takes the clicks: a C change), so the float is an OS
window. On Hyprland kittymux makes it float itself: a named window rule (`hl.window_rule`, registered again before every float, so a config
reload that drops it costs nothing) floats and centres it as it maps, then it is sized to a share of the kitty window it came from and put over
its middle. Elsewhere the window manager places it; a rule for the class `kittymux-float` makes it float there too.

Rex's actions:  Float pane (toggle: a float goes back to the tab it came from) · New floating pane · Minimize floating panes (toggle: hidden,
not closed: its programs keep running; the palette lists them to bring one back).

The kitty side runs in the kitten (`float-kit.py`), inside kitty. The home tab is a user variable on the window (`kittymux_float_home`), so a
hot reload loses nothing. Pure parts (placement, the Lua sent to Hyprland, what a float list looks like) are unit-tested."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time

FLOAT_CLASS = "kittymux-float"
HOME_VAR = "kittymux_float_home"         # the tab the pane came from (a window user variable: survives a hot reload)
MIN_VAR = "kittymux_float_min"           # "1" for a hidden float, "split" for a parked split
RULE_NAME = "kittymux-float"
SHARE = (0.62, 0.62)                     # of the kitty window it floats over: Rex's floats sit in the middle, a good part of the window
MIN_SIZE = (520, 320)                    # logical pixels
PLACE_WAIT_S = 2.0                       # how long to wait for the new OS window to map before placing it


# ── pure ──────────────────────────────────────────────────────────────────────
def placement(parent: tuple[int, int, int, int], share=SHARE, minimum=MIN_SIZE) -> tuple[int, int, int, int]:
    """(x, y, w, h) of a float centred over `parent` (x, y, w, h), a share of its size, never smaller than `minimum` nor larger than it."""
    px, py, pw, ph = (int(v) for v in parent)
    w = max(min(minimum[0], pw), min(pw, round(pw * share[0])))
    h = max(min(minimum[1], ph), min(ph, round(ph * share[1])))
    return px + (pw - w) // 2, py + (ph - h) // 2, w, h


def rule_lua(size: tuple[int, int] | None = None) -> str:
    """The Hyprland call that floats and centres a kittymux float as it maps (Hyprland 0.57's Lua dispatch)."""
    size_part = f', size = "{int(size[0])} {int(size[1])}"' if size else ""
    return ('function() hl.window_rule({ name = "%s", match = { class = "^(%s)$" }, float = true, center = true%s }) end'
            % (RULE_NAME, FLOAT_CLASS, size_part))


def place_lua(address: str, rect: tuple[int, int, int, int]) -> list[str]:
    """The two dispatches that size and move one float (an address from `hyprctl clients -j`)."""
    if not address.startswith("0x") or not all(c in "0123456789abcdefx" for c in address.lower()):
        return []
    x, y, w, h = (int(v) for v in rect)
    win = f'window = "address:{address}"'
    return [f"hl.dsp.window.resize({{ x = {w}, y = {h}, {win} }})", f"hl.dsp.window.move({{ x = {x}, y = {y}, {win} }})"]


def floats_from_ls(data) -> list:
    """The floats in `kitty @ ls` output: [{os, window, title, cwd, minimized, home}] (the palette lists them)."""
    out = []
    for ow in data if isinstance(data, list) else []:
        if not isinstance(ow, dict):
            continue
        for tab in ow.get("tabs", []) or []:
            for w in tab.get("windows", []) or []:
                if not isinstance(w, dict) or not isinstance(w.get("id"), int):
                    continue
                parked = w.get("kirx_minimised") in ("float", "split")
                if not parked and ow.get("wm_class") != FLOAT_CLASS:
                    continue
                uv = w.get("user_vars") if isinstance(w.get("user_vars"), dict) else {}
                home = str(tab.get("id") if parked else uv.get(HOME_VAR) or "")
                out.append({"os": ow.get("id"), "window": w["id"], "title": str(w.get("title") or ""), "cwd": str(w.get("cwd") or ""),
                            "minimized": parked or bool(w.get("kirx_drawer_hidden")) or str(uv.get(MIN_VAR) or "") in ("1", "split"), "home": int(home) if home.isdigit() else None})
    return out


# ── Hyprland ──────────────────────────────────────────────────────────────────
def on_hyprland(env=None) -> bool:
    env = os.environ if env is None else env
    return bool(env.get("HYPRLAND_INSTANCE_SIGNATURE"))


def _hypr(*args: str, timeout: float = 1.0) -> str:
    try:
        return subprocess.run(["hyprctl", *args], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _clients() -> list:
    try:
        data = json.loads(_hypr("clients", "-j") or "[]")
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def _active_client() -> dict:
    try:
        data = json.loads(_hypr("activewindow", "-j") or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _rect(client: dict):
    try:
        (x, y), (w, h) = client["at"], client["size"]
        return int(x), int(y), int(w), int(h)
    except (KeyError, TypeError, ValueError):
        return None


def prepare(pid: int) -> dict:
    """Before an OS window is made for a float: register the rule, and note the kitty window it floats over and the floats that exist already."""
    if not on_hyprland():
        return {}
    _hypr("dispatch", rule_lua())
    parent = _active_client()
    known = [c.get("address") for c in _clients() if c.get("class") == FLOAT_CLASS]
    return {"parent": _rect(parent) if parent.get("pid") == pid and parent.get("class") != FLOAT_CLASS else None, "known": known}


def place_later(pid: int, plan: dict, edge=None) -> None:
    """In a thread (kitty's loop never waits on hyprctl): find the float's new OS window and put it over the middle of the kitty window."""
    if not plan or not plan.get("parent"):
        return

    def work() -> None:
        end = time.monotonic() + PLACE_WAIT_S
        while time.monotonic() < end:
            fresh = [c for c in _clients() if c.get("class") == FLOAT_CLASS and c.get("pid") == pid and c.get("address") not in plan["known"]]
            if fresh:
                from kittymux_drawer import place
                rect = place(plan["parent"], edge) if edge else placement(plan["parent"])
                for cmd in place_lua(str(fresh[-1].get("address") or ""), rect):
                    _hypr("dispatch", cmd)
                return
            time.sleep(0.05)

    threading.Thread(target=work, daemon=True).start()


# ── kitty side (the kitten calls these, inside kitty) ─────────────────────────
def _is_float_os(boss, os_window_id) -> bool:
    tm = boss.os_window_map.get(os_window_id)
    return tm is not None and getattr(tm, "wm_class", "") == FLOAT_CLASS


def _home_tab(boss, window):
    home = str((getattr(window, "user_vars", None) or {}).get(HOME_VAR) or "")
    tab = boss.tab_for_id(int(home)) if home.isdigit() else None
    return tab if tab is not None and not _is_float_os(boss, tab.os_window_id) else None


def _main_os_window(boss):
    return next((osw for osw, tm in boss.os_window_map.items() if getattr(tm, "wm_class", "") != FLOAT_CLASS), None)


def neighbour(tab, w):
    root = getattr(tab.current_layout, "pairs_root", None)
    if root and hasattr(root, "find_window_in_tree"):
        path = root.find_window_in_tree(tab.windows.group_for_window(w).id)
        if path:
            pair, first = path[-1]
            sibling = pair.two if first else pair.one
            if sibling:
                if not isinstance(sibling, int):
                    sibling = next(sibling.all_window_ids())
                other = tab.windows.group_for_id(sibling)
                side = ("left", "right") if pair.horizontal else ("top", "bottom")
                return other.windows[0].id, side[0 if first else 1]
    return None, "right"


def notice(w, line):
    import kittymux_timers
    w._kirx_notice = line
    w._kirx_lapse = kittymux_timers.add(__name__, "lapse", 3, False)
    w.tabref().mark_tab_bar_dirty()
    if not getattr(w, "_kirx_header", None):
        from kitty.fast_data_types import get_boss
        get_boss().show_error("Pane", line)


def lapse(timer):
    from kitty.fast_data_types import get_boss
    for w in get_boss().window_id_map.values():
        if getattr(w, "_kirx_lapse", None) == timer:
            w._kirx_notice = ""
            w.tabref().mark_tab_bar_dirty()


def _destination(boss, w):
    tab = _home_tab(boss, w)
    if tab is None:
        tm = boss.os_window_map.get(getattr(w, "_kirx_main", None)) or boss.os_window_map.get(_main_os_window(boss))
        tab = tm.active_tab if tm else None
    return tab


def put_back(boss, w):
    tab = _destination(boss, w)
    if tab is None:
        boss._move_window_to(w, target_tab_id="new", target_os_window_id="new")
    else:
        wid, side = getattr(w, "_kirx_neighbour", (None, "right"))
        other = boss.window_id_map.get(wid)
        if other is None or other.tabref() is not tab:
            other, side = tab.active_window, "right"
        insert = getattr(boss, "_insert_window_in_direction", None)
        if insert and other is not None:
            saved = getattr(w, "_kirx_split", None)
            layout = tab.current_layout
            unchanged = saved and saved[2] == layout.layout_state().get("pairs")
            insert(w, other, side)
            if unchanged and w.tabref() is tab:
                # The sibling can itself be a subtree. Recreate that split,
                # including the original proportions, only on an unchanged tree.
                old, pairs, _ = saved
                new = tab.windows.group_for_window(w).id
                root = type(layout.pairs_root)()
                root.unserialize(pairs, lambda gid: new if gid == old else gid)
                if set(root.all_window_ids()) == set(layout.pairs_root.all_window_ids()):
                    layout.pairs_root = root
                    tab.relayout()
        else:
            boss._move_window_to(w, target_tab_id=tab.id)
    if _is_float_os(boss, w.os_window_id):
        return False
    w._kirx_split = None
    w.set_user_var(HOME_VAR, None)
    w.set_user_var(MIN_VAR, None)
    boss.set_active_window(w, switch_os_window_if_needed=True)
    w.tabref().mark_tab_bar_dirty()
    return True


def float_window(boss, window) -> bool:
    """Move the original group, including any attached docks, without starting another child."""
    if window is None or window.tabref() is None:
        return False
    tab = window.tabref()
    if _is_float_os(boss, tab.os_window_id):
        return put_back(boss, window)
    if len(tab.windows.groups) < 2 and len(boss.os_window_map.get(tab.os_window_id, [])) < 2:
        notice(window, "Open another pane or tab first")
        return False
    window._kirx_main = tab.os_window_id
    window._kirx_neighbour = neighbour(tab, window)
    group = tab.windows.group_for_window(window)
    layout = tab.current_layout
    pairs = layout.layout_state().get("pairs")
    plan = prepare(os.getpid())
    if plan:
        # During an edge change the previous float may still be the
        # compositor's active client. Retain the original parent rectangle.
        window._kirx_parent = plan["parent"] = plan.get("parent") or getattr(window, "_kirx_parent", None)
    osw = boss.add_os_window(wclass=FLOAT_CLASS)
    window.set_user_var(HOME_VAR, str(tab.id))
    boss._move_window_to(window, target_tab_id="new", target_os_window_id=osw)
    if pairs and group and tab.windows.groups:
        window._kirx_split = group.id, pairs, layout.layout_state().get("pairs")
    place_later(os.getpid(), plan, getattr(window, "_kirx_edge", None))
    return True


def minimise(boss, w):
    from kitty.constants import version
    import kittymux_minimise
    if tuple(version)[:3] != (0, 51, 1) or not kittymux_minimise.install():
        notice(w, "Minimising one pane requires kitty 0.51.1")
        return False
    tab = w.tabref()
    group = tab.windows.group_for_window(w) if tab else None
    if not group:
        return False
    w = next((part for part in group.windows if not kittymux_minimise.is_reader(part)), None)
    if w is None or kittymux_minimise.hidden(group):
        return False
    if kittymux_minimise.dismiss_before_minimise(boss, tab, group, w):
        return True
    floating = _is_float_os(boss, w.os_window_id)
    if floating:
        import kittymux_drawer
        if kittymux_drawer.hide(boss, w):
            return True
        if not _destination(boss, w) or not put_back(boss, w):
            return False
    return kittymux_minimise.minimise(w.tabref(), w, "float" if floating else "split")


def hidden_panes(boss):
    return (w for w in boss.window_id_map.values() if getattr(w, "_kirx_min", None))


def with_minimised(boss, tm, rows):
    """Preserve tab order in activity, project and attached-session views."""
    import kittymux_drawer
    if not rows or not any(kittymux_drawer.parked(tab) or getattr(tab.windows, "_kirx_filtered", False) for tab in tm):
        return rows
    from dataclasses import replace
    import kittymux_closeguard as guard
    import kittymux_logos as logos
    from kittymux_cards import foreground
    from kittymux_place import clean
    children = {tab.id: list(kittymux_drawer.parked(tab)) for tab in tm if kittymux_drawer.parked(tab)}
    for w in hidden_panes(boss):
        tab = w.tabref()
        if tab and tab.os_window_id == tm.os_window_id:
            children.setdefault(tab.id, []).append(w)
    if not children:
        return rows
    out = []
    for row in rows:
        panes = []
        for w in children.get(row.tab_id, ()):
            state, agent = guard.window_states([w])[str(w.id)]
            cmd = foreground(w.child)[0] if getattr(w, "child", None) else ()
            mark = logos.logo_for_cmdlines([cmd]) or logos.key_for_agent(agent)
            panes.append(replace(row, mark=mark, title=clean(w.title or agent or "Pane"), active=False, state=state,
                                 meta="", stack=(), path="", muted=False, progress=None, restore=w.id))
        out.append(replace(row, minimised=tuple(panes)) if panes else row)
    return out


def new_float(boss, window) -> bool:
    """A new shell, floating, in the folder of the pane you are in."""
    tab = window.tabref() if window is not None else None
    if tab is None:
        return False
    cwd = ""
    try:
        cwd = window.get_cwd_of_child() or ""
    except Exception:
        cwd = ""
    plan = prepare(os.getpid())
    args = ["launch", "--type=os-window", f"--os-window-class={FLOAT_CLASS}", f"--var={HOME_VAR}={tab.id}"]
    if cwd and os.path.isdir(cwd):
        args.append(f"--cwd={cwd}")
    boss.call_remote_control(window, tuple(args))
    place_later(os.getpid(), plan)
    return True


def float_windows(boss) -> list:
    return [(osw, w) for osw, tm in boss.os_window_map.items() if getattr(tm, "wm_class", "") == FLOAT_CLASS for tab in tm for w in tab]


def minimize_toggle(boss) -> str:
    """Hide every float (they keep running), or, when all are hidden, bring them all back. Returns what it did."""
    from kitty.constants import version
    if tuple(version)[:3] == (0, 51, 1):
        parked = list(hidden_panes(boss)) + [w for _, w in float_windows(boss) if getattr(w, "_kirx_parked", None)]
        if parked:
            for w in parked:
                show(boss, w.id)
            return "restored"
        visible = [tm.active_window for tm in boss.os_window_map.values()
                   if tm.wm_class == FLOAT_CLASS and tm.active_window and not tm.active_window.user_vars.get(MIN_VAR)]
        if visible:
            for window in visible:
                minimise(boss, window)
            return "minimized"
    floats = float_windows(boss)
    if not floats:
        return "none"
    shown = [(osw, w) for osw, w in floats if str(w.user_vars.get(MIN_VAR) or "") != "1"]
    if shown:
        from kitty.fast_data_types import toggle_os_window_visibility
        for osw, w in shown:
            w.set_user_var(MIN_VAR, "1")
            toggle_os_window_visibility(osw, False)
            home = _destination(boss, w)
            if home:
                w.set_user_var(HOME_VAR, str(home.id))
                home.mark_tab_bar_dirty()
        return "minimized"
    for _, w in floats:
        show(boss, w.id, focus=False)
    boss.set_active_window(floats[-1][1], switch_os_window_if_needed=True)
    return "restored"


def show(boss, window_id: int, *, focus=True) -> bool:
    """Bring one float back (from the palette) and focus it."""
    from kitty.fast_data_types import toggle_os_window_visibility
    w = boss.window_id_map.get(window_id)
    tab = w.tabref() if w is not None else None
    if getattr(w, "_kirx_parked", None):
        import kittymux_drawer
        return kittymux_drawer.reveal(boss, w, focus)
    if tab and (kind := getattr(w, "_kirx_min", None)):
        group = tab.windows.group_for_window(w)
        if not group:
            return False
        boss.set_active_window(group.windows[-1], switch_os_window_if_needed=True)
        if kind == "float" and not _is_float_os(boss, w.os_window_id):
            return float_window(boss, w)  # the focused overlay was not the group base
        return True
    if tab is None or not _is_float_os(boss, tab.os_window_id):
        return False
    if w.user_vars.get(MIN_VAR) == "split":
        return put_back(boss, w)
    w.set_user_var(MIN_VAR, None)
    home = _destination(boss, w)
    if home:
        home.mark_tab_bar_dirty()
    toggle_os_window_visibility(tab.os_window_id, True)
    tab.mark_tab_bar_dirty()
    if focus:
        boss.set_active_window(w, switch_os_window_if_needed=True)
    return True
