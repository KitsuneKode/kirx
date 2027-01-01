"""Optional left-sidebar header atlas. No kitty or graphics imports on the off path."""

from __future__ import annotations

import ctypes as ct
from functools import lru_cache
from math import ceil
import os
import sys
from pathlib import Path

import kittymux_atlas as atlas

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "native/cards-encode/target/release/libcards_encode.so"
PIPE = str(ROOT / "assets/shaders/kittymux-pxbar-cards.pipeline")
ACTIONS = ("right", "down", "float", "zoom", "close")


def card(rect, bounds, scale):
    return tuple(
        v + (1 if i < 2 else -1) * round((8 if v == edge else 4) * scale)
        for i, (v, edge) in enumerate(zip(rect, bounds))
    )


def targets(rect, scale, active, name_width):
    l, t, r, _ = rect
    bottom = t + round(36 * scale)
    buttons = ()
    if active and r - l >= (180 + name_width) * scale:
        buttons = tuple(
            (
                name,
                (
                    r - round((138 - 26 * i) * scale),
                    t + round(7 * scale),
                    r - round((116 - 26 * i) * scale),
                    t + round(29 * scale),
                ),
            )
            for i, name in enumerate(ACTIONS)
        )
    return (l, t, buttons[0][1][0] if buttons else r, bottom), buttons


@lru_cache(maxsize=1)
def encoder():
    fn = ct.CDLL(str(LIB)).encode
    fn.argtypes = [ct.c_void_p, ct.c_size_t, ct.c_size_t, ct.c_void_p, ct.c_size_t]
    fn.restype = ct.c_size_t
    return fn


def available():
    if sys.byteorder != "little" or not LIB.is_file() or not os.path.isfile(PIPE):
        return False
    try:
        encoder()
        return True
    except (OSError, AttributeError):
        return False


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


def reshape(g, bounds, scale, pad, cell):
    outer = outer_box(g)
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
    if w is None or tab.active_window is not w:
        return
    if action in ("right", "down"):
        where = "vsplit" if action == "right" else "hsplit"
        boss.combine(f"launch --location={where} --cwd=current", window_for_dispatch=w)
    elif action == "zoom":
        from kittymux_zoom import maximized_axes, zoom_actions

        layout = tab.current_layout
        state = {"layout_state": layout.layout_state(), "groups": tab.list_groups()}
        axes = None
        if layout.name == "splits":
            path = layout.pairs_root.find_window_in_tree(tab.windows.active_group.id)
            axes = {"horizontal" if p.horizontal else "vertical" for p, _ in path or () if not p.is_redundant}
        for _, name, axis in zoom_actions(layout.name, maximized_axes(state, w.id), axes):
            tab.layout_action(name, (axis,))
    elif action in ("float", "close"):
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
        if button != GLFW_MOUSE_BUTTON_LEFT:
            return original(tm, wid, x, y, button, mods, action)

        events = tm.recent_title_bar_mouse_events
        cards = px._S.windows.get(tm.os_window_id, {}).get("cards", {})
        target = hit(cards[wid], x, y) if wid in cards else None
        if action == GLFW_PRESS:
            tm._kirx_press = None
            if target in ACTIONS:
                events.clear()
                tm._kirx_press = wid, target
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
                if tab and tab is tm.active_tab and dragged == wid and press == (wid, target):
                    activate(tab, get_boss().window_id_map.get(wid), target)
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
    from kitty.tabs import Tab, TabManager
    from kitty.window import Window
    from kitty.window_title_bar import WindowTitleBarScreen
    from kitty.fast_data_types import set_window_title_bar_render_data
    from kitty.window_list import WindowGroup
    from kitty.shaders.slang import load_shader_programs
    from kittymux_barsize import _hook

    def geometry(original):
        def apply(group, g):
            header = None
            if group.windows:
                w = group.windows[0]
                tab = w.tabref()
                setup = getattr(tab, "_kirx_cards", None)
                if setup:
                    bounds, scale, cell = setup
                    pad = tuple(w.effective_padding(side) for side in ("left", "top", "right", "bottom"))
                    new = reshape(g, bounds, scale, pad, cell)
                    if new:
                        g = new
                        rect = card(outer_box(g), bounds, scale)
                        header = targets(rect, scale, False, 0)[0]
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
                    set_window_title_bar_render_data(win.os_window_id, win.tab_id, win.id, win._kirx_title.screen, *header)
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
        setup = bounds, scale, (cw, ch)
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
        tm._kirx_rejected = None
        panes = []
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
        return (
            scale,
            packing.start,
            disambiguate(panes),
            int(get_options().background),
            get_options().background_opacity,
            packing.tile, packing,
        )
    finally:
        tm._kirx_busy = False


def glyphs(cr, scale, y, color):
    from kittymux_paint import rrect, rgb

    cr.save()
    cr.translate(0, y)
    cr.scale(scale, scale)
    cr.set_line_width(1.2)
    cr.set_source_rgba(*rgb(color))
    for i in range(5):
        cr.save()
        cr.translate(13 + i * 26, 18)
        if i < 2:
            rrect(cr, -6, -5, 12, 10, 2)
            cr.move_to(*((0, -5) if i == 0 else (-6, 0)))
            cr.line_to(*((0, 5) if i == 0 else (6, 0)))
        elif i == 2:
            cr.move_to(-3, 3)
            cr.line_to(-6, 3)
            cr.line_to(-6, -5)
            cr.line_to(3, -5)
            cr.line_to(3, -2)
            rrect(cr, -3, -2, 9, 8, 1)
        elif i == 3:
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


def encode(side, scene, pal, resources, height, bar_scale, hits):
    from kittymux_paint import Painter, cairo, rgb
    from kittymux_theme import atlas_shades, pane_lines
    from kittymux_barpx import STACK_MAX, _faded, _mark, _scale_run, marker, row_fill, scale_marker

    scale, start, panes, bg, opacity, tile_height = scene[:6]
    width, h = side.get_width(), round(36 * scale)
    packing = scene[6] if len(scene) > 6 else atlas.Atlas(start, height, tile_height, 1, h)
    segments, strip = packing.segments, packing.strip
    wrapped = strip != h
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    cr = cairo.Context(surface)
    cr.set_source_surface(side, 0, 0)
    cr.paint()
    cr.set_source_rgba(*rgb(bg))
    cr.rectangle(0, start, width, packing.end - start)
    cr.fill()
    title_width = width * segments
    if wrapped:
        buttons_wide = ceil(atlas.BUTTONS * h / 36 / width)
        scratch = cairo.ImageSurface(cairo.FORMAT_ARGB32, width * max(segments, buttons_wide), h)
        ink = cairo.Context(scratch)
    else:
        ink = cr
    pt = Painter(ink, scale, pal, resources)
    # The shader reads these opaque fields from the rendered sidebar.
    # Keep field order in sync with kittymux-cards.slang.
    fields = [2871, len(panes), start, h, width, 0, round(opacity * 4095), tile_height]
    levels = [0] + [1.055 * (n / 15) ** (1 / 2.4) - 0.055 for n in range(1, 16)]

    def tile(x, y, right, bottom, index):
        if right <= x or bottom <= y:
            return
        cr.set_source_rgb(*tags.get(index, (levels[index],) * 3))
        cr.rectangle(x, height - 16 - tile_height + y, right - x, bottom - y)
        cr.fill()

    # Address tiles from the lower left so the shader can fetch one before
    # looking up the header dimensions. Align partial tiles to the top edge.
    tags = {9: (levels[9], 1, 0), 10: (levels[10], 1, 0)}
    offset = (-height) % 8
    if tile_height:
        tile(0, 0, width, tile_height, 0)
    for i, (wid, rect, active, name, path, mark) in enumerate(panes):
        if tile_height:
            l, t, r, b = rect
            t += offset
            b += offset
            tile(l // 8, t // 8, (r + 7) // 8, (b + 7) // 8, i + 1)
            inset = round(scale * 11)
            tile((l + inset + 7) // 8, (t + h + 7) // 8, (r - inset) // 8, (b - inset) // 8, 9 if active else 10)
        drag, buttons = targets(rect, scale, active, pt.text_w(name, 13))
        hits[wid] = (rect, drag, buttons)
        if active:
            # Keep the pane index even if this header is too narrow for
            # buttons. The shader uses it while a reader owns keyboard focus.
            fields[5] = i + 1 if buttons else 16 + i + 1
        fields.extend(rect)
        if wrapped:
            ink.set_source_rgba(*rgb(bg))
            ink.paint()
        y = (h / 2 if wrapped else start + (i + 0.5) * h) / scale
        room = min((title_width - 4) / scale, (drag[2] - drag[0]) / scale - 6)
        _mark(pt, 9, y, mark, pal.text, side=16)
        if room > 32:
            n = _faded(pt, 32, y, name, 13, pal.text, room - 32)
            if room > n + 54:
                _faded(pt, 39 + n, y, path, 13, pal.muted, room - 39 - n)
        if wrapped:
            atlas.wrap(cr, scratch, start + i * segments * strip, width, segments, strip, h)
    button_y = start + len(panes) * segments * strip
    if wrapped:
        ink.set_source_rgba(*rgb(bg))
        ink.paint()
        glyphs(ink, scale, 0, pal.muted)
        atlas.wrap(cr, scratch, button_y, width, buttons_wide, strip, h)
    else:
        glyphs(cr, scale, button_y, pal.muted)
    _scale_run(cr, pal.bar, height, bar_scale)
    # Columns 0..3 remain plain for scale and glass sampling. The first
    # eight fields always fit, including the width needed to find the rest.
    def pixel(index):
        row, x = divmod(index - 4, width - 4)
        cr.rectangle(4 + x, row, 1, 1)
        cr.fill()

    if wrapped:
        fields += [0] * (40 - len(fields)) + [segments, strip, packing.end]
        for index, color in enumerate((pal.accent, pal.success, pal.alert, pal.muted), 82):
            cr.set_source_rgb(*rgb(color)[:3])
            pixel(index)
    else:
        # Zero segments selects the original, unwrapped layout. Do not
        # introduce extra colours ahead of the sidebar in the indexed PNG.
        cr.set_source_rgb(0, 0, 0)
        pixel(44)
    for i, v in enumerate(fields):
        cr.set_source_rgb(*(levels[(v >> shift) & 15] for shift in (8, 4, 0)))
        pixel(4 + i)
    # Reserve the precise header background and tile levels before Pango's
    # antialiasing shades fill the indexed PNG palette. The shader masks row 0.
    cr.set_source_rgba(*rgb(bg))
    pixel(48)
    for i, level in enumerate(levels):
        cr.set_source_rgb(level, level, level)
        pixel(49 + i)
    lines = pane_lines(bg, pal.fg, pal.accent, opacity)
    if not wrapped:
        # Reuse the reserved grays for each nibble of the new outlines.
        # Keep the old palette exactly, including its first-match order.
        for i, line in enumerate(lines):
            for j in range(6):
                v = levels[(line >> (20 - 4 * j)) & 15]
                cr.set_source_rgb(v, v, v)
                pixel(82 + i * 6 + j)
        lines = atlas_shades(bg, pal.fg, pal.accent)
    for i, line in enumerate(lines):
        cr.set_source_rgba(*rgb(line))
        pixel(66 + i)
    for i, tag in enumerate(tags.values()):
        cr.set_source_rgb(*tag)
        pixel(68 + i)
    # Column 0's marks too. On glass the text's edges alone can take all 256 colours before the encoder reaches the scale run
    # in the last lines, and a run in the background's colour makes the shader draw the hover at the wrong size.
    marks = [scale_marker(pal.bar)] + [marker(pal.bar, i, n) for i in (0, 1) for n in range(1, STACK_MAX + 1)]
    for i, c in enumerate(marks):
        cr.set_source_rgb(*rgb(c)[:3])
        pixel(71 + i)
    cr.set_operator(cairo.OPERATOR_SOURCE)
    cr.set_source_rgba(*rgb(*row_fill(pal.bar, pt.dark, opacity)))      # the largest fill: exact, whatever text sits on it
    pixel(70)
    surface.flush()
    buf = ct.create_string_buffer(2 * width * height + 4096)
    src = ct.c_ubyte.from_buffer(surface.get_data())
    size = encoder()(ct.byref(src), width, height, buf, len(buf))
    if not size:
        raise ValueError("cards PNG rejected")
    return buf[:size]
