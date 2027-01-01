"""Card-local drags on kitty 0.51.1. Preview and release share one target.
Keep kitty's native file drops, split insertion and tab ordering. No OS drag
or synthetic tab is needed for a move inside this window.
"""
from __future__ import annotations

import kittymux_motion as motion


def sidebar_target(hits, y):
    tabs = [h for h in hits if h.kind == "tab"]
    for index, h in enumerate(tabs):
        edge = (h.y1 - h.y0) / 8
        if y < h.y0 + edge:
            return "before", h.tab_id
        if y < h.y1 - edge:
            return "tab", h.tab_id
        if y < h.y1:
            return "before", tabs[index + 1].tab_id if index + 1 < len(tabs) else 0
    return "before", 0


def new_tab_area(hits, height, s):
    import kittymux_barpx as bar
    last = max((h.y1 for h in hits if h.kind not in ("act", "down")), default=0) / s
    limit = min([height - bar.BOTTOM] + [h.y0 / s for h in hits if h.kind in ("act", "down") and h.y0 / s > last])
    return last, limit


def paint(pt, hits, pal, width, height, target):
    """Use free space after the final row. Never reserve another row during a drag."""
    if not target:
        return
    import kittymux_barpx as bar
    s = pt.s
    rail = width < bar.RAIL_MAX
    last, limit = new_tab_area(hits, height, s)
    if last + 28 <= limit:
        if target == ("before", 0):
            pt.fill_rrect(8, last + 2, width - 16, 26, 6, pal.accent, .20)
        title, size = ("New tab", 10) if rail else ("+  New tab", 13)
        pt.text((width - pt.text_w(title, size)) / 2 if rail else 16, last + 15, title, size, pal.muted)
    elif target == ("before", 0):
        pt.fill_rrect(8, last-2, width-16, 2, 1, pal.accent)
    for h in hits:
        if h.kind != "tab" or h.tab_id != target[1]:
            continue
        if target[0] == "before":
            pt.fill_rrect(8, h.y0 / s, width-16, 2, 1, pal.accent)
        if target[0] == "tab":
            pt.fill_rrect(8, h.y0 / s, width-16, (h.y1-h.y0)/s, 7, pal.accent, .22)


def target(tm, source, x, y):
    from kitty.fast_data_types import get_boss, viewport_for_window
    import kittymux_pxbar as px

    state = px._S.windows.get(tm.os_window_id, {})
    width, height = viewport_for_window(tm.os_window_id)[2:4]
    if 0 <= x < width and 0 <= y < height:
        if x < state.get("right", 0):
            return sidebar_target(state["hits"], y)
        for wid, (rect, header, _) in state.get("cards", {}).items():
            l, t, r, b = rect
            if wid != source and l <= x < r and t <= y < b:
                w = get_boss().window_id_map.get(wid)
                if w is not None and w.is_visible_in_layout and w.tabref() is tm.active_tab:
                    choice = tm._window_drop_target(tm.active_tab, source, w, x, y)
                    if choice:
                        return ("pane", wid, 5, None) if y < header[3] else ("pane", wid, *choice)
    return ("none", 0)


class Drag:
    def __init__(self, boss, tm, source):
        self.boss, self.tm, self.source = boss, tm, source
        self.previous = boss.mouse_handler
        self.window = boss.window_id_map[source]
        self.window.actions_on_focus_change.append(self.focus)
        self.window.actions_on_removal.append(self.cancel)

    def focus(self, window, focused):
        if not focused:
            self.cancel()

    def preview(self, dest):
        if getattr(self.tm, "_kirx_drop", None) != dest:
            motion.preview(self.tm, dest)
            self.tm._kirx_drop = dest
            self.tm.mark_tab_bar_dirty()

    def cancel(self, *_):
        from kitty.fast_data_types import redirect_mouse_handling
        if getattr(self.boss, "_kirx_drag", None) is not self:
            return
        if self.focus in self.window.actions_on_focus_change:
            self.window.actions_on_focus_change.remove(self.focus)
        if not self.window.destroyed and self.cancel in self.window.actions_on_removal:
            self.window.actions_on_removal.remove(self.cancel)
        if self.boss.mouse_handler is self:
            self.boss.mouse_handler = self.previous
            redirect_mouse_handling(False)
        self.boss._kirx_drag = None
        self.preview(None)

    def __call__(self, ev):
        from kitty.fast_data_types import GLFW_MOUSE_BUTTON_LEFT, GLFW_RELEASE
        try:
            tm, boss = self.tm, self.boss
            w = boss.window_id_map.get(self.source)
            if w is None or tm.active_window is not w or tm.active_tab is not getattr(tm, "_kirx_owner", None):
                self.cancel()
                return
            dest = target(tm, w.id, ev.x, ev.y)
            if ev.button == -1:
                if ev.currently_pressed_button == GLFW_MOUSE_BUTTON_LEFT:
                    self.preview(dest)
                else:
                    self.cancel()  # Lost the release while outside the window.
            elif ev.button == GLFW_MOUSE_BUTTON_LEFT and ev.action == GLFW_RELEASE:
                self.cancel()
                kind, ident = dest[:2]
                if kind == "before":
                    tm._insert_window_as_tab(w, ident)
                elif kind == "tab" and ident != w.tab_id and tm.tab_for_id(ident):
                    boss._move_window_to(w, target_tab_id=ident)
                elif kind == "pane":
                    other = boss.window_id_map[ident]
                    if dest[3] is None:
                        tm.active_tab.swap_windows(w, other)
                    else:
                        boss._insert_window_in_direction(w, other, dest[3])
                    motion.pulse(tm, ("land", w.id), "land")
            else:
                self.cancel()
        except Exception:
            self.cancel()
            from kittymux_barsize import _debug_exc
            _debug_exc()


def start(tm, x, y):
    from kitty.fast_data_types import (get_boss, get_options, get_window_being_dragged,
                                      redirect_mouse_handling, set_window_being_dragged)
    wid, started, sx, sy = get_window_being_dragged()
    if not wid or started or tm.wm_class == "kittymux-float":
        return False
    threshold = get_options().drag_threshold
    if not threshold or (sx-x)**2 + (sy-y)**2 <= threshold**2:
        return True
    boss = get_boss()
    if boss.mouse_handler not in (None, boss.visual_window_select_mouse_handler) or boss.current_visual_select:
        return False
    if wid not in boss.window_id_map:
        set_window_being_dragged()
        return True
    set_window_being_dragged()
    tm.recent_title_bar_mouse_events.clear()
    drag = Drag(boss, tm, wid)
    boss._kirx_drag = boss.mouse_handler = drag
    redirect_mouse_handling(True)
    try:
        drag.preview(target(tm, wid, x, y))
    except Exception:
        drag.cancel()
        from kittymux_barsize import _debug_exc
        _debug_exc()
    return True


def keys(original):
    def handle(boss, ev):
        drag = getattr(boss, "_kirx_drag", None)
        if drag:
            from kitty.fast_data_types import GLFW_FKEY_ESCAPE
            drag.cancel()
            if ev.key == GLFW_FKEY_ESCAPE:
                return True
        return original(boss, ev)
    return handle


def drop(original):
    def handle(boss, osw, data, from_self, x, y):
        tm = boss.os_window_map.get(osw)
        if getattr(tm, "_kirx_owner", None) and isinstance(data, dict) and "text/uri-list" in data:
            import kittymux_pxbar as px
            from kittymux_cards import hit
            for wid, card in px._S.windows.get(osw, {}).get("cards", {}).items():
                w = boss.window_id_map.get(wid)
                if not w or not w.is_visible_in_layout:
                    continue
                if hit(card, x, y) or tm._find_window_at(x, y) is w:
                    # Kitty quotes URIs only at a shell-integrated prompt.
                    # A raw agent gets the same safe, single-line paths.
                    import shlex
                    from kitty.utils import parse_uri_list
                    raw = data["text/uri-list"].decode("utf-8", "replace")
                    urls = list(parse_uri_list(raw))
                    if urls and all(u.startswith("/") and u.isprintable() for u in urls):
                        return w.paste_with_actions(shlex.join(urls), from_drop=True)
                    return w.on_drop(data)
        return original(boss, osw, data, from_self, x, y)
    return handle


def install():
    from kitty.boss import Boss
    from kittymux_barsize import _hook
    _hook(Boss, "dispatch_possible_special_key", keys)
    _hook(Boss, "on_drop", drop)
