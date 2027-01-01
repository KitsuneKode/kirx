"""Optional left-sidebar header atlas. No kitty or graphics imports on the off path."""

from __future__ import annotations

import ctypes as ct
from functools import lru_cache
import os
import sys
from pathlib import Path

import kittymux_atlas as atlas
import kittymux_minimise
import kittymux_pills as pills

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "native/target/release/libcards_encode.so"
if not LIB.is_file():  # Pre-workspace install.
    LIB = ROOT / "native/cards-encode/target/release/libcards_encode.so"
PIPE = str(ROOT / "assets/shaders/kittymux-pxbar-cards.pipeline")
ACTIONS = ("right", "down", "float", "minimise", "zoom", "close")
FLOAT_ACTIONS = ("back", "minimise", "zoom", "close")


def card(rect, bounds, scale):
    return tuple(
        v + (1 if i < 2 else -1) * round((8 if v == edge else 4) * scale)
        for i, (v, edge) in enumerate(zip(rect, bounds))
    )


def targets(rect, scale, active, name_width, actions=ACTIONS):
    l, t, r, _ = rect
    bottom = t + round(36 * scale)
    buttons = ()
    # Reserve the same space before hover. Long titles fade before controls.
    span = 26 * len(actions) + 10
    if r - l >= (span + 40) * scale:
        buttons = tuple(
            (
                name,
                (
                    r - round((span - 2 - 26 * i) * scale),
                    t + round(7 * scale),
                    r - round((span - 24 - 26 * i) * scale),
                    t + round(29 * scale),
                ),
            )
            for i, name in enumerate(actions)
        )
    return (l, t, buttons[0][1][0] if buttons else r, bottom), buttons


_held = globals().get("_held", {})      # file → the descriptor it was loaded through; a module reload keeps it


@lru_cache(maxsize=1)
def encoder():
    """The PNG encoder, or None when this build cannot draw cards. Remembered either way until the next reload."""
    # The loader knows a library by its path, so after an upgrade it hands a running kitty the OLD one again. A descriptor that
    # stays open is a name nothing else has had; a file that did not change is still mapped only once.
    try:
        st = os.stat(LIB)
        key = st.st_dev, st.st_ino, st.st_mtime_ns
        if key not in _held:
            _held[key] = os.open(LIB, os.O_RDONLY | os.O_CLOEXEC)
        fn = ct.CDLL(f"/proc/self/fd/{_held[key]}").encode
    except (OSError, AttributeError):
        return None
    fn.argtypes = [ct.c_void_p, ct.c_size_t, ct.c_size_t, ct.c_void_p, ct.c_size_t]
    fn.restype = ct.c_size_t
    # The row map is stored as colours: a build that rounds them (not PNG colour type 6) blanks panes.
    out = ct.create_string_buffer(256)
    return fn if 26 <= fn(b"\xff" * 4, 1, 1, out, 256) <= 256 and out.raw[25] == 6 else None


def available():
    return sys.byteorder == "little" and LIB.is_file() and os.path.isfile(PIPE) and encoder() is not None


def ready():
    from kitty.fast_data_types import get_options
    from kitty.shaders.slang import load_shader_programs as loader, CUSTOM_END_PROGRAM

    return (
        not getattr(get_options(), "background_tint", 0)
        and PIPE in get_options().custom_shaders
        and PIPE in loader.custom_shaders
        and getattr(loader, "_kirx_cards_ok", False)
        and not loader.custom_shader_errors
        and CUSTOM_END_PROGRAM in loader.last_built_custom_shaders
    )


def outer_box(g):
    s = g.spaces
    return g.left - s.left, g.top - s.top, g.right + s.right, g.bottom + s.bottom


def reshape(g, bounds, scale, pad, cell, strip=0):
    outer = outer_box(g)
    # Only the bottom row gives up space for the strip. Kitty resizes
    # its PTYs to these cell counts, including full-screen applications.
    if strip and outer[3] == bounds[3] + strip:
        outer = (*outer[:3], bounds[3])
    l, t, r, b = card(outer, bounds, scale)
    # The existing pixel bar imposes 8 pt. Preserve padding above that floor.
    x = l + (round(10 * scale) if pad[0] <= round(32 * scale / 3) else pad[0])
    y = t + max(round(38 * scale), pad[1])
    cw, ch = cell
    nx = (r - x - max(round(10 * scale), pad[2])) // cw
    ny = (b - y - max(round(6 * scale), pad[3])) // ch
    if min(nx, ny) < 1:
        return None
    right, bottom = x + nx * cw, y + ny * ch
    return g._replace(
        left=x,
        top=y,
        right=right,
        bottom=bottom,
        xnum=nx,
        ynum=ny,
        spaces=type(g.spaces)(x - outer[0], y - outer[1], outer[2] - right, outer[3] - bottom),
        compensatory=type(g.spaces)(),
    )


def hit(card, x, y):
    """Use the published half-open rectangles, including gaps between buttons."""
    (left, top, right, _), drag, buttons = card
    if left <= x < right and top <= y < drag[3]:
        for name, (l, t, r, b) in buttons:
            if l <= x < r and t <= y < b:
                return name
        return "header"
    return None


def activate(tab, w, action):
    from kitty.fast_data_types import get_boss

    boss = get_boss()
    if w is None or tab is None:
        return
    if tab.active_window is not w:
        if action not in ("minimise", "float", "zoom") or not hasattr(tab, "windows"):
            return
        group = tab.windows.active_group
        if not group or group.windows[0] is not w:
            return
    if action in ("right", "down"):
        where = "vsplit" if action == "right" else "hsplit"
        boss.combine(f"launch --location={where} --cwd=current", window_for_dispatch=w)
    elif action == "minimise":
        import kittymux_float
        kittymux_float.minimise(boss, w)
    elif action in ("zoom", "restore"):
        from kitty.fast_data_types import toggle_maximized
        if getattr(tab.tab_manager_ref(), "wm_class", "") == "kittymux-float" or kittymux_minimise.count(tab) == 1:
            tab._kirx_maximized = toggle_maximized(tab.os_window_id)
            tab.mark_tab_bar_dirty()
            return
        from kittymux_zoom import maximized_axes, zoom_actions

        layout = tab.current_layout
        if layout.name != "splits":
            if "stack" in tab.enabled_layouts:
                tab.toggle_layout("stack")
            return
        state = {"layout_state": layout.layout_state(), "groups": tab.list_groups()}
        path = layout.pairs_root.find_window_in_tree(tab.windows.active_group.id)
        axes = {"horizontal" if p.horizontal else "vertical" for p, _ in path or () if not p.is_redundant}
        for _, name, axis in zoom_actions(layout.name, maximized_axes(state, w.id), axes):
            tab.layout_action(name, (axis,))
    elif action in ("float", "back", "close"):
        if action == "back":
            action = "float"
        args = ("toggle",) if action == "float" else ("window", "click ×")
        boss.run_kitten_with_metadata(str(ROOT / "python" / f"{action}-kit.py"), args=args, window=w)


def title_mouse(original):
    def handle(tm, wid, x, y, button, mods, action):
        tab = getattr(tm, "_kirx_owner", None)
        press = getattr(tm, "_kirx_press", None)
        if not press and (tab is None or tm.active_tab is not tab):
            return original(tm, wid, x, y, button, mods, action)
        from kitty.fast_data_types import (
            GLFW_MOUSE_BUTTON_LEFT, GLFW_PRESS, GLFW_RELEASE, get_boss,
            get_window_being_dragged, set_window_being_dragged, mark_os_window_dirty,
        )
        import kittymux_pxbar as px

        if press and button == -1:
            return  # A button can never start a native pane drag.

        events = tm.recent_title_bar_mouse_events
        state = px._S.windows.get(tm.os_window_id, {})
        boxes = state.get("pills", ())
        if (boxes or press) and pills.mouse(tm, tab, boxes, wid, x, y, button, action):
            return
        cards = state.get("cards", {})
        if boxes and not press and wid in cards and y >= cards[wid][1][3] and not get_window_being_dragged()[0]:
            return  # Extra title area beside the cells is never a drag handle.
        target = hit(cards[wid], x, y) if wid in cards else None
        if button == -1 and not press:
            import kittymux_panedrag
            if kittymux_panedrag.start(tm, x, y):
                return
        if button != GLFW_MOUSE_BUTTON_LEFT:
            from kitty.fast_data_types import GLFW_MOUSE_BUTTON_RIGHT
            if button == GLFW_MOUSE_BUTTON_RIGHT and target:
                if action == GLFW_RELEASE:
                    from kittymux_barsize import _open_tab_menu
                    w = get_boss().window_id_map.get(wid)
                    if w is not None and w.tabref() is tab:
                        tab.set_active_window(w)
                        _open_tab_menu(tm, tab.id, x, y)
                return
            return original(tm, wid, x, y, button, mods, action)
        if action == GLFW_PRESS:
            tm._kirx_press = None
            if target in ACTIONS or target in ("back", "restore"):
                events.clear()
                tm._kirx_press = wid, target, tab.active_window
                mark_os_window_dirty(tm.os_window_id)
                # Native pending drag routes release back here even over text.
                set_window_being_dragged(wid, False, x, y)
                return
        elif action == GLFW_RELEASE:
            dragged, started = get_window_being_dragged()[:2]
            if press:
                tm._kirx_press = None
                mark_os_window_dirty(tm.os_window_id)
                set_window_being_dragged()
                if tab and tab is tm.active_tab and dragged == wid and press == (wid, target, tab.active_window):
                    w = get_boss().window_id_map.get(wid)
                    if w is not None and w is not tab.active_window and w.tabref() is tab:
                        tab.set_active_window(w)
                    activate(tab, w, target)
                return
            if not started and wid in cards:
                # Kitty normally opens the rename dialog on a double click.
                set_window_being_dragged()
                events.add(button, mods, action, x, y, wid)
                if events.click_count() == 2:
                    events.clear()
                    if target == "header":
                        activate(tab, get_boss().window_id_map.get(wid), "zoom")
                return
        return original(tm, wid, x, y, button, mods, action)

    return handle


def padding(original):
    def update(w):
        header = getattr(w, "_kirx_header", None)
        if not header:
            return original(w)
        from kitty.fast_data_types import set_window_padding

        # mouse.c checks terminal padding BEFORE the title rectangle. Leave
        # the cells and every other edge alone, even on a padding update.
        l, t, r, b = (w.effective_padding(edge) for edge in ("left", "top", "right", "bottom"))
        set_window_padding(w.os_window_id, w.tab_id, w.id, l, min(t, w.geometry.top - header[3]), r, b)

    return update


def install():
    from kitty.constants import version
    if tuple(version)[:3] != (0, 51, 1):
        return False
    from kitty.tabs import Tab, TabManager
    from kitty.window import Window
    from kitty.window_title_bar import WindowTitleBarScreen
    from kitty.fast_data_types import set_window_title_bar_render_data
    from kitty.window_list import WindowGroup
    from kitty.shaders.slang import load_shader_programs
    from kittymux_barsize import _hook

    import kittymux_panedrag
    import kittymux_floatbar
    kittymux_panedrag.install()
    kittymux_floatbar.install()

    def geometry(original):
        def apply(group, g):
            header = None
            if group.windows:
                w = group.windows[0]
                tab = w.tabref()
                setup = getattr(tab, "_kirx_cards", None)
                if setup:
                    bounds, scale, cell = setup[:3]
                    strip = setup[3] if len(setup) > 3 else 0
                    pad = tuple(w.effective_padding(side) for side in ("left", "top", "right", "bottom"))
                    new = reshape(g, bounds, scale, pad, cell, strip)
                    if new:
                        g = new
                        rect = card(outer_box(g), bounds, scale)
                        header = (*rect[:3], rect[1] + round(36 * scale))
                        for win in group.windows:
                            win.show_title_bar = False
                    else:
                        tab._kirx_small = True
            for win in group.windows:
                win._kirx_header = header
                if not header and getattr(win, "_kirx_title", None):
                    set_window_title_bar_render_data(win.os_window_id, win.tab_id, win.id, win._kirx_title.screen, 0, 0, 0, 0)
                    win._kirx_title = None
            result = original(group, g)
            if header:
                # A real title screen gives mouse.c its own routing region.
                # The shader covers its blank cells with the published strip.
                for win in group.windows:
                    if getattr(win, "_kirx_above", False):
                        continue
                    if not getattr(win, "_kirx_title", None):
                        win._kirx_title = WindowTitleBarScreen(*cell)
                    area = header
                    if strip and outer_box(g)[3] == bounds[3]:
                        # C checks this window's terminal first. Extend its
                        # blank title screen down through the reserved strip.
                        # Stay within this column, clear of all other grids.
                        left, _, right, _ = outer_box(g)
                        area = left, header[1], right, bounds[3] + strip
                    set_window_title_bar_render_data(win.os_window_id, win.tab_id, win.id, win._kirx_title.screen, *area)
            return result

        return apply

    def layout(original):
        def apply(tab):
            tab._kirx_small = False
            result = original(tab)
            tm = tab.tab_manager_ref()
            if (
                tm
                and tm.active_tab is tab
                and not getattr(tm, "_kirx_busy", False)
                and getattr(tm, "_kirx_owner", None)
            ):
                tm.mark_tab_bar_dirty()
            return result

        return apply

    def compile_shader(original):
        def apply(loader, *args, **kw):
            from kitty.fast_data_types import get_boss
            import kittymux_pxbar as px

            # Kitty clears its errors after displaying them. Latch success at
            # compile time, including failures that leave another group loaded.
            loader._kirx_cards_ok = False
            boss = get_boss()
            managers = list(boss.os_window_map.values()) if boss else []
            for tm in managers:
                if getattr(tm, "_kirx_owner", None):
                    px.clear(tm.os_window_id)
            try:
                result = original(loader, *args, **kw)
                if PIPE in loader.custom_shaders:
                    if loader.custom_shader_errors:
                        from kittymux_layout import PXBAR_PIPELINE

                        opts = loader.get_options()
                        opts.custom_shaders = tuple(
                            PXBAR_PIPELINE if path == PIPE else path for path in loader.custom_shaders
                        )
                        return original(loader, *args, **kw)
                    loader._kirx_cards_ok = True
                return result
            finally:
                for tm in managers:
                    tm.mark_tab_bar_dirty()

        return apply

    return (
        _hook(TabManager, "handle_window_title_bar_mouse", title_mouse)
        and _hook(Window, "update_effective_padding", padding)
        and _hook(WindowGroup, "set_content_geometry", geometry)
        and _hook(Tab, "relayout", layout)
        and _hook(type(load_shader_programs), "compile_custom_shaders", compile_shader)
    )


def reset(tm):
    owner = getattr(tm, "_kirx_owner", None)
    if owner is not None:
        if getattr(tm, "_kirx_drop", None):
            from kitty.fast_data_types import get_boss
            drag = getattr(get_boss(), "_kirx_drag", None)
            if drag and drag.tm is tm:
                drag.cancel()
        tm._kirx_owner = None
        if getattr(tm, "_kirx_press", None):
            # Keep the native release capture, but invalidate the old target.
            tm._kirx_press = (0, None)
        owner._kirx_cards = None
        owner.relayout()


def foreground(child):
    """Like the sidebar, read only the pty leader. Child.foreground_cmdline
    and foreground_cwd each enumerate the whole process table on Linux."""
    try:
        pid = os.tcgetpgrp(child.child_fd)
        if pid > 0:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                cmd = [arg.decode("utf-8", "replace") for arg in f.read(8192).split(b"\0") if arg]
            if cmd:
                return cmd, os.readlink(f"/proc/{pid}/cwd")
    except (OSError, ValueError, TypeError):
        pass
    return child.argv or (), child.current_cwd or child.cwd or ""


def agent_title(agent, title, project):
    import kittymux_agents as agents
    import kittymux_titles as titles

    task = titles.tidy(title, agent, project)
    if (
        task.kind == titles.PLAIN
        and task.text
        and task.text != project
        and not agents.is_default_title(task.text, agent)
    ):
        return titles.shorten(task.text, 80)
    return agents.product_label(agent)


def disambiguate(panes):
    # A prefix stays visible even when the folder and name fade away.
    names = [p[3] for p in panes]
    return tuple(
        (wid, rect, active, f"{i} · {name}" if names.count(name) > 1 else name, path, mark)
        for i, (wid, rect, active, name, path, mark) in enumerate(panes, 1)
    )


def shape(tab, setup):
    """What decides whether every pane can hold a card, read while the ordinary layout is up."""
    sides = ("left", "top", "right", "bottom")
    zoomed = tab.current_layout.layout_state().get("maximized")
    return tab.id, setup, zoomed and tab.windows.active_group.id, tuple(
        (g.id, g.windows[0].geometry, tuple(g.windows[0].effective_padding(side) for side in sides))
        for g in tab.windows.iter_visible_groups()
    )


def scene(tm, width, height, drawn):
    """`drawn`: device px per logical px of the sidebar. It includes the font's size, so it decides whether the bar is the rail."""
    from kitty.fast_data_types import get_options, pt_to_px, viewport_for_window
    import kittymux_agents as agents
    from kittymux_place import clean
    import kittymux_ports

    tab = tm.active_tab
    osw = tm.os_window_id
    tm._kirx_busy = True
    try:
        central, _, vw, vh, cw, ch = viewport_for_window(osw)
        scale = max(1, pt_to_px(72, osw) / 96)
        bounds = (central.left, 0, vw, vh)
        if (
            not tab
            or not ready()
            or not available()
            or not install()
            or vh != height
            or max(vw, vh) > 4095
            or width * height > 8_000_000
        ):
            reset(tm)
            return None
        groups = list(tab.windows.iter_visible_groups())
        packing = atlas.plan(width, height, vw, scale, drawn, len(groups), cw)
        if packing is None:
            reset(tm)
            return None
        items = pills.collect(tab, bounds, scale)
        strip = pills.reserve(scale) if items else 0
        bounds = (*bounds[:3], vh - strip)
        setup = bounds, scale, (cw, ch), strip
        if getattr(tm, "_kirx_owner", None) is None and getattr(tm, "_kirx_rejected", None) == shape(tab, setup):
            return None                     # it did not fit and nothing changed: do not resize the panes to find out again
        if getattr(tm, "_kirx_owner", None) is not tab or getattr(tab, "_kirx_cards", None) != setup:
            if getattr(tm, "_kirx_owner", None) is not tab:
                reset(tm)
            tm._kirx_owner = tab
            tab._kirx_cards = setup
            tab.relayout()
        if tab._kirx_small:
            # Splits maximizes by shrinking siblings to one cell. Keep the
            # zoomed pane's title available for restore, omit those slivers.
            if tab.current_layout.layout_state().get("maximized"):
                groups = [g for g in groups if getattr(g.windows[0], "_kirx_header", None)]
            else:
                groups = []
            if tab.windows.active_group not in groups:
                reset(tm)
                tm._kirx_rejected = shape(tab, setup)
                return None
        if strip and any(outer_box(g.windows[0].geometry)[3] > bounds[3] for g in groups):
            # A layout that did not yield the strip gets ordinary panes.
            # The sidebar and palette remain available without hiding text.
            reset(tm)
            tm._kirx_rejected = shape(tab, setup)
            return None
        tm._kirx_rejected = None
        panes = []
        floating = getattr(tm, "wm_class", "") == "kittymux-float"
        layout = getattr(tab, "current_layout", None)
        hidden = max(0, kittymux_minimise.count(tab) - 1)
        zoom = getattr(tab, "_kirx_maximized", False) if floating or not hidden else (
            layout.name == "stack" or bool(layout.layout_state().get("maximized")))
        actions = FLOAT_ACTIONS if floating else ACTIONS
        if zoom:
            actions = tuple("restore" if a == "zoom" else a for a in actions)
        for group in groups:
            w = group.windows[0]
            rect = card(outer_box(w.geometry), bounds, scale)
            cmd, cwd = foreground(w.child)
            agent = agents.agent_in(cmd)
            name = os.path.basename(cmd[0]).lstrip("-") if cmd else "shell"
            if agent:
                name = agent_title(agent, w.title, os.path.basename(cwd))
            home = os.path.expanduser("~")
            if cwd == home or cwd.startswith(home + "/"):
                cwd = "~" + cwd[len(home) :]
            if group is tab.windows.active_group:
                import kittymux_closeguard as guard
                if zoom and hidden and not floating:
                    name = f"{hidden} hidden · {name}"
                if guard.asking(w.id):
                    name = guard.text()
                name = getattr(w, "_kirx_notice", "") or name
            panes.append(
                (
                    w.id,
                    rect,
                    group is tab.windows.active_group,
                    clean(name)[:80],
                    clean(cwd)[:240] + kittymux_ports.header(w),
                    agents.brand_of(agent) if agent else "",
                )
            )
        import kittymux_switches
        opts = get_options()
        accent = None
        if kittymux_switches.enabled("card-focus-color"):
            # gated_conf disables kitty's border and retains its configured
            # colour in bell_border_color, as for the rest of the sidebar.
            border = opts.active_border_color
            if border is None:
                border = opts.bell_border_color
            if border is not None:
                accent = int(border)
        return scale, packing, disambiguate(panes), int(opts.background), opts.background_opacity, vw, accent, actions, getattr(tm, "_kirx_drop", None), items
    finally:
        tm._kirx_busy = False


def glyphs(cr, scale, y, color, actions):
    from kittymux_paint import rrect, rgb

    cr.save()
    cr.translate(0, y)
    cr.scale(scale, scale)
    cr.set_line_width(1.2)
    cr.set_source_rgba(*rgb(color))
    for i, action in enumerate(actions):
        cr.save()
        cr.translate(11 + i * 22, 18)
        if action in ("right", "down"):
            rrect(cr, -6, -5, 12, 10, 2)
            cr.move_to(*((0, -5) if i == 0 else (-6, 0)))
            cr.line_to(*((0, 5) if i == 0 else (6, 0)))
        elif action == "float":
            cr.move_to(-3, 3)
            cr.line_to(-6, 3)
            cr.line_to(-6, -5)
            cr.line_to(3, -5)
            cr.line_to(3, -2)
            rrect(cr, -3, -2, 9, 8, 1)
        elif action == "minimise":
            cr.move_to(-5, 4)
            cr.line_to(5, 4)
        elif action == "back":
            rrect(cr, -6, -5, 12, 10, 2)
            cr.move_to(-2, -5)
            cr.line_to(-2, 5)
            cr.move_to(1, -2)
            cr.line_to(-1, 0)
            cr.line_to(1, 2)
            cr.move_to(-1, 0)
            cr.line_to(4, 0)
        elif action == "restore":
            for d in (-1, 1):
                cr.move_to(5*d, -d)
                cr.line_to(d, -d)
                cr.line_to(d, -5*d)
                cr.move_to(d, -d)
                cr.line_to(5*d, -5*d)
        elif action == "zoom":
            for d in (-1, 1):
                cr.move_to(d, -d)
                cr.line_to(5 * d, -5 * d)
                cr.rel_line_to(-4 * d, 0)
                cr.move_to(5 * d, -5 * d)
                cr.rel_line_to(0, 4 * d)
        else:
            for d in (-1, 1):
                cr.move_to(-4, 4 * d)
                cr.line_to(4, -4 * d)
        cr.stroke()
        cr.restore()
    cr.restore()


def encode(side, scene, pal, resources, height, bar_scale, hits, pill_hits=None):
    from kittymux_paint import Painter, cairo, rgb
    from kittymux_theme import pane_lines
    from kittymux_barpx import _faded, _mark

    scale, packing, panes, bg, opacity, viewport, accent = scene[:7]
    actions, drop = scene[7:9] or (ACTIONS, None)
    items = scene[9] if len(scene) > 9 else ()
    span = 26 * len(actions) + 10
    panes = sorted(panes, key=lambda p: p[1])        # the row map counts them from the left
    width, h = side.get_width(), round(36 * scale)
    strip, title = packing.strip, packing.title
    titles = cairo.ImageSurface(cairo.FORMAT_A8, title, max(1, len(panes)) * strip)
    ink = cairo.Context(titles)
    pt = Painter(ink, scale, pal, resources)
    buttons = cairo.ImageSurface(cairo.FORMAT_A8, packing.buttons, strip)
    glyphs(cairo.Context(buttons), scale, -((h - strip) // 2), pal.muted, actions)

    # CARD_FORMAT marks this layout of the picture (kittymux-panefocus.slang looks for it too): change it with the layout, so that a
    # shader never reads a picture from before an upgrade.
    # Keep field indices in sync with kittymux-cards.slang. Field 5 retains
    # the focus index even on headers that cannot fit all the buttons.
    slot = atlas.CardField
    fields = [0] * slot.CONTROL_MASK
    fields[slot.FORMAT_TAG] = atlas.CARD_FORMAT
    fields[slot.PILL_HEIGHT] = pills.reserve(scale) if items else 0
    fields[slot.PANE_COUNT] = len(panes)
    fields[slot.INK_MARGIN] = packing.margin
    fields[slot.HEADER_HEIGHT] = h
    fields[slot.BAR_WIDTH] = width
    fields[slot.PANE_OPACITY] = round(opacity * 4095)
    fields[slot.TITLE_WIDTH] = title
    fields[slot.STRIP_HEIGHT] = strip
    fields[slot.BUTTON_WIDTH] = packing.buttons
    enabled = preview = 0
    for i, (wid, rect, active, name, path, mark) in enumerate(panes):
        drag, controls = targets(rect, scale, active, pt.text_w(name, 13), actions)
        if controls:
            enabled |= 1 << i
        if drop and drop[0] == "pane" and drop[1] == wid:
            preview = (i + 1) * 8 + drop[2]
        hits[wid] = (rect, drag, controls)
        if active:
            fields[slot.FOCUSED_PANE] = i + 1 if controls else 16 + i + 1
        start = slot.PANE_RECTS + 4 * i
        fields[start:start + 4] = rect
        y = (i * strip + h / 2 - (h - strip) // 2) / scale
        room = min((title - 4) / scale, (drag[2] - drag[0]) / scale - 6)
        ink.save()
        ink.rectangle(0, i * strip, title, strip)
        ink.clip()
        _mark(pt, 9, y, mark, pal.text, side=16)
        transition = title
        if room > 32:
            n = _faded(pt, 32, y, name, 13, pal.text, room - 32)
            if room > n + 54:
                transition = round((36 + n) * scale)
                _faded(pt, 39 + n, y, path, 13, pal.muted, room - 39 - n)
        ink.restore()
        fields[slot.PATH_STARTS + i] = transition

    cr = cairo.Context(side)

    def pixel(index):
        row, x = divmod(index - 4, width - 4)
        cr.rectangle(4 + x, row, 1, 1)
        cr.fill()

    def field(i, v):
        cr.set_source_rgb(*(atlas._SRGB[((v >> shift) & 15) * 17] / 255 for shift in (8, 4, 0)))
        pixel(4 + i)

    for i, v in enumerate(fields):
        field(i, v)
    active, inactive = pane_lines(bg, pal.fg, accent, opacity)
    for i, color in ((slot.ACTIVE_LINE, active), (slot.INACTIVE_LINE, inactive),
                     (slot.TITLE_INK, pal.text), (slot.MUTED_INK, pal.muted)):
        cr.set_source_rgba(*rgb(color))
        pixel(4 + i)
    field(slot.CONTROL_MASK, enabled)
    field(slot.BUTTON_SPAN, span)
    field(slot.DROP_TARGET, preview)
    atlas.store_masks(side, packing, titles, buttons)
    lost = atlas.store_rows(side, viewport, [p[1] for p in panes], h)
    if lost and "slow" not in _held:
        # Right pixels, but every pane is tried for each of them: 18 ms a frame instead of 5 on a laptop (`kirx doctor` shows it).
        import kittymux_diag
        import kittymux_layout
        _held["slow"] = True
        kittymux_diag.log_failure(kittymux_layout.state_dir(), "cards", f"{lost} of {height} rows of a {viewport} px window with "
                                  f"{len(panes)} panes have no quick lookup, so the graphics chip works harder there")
    if items:
        side = pills.paint(side, viewport, scale, items, pal, resources, pill_hits if pill_hits is not None else [], opacity)
        width = viewport
    side.flush()
    buf = ct.create_string_buffer(min(32_000_000, 4 * width * height + height + 4096))
    src = ct.c_ubyte.from_buffer(side.get_data())
    size = encoder()(ct.byref(src), width, height, buf, len(buf))
    if not size:
        raise ValueError("cards PNG rejected")
    return buf[:size]
