"""Keep a minimised group in its own tab. Only geometry sees a shorter list.

Kitty still owns every child, focus transition, close request and save. A
normal focus action (including inbox jump) brings the group back into view.
"""
from __future__ import annotations

from copy import copy
import time

import kittymux_drawer as drawers


def hidden(group):
    return bool(group.windows and getattr(group.windows[0], "_kirx_min", None))


def visible(tab):
    return [g for g in tab.windows.groups if not hidden(g)]


def has_parked(tab):
    return bool(drawers.parked(tab) or getattr(getattr(tab, "windows", None), "_kirx_filtered", False))


def count(tab):
    if getattr(tab.windows, "_kirx_filtered", False):
        return len(visible(tab))
    return getattr(tab.windows, "num_groups", 1)


def minimise(tab, w, kind):
    from kittymux_float import notice

    groups = visible(tab)
    group = tab.windows.group_for_window(w)
    if group not in groups or len(groups) < 2:
        notice(w, "Keep one pane in this tab")
        return False
    other = next(g for g in groups if g is not group)
    layout = tab.current_layout
    # Never snapshot the zero-width siblings of a maximised split.
    for axis in tuple(layout.layout_state().get("maximized", ())):
        tab.layout_action("maximize", ("horizontal" if axis["is_horizontal"] else "vertical",))
    before = layout.layout_state().get("pairs")
    base = group.windows[0]
    base._kirx_min = kind
    base._kirx_min_order = time.monotonic_ns()
    tab.windows._kirx_filtered = True
    if tab.windows.active_group is group:
        tab.windows.set_active_group(other.id)
    tab.relayout()
    base._kirx_saved = (before, layout.layout_state().get("pairs"))
    tab.mark_tab_bar_dirty()
    return True


def filtered(windows):
    """A shallow view keeps the real groups and their screens. Never edit
    the membership or history of kitty's WindowList during a layout."""
    if not getattr(windows, "_kirx_filtered", False):
        return windows
    active = windows.active_main_group
    groups = []
    for g in windows.groups:
        if not hidden(g):
            groups.append(g)
        else:
            for part in (g, *g.docks):
                for w in part:
                    w.set_visible_in_layout(False)
    if len(groups) == len(windows.groups):
        windows._kirx_filtered = False
        return windows
    view = copy(windows)
    view._kirx_filtered = False
    view.groups = groups
    view._active_group_idx = groups.index(active) if active in groups else 0
    return view


def layout(original):
    def apply(self, all_windows):
        return original(self, filtered(all_windows))
    return apply


def focus(original):
    def changed(tab):
        group = tab.windows.active_main_group
        if not group or not hidden(group):
            return original(tab)
        w = group.windows[0]
        w._kirx_min = None
        before, after = getattr(w, "_kirx_saved", (None, None))
        w._kirx_saved = None
        ly = tab.current_layout
        if before and after and ly.layout_state().get("pairs") == after:
            tree = type(ly.pairs_root)()
            tree.unserialize(before, lambda gid: gid)
            if set(tree.all_window_ids()) == {g.id for g in visible(tab)}:
                ly.pairs_root = tree
        original(tab)
        tab.relayout()
    return changed


def listing(original):
    def as_dict(w, *args, **kwargs):
        result = original(w, *args, **kwargs)
        if kind := getattr(w, "_kirx_min", None):
            # Runtime only. User vars become --var arguments in session files.
            result["kirx_minimised"] = kind
        if getattr(w, "_kirx_parked", None):
            result["kirx_drawer_hidden"] = True
        return result
    return as_dict


def question(boss, tm, tabs, noun, answer):
    def targets(scope):
        return {w.id for tab in scope for w in tab if getattr(w, "_kirx_min", None)} | {
            w.id for tab in scope for w in drawers.parked(tab)}

    ids = targets(tabs)
    if not ids:
        return False
    if tm.confirm_close_window_id and tm.confirm_close_window_id in boss.window_id_map:
        return True

    members = {w.id for tab in tabs for w in tab}

    def finish(ok, *_):
        tm.confirm_close_window_id = 0
        scope = list(tm) if noun == "window" else tabs
        approved = ok and targets(scope) == ids and members == {w.id for tab in scope for w in tab}
        if approved:
            for tab in scope:
                for w in drawers.parked(tab):
                    drawers.forget(w)
                    boss.mark_window_for_close(w)
        answer(approved)

    label = "pane" if len(ids) == 1 else "panes"
    popup = boss.confirm(f"Close this {noun}, including {len(ids)} minimised {label}?", finish,
                         window=tm.active_window, title="Confirm close", confirm_on_accept=False)
    tm.confirm_close_window_id = popup.id
    return True


def close_tab(original):
    def ask(boss, tab):
        tm = tab.tab_manager_ref()
        if tm and (drawers.parked(tab) or any(getattr(w, "_kirx_min", None) for w in tab)):
            if tm.active_tab is not tab:
                tm.set_active_tab(tab)
            def answer(ok):
                if ok and boss.tab_for_id(tab.id) is tab:
                    original(boss, tab)
            if question(boss, tm, [tab], "tab", answer):
                return
        return original(boss, tab)
    return ask


def close_os(original):
    def ask(boss, os_window_id):
        tm = boss.os_window_map.get(os_window_id)
        if tm and question(boss, tm, list(tm), "window",
                           lambda ok: boss.handle_close_os_window_confirmation(ok, os_window_id)):
            return
        return original(boss, os_window_id)
    return ask


def install():
    from kitty.boss import Boss
    from kitty.tabs import Tab
    from kitty.window import Window
    from kitty.layout.base import Layout
    from kittymux_barsize import _hook

    return all(_hook(owner, name, make) for owner, name, make in (
        (Layout, "__call__", layout), (Layout, "update_visibility", layout),
        (Tab, "active_window_changed", focus), (Window, "as_dict", listing),
        (Boss, "close_tab_no_confirm", close_tab), (Boss, "confirm_os_window_close", close_os)))


def text_rows(tm, tid, index, screen, start, stop, draw, paint):
    """Use only lines left within kitty's per-tab title limit."""
    if not tm:
        return start
    if index == 1 and paint:
        tm._kirx_text_hits = {}
    tab = tm.tab_for_id(tid)
    if not tab or not has_parked(tab):
        return start
    import kittymux_closeguard
    from kittymux_place import clean

    panes = [w for w in tab if getattr(w, "_kirx_min", None)] + list(drawers.parked(tab))
    states = kittymux_closeguard.window_states(panes)
    for w in panes:
        if start + 1 >= stop:
            break
        start += 1
        if paint:
            screen.cursor.y = start
            tm._kirx_text_hits[start] = w.id
            draw(clean(w.title or "Pane"), states[str(w.id)][0])
    return start


def text_click(tm, y, action):
    from kitty.fast_data_types import GLFW_PRESS, GLFW_RELEASE, get_boss
    import kittymux_float
    bar = tm.tab_bar
    row = int((y - bar.window_geometry.top) // bar.cell_height)
    wid = getattr(tm, "_kirx_text_hits", {}).get(row)
    if action == GLFW_PRESS:
        tm._kirx_text_press = wid
        return bool(wid)
    if action == GLFW_RELEASE and getattr(tm, "_kirx_text_press", None):
        pressed, tm._kirx_text_press = tm._kirx_text_press, None
        if wid == pressed:
            kittymux_float.show(get_boss(), wid)
        return True
    return False
