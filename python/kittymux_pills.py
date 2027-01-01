"""A tab's restore strip. The terminal grids end above it."""
from __future__ import annotations

from math import ceil
import os

HEIGHT = 34
EDGE = 8
GAP = 6
MIN_WIDTH = 114
WIDTH = 218


def reserve(scale):
    return round((HEIGHT + EDGE) * scale)


def plan(ids, bounds, scale):
    """Half-open device rectangles. Keep overflow available in the sidebar."""
    left, _, right, bottom = bounds
    edge, gap = round(EDGE * scale), round(GAP * scale)
    room = right - left - 2 * edge
    count = min(len(ids), (room + gap) // (round(MIN_WIDTH * scale) + gap))
    if count <= 0:
        return ()
    width = min(round(WIDTH * scale), (room + gap) // count - gap)
    r = right - edge
    top = bottom - reserve(scale)
    boxes = []
    for wid in reversed(ids[-count:]):
        boxes.append((wid, (r - width, top, r, bottom - edge)))
        r -= width + gap
    return tuple(reversed(boxes))


def hit(items, x, y):
    return next((wid for wid, (l, t, r, b) in items if l <= x < r and t <= y < b), None)


def collect(tab, bounds, scale):
    from kittymux_drawer import parked
    if not parked(tab) and not getattr(tab.windows, "_kirx_filtered", False):
        return ()
    # A native dock can own this edge. Never paint over its last rows.
    docks = getattr(tab.windows, "iter_dock_groups", None)
    if not callable(docks) or getattr(tab.windows, "os_window_docks", ()) or any(docks()):
        return ()
    from kittymux_cards import foreground
    from kittymux_closeguard import window_states
    from kittymux_logos import logo_for_cmdlines
    from kittymux_place import clean

    panes = sorted([w for w in tab if getattr(w, "_kirx_min", None)] + list(parked(tab)),
                   key=lambda w: getattr(w, "_kirx_min_order", 0))
    boxes = plan([w.id for w in panes], bounds, scale)
    if not boxes:
        return ()
    visible = panes[-len(boxes):]
    states = window_states(visible)
    result = []
    for w, (wid, rect) in zip(visible, boxes):
        cmd, cwd = foreground(w.child)
        state, agent = states[str(wid)]
        result.append((wid, rect, clean(w.title or agent or "Pane")[:80],
                       clean(os.path.basename(cwd) or cwd)[:80], logo_for_cmdlines([cmd]), state))
    return tuple(result)


def paint(side, width, scale, items, pal, resources, boxes, opacity):
    """Expand the sidebar picture only for a live strip. Keep the rest transparent."""
    from kittymux_barpx import _faded, state_mark
    from kittymux_groups import Row
    from kittymux_paint import Painter, cairo, rgb

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, side.get_height())
    cr = cairo.Context(surface)
    cr.set_source_surface(side)
    cr.paint()
    pt = Painter(cr, scale, pal, resources)
    top = items[0][1][1]
    if opacity >= 1 and side.get_width() < width:
        cr.set_source_rgba(*rgb(pal.bar))
        cr.rectangle(side.get_width(), top, width - side.get_width(), reserve(scale))
        cr.fill()
    # Use the actual text and visible trailing mark in both themes.
    right = width - round(EDGE * scale)
    boxes.clear()
    for wid, rect, title, folder, logo, state in reversed(items):
        title_width, folder_width = pt.text_w(title, 13), pt.text_w(folder, 12)
        tail = 26 if state in ("waiting", "limited", "working", "done", "unread", "error") else 12
        natural = 35 + title_width + (6 + folder_width if folder else 0) + tail
        left = right - min(rect[2] - rect[0], ceil(natural * scale))
        rect = left, rect[1], right, rect[3]
        boxes.append((wid, rect))
        right = left - round(GAP * scale)
        l, t, r, b = (v / scale for v in rect)
        cy = (t + b) / 2
        pt.fill_rrect(l, t, r-l, b-t, (b-t)/2, pal.surface)
        pt.stroke_rrect(l+.5, t+.5, r-l-1, b-t-1, (b-t-1)/2, pal.line, width=1)
        pt.tile(l+8, cy-10, logo, 20)
        state_mark(pt, r-14, cy, Row(0, "", "", state=state), pal)
        end = r - tail
        x = l + 35
        room = end - x
        clipped = natural * scale > rect[2] - rect[0] + .5
        budget = room * .66 if clipped and folder and room > 83 else room
        n = _faded(pt, x, cy, title, 13, pal.text, budget)
        if folder and room - n > 6:
            _faded(pt, x+n+6, cy, folder, 12, pal.faint, room-n-6)
    boxes.reverse()
    return surface


def mouse(tm, tab, items, wid, x, y, button, action):
    """Capture a press until release, including a release over a terminal."""
    from kitty.fast_data_types import (GLFW_MOUSE_BUTTON_LEFT, GLFW_PRESS, GLFW_RELEASE,
                                       get_boss, set_window_being_dragged)
    import kittymux_float
    press = getattr(tm, "_kirx_press", None)
    armed = press and press[0] == "pill"
    if not armed and (press or not items or y < items[0][1][1]):
        return False
    target = hit(items, x, y)
    if button == GLFW_MOUSE_BUTTON_LEFT:
        if action == GLFW_PRESS and target:
            tm.recent_title_bar_mouse_events.clear()
            tm._kirx_press = ("pill", tab.id, target)
            set_window_being_dragged(wid, False, x, y)
        elif action == GLFW_RELEASE and armed:
            tm._kirx_press = None
            set_window_being_dragged()
            if tab and tab is tm.active_tab and press == ("pill", tab.id, target):
                boss = get_boss()
                w = boss.window_id_map.get(target)
                if w and (getattr(w, "_kirx_parked", None) is tab or (w.tabref() is tab and getattr(w, "_kirx_min", None))):
                    kittymux_float.show(boss, target)
    return True
