"""Optional left-sidebar header atlas. No kitty or graphics imports on the off path."""

from __future__ import annotations

import ctypes as ct
from functools import lru_cache
import os
import sys
from pathlib import Path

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


def reshape(g, bounds, scale, pad, cell):
    s = g.spaces
    outer = (g.left - s.left, g.top - s.top, g.right + s.right, g.bottom + s.bottom)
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
        spaces=type(s)(x - outer[0], y - outer[1], outer[2] - right, outer[3] - bottom),
        compensatory=type(s)(),
    )


def install():
    from kitty.tabs import Tab
    from kitty.window_list import WindowGroup
    from kitty.shaders.slang import load_shader_programs
    from kittymux_barsize import _hook

    def geometry(original):
        def apply(group, g):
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
                        for win in group.windows:
                            win.show_title_bar = False
                    else:
                        tab._kirx_small = True
            return original(group, g)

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
        _hook(WindowGroup, "set_content_geometry", geometry)
        and _hook(Tab, "relayout", layout)
        and _hook(type(load_shader_programs), "compile_custom_shaders", compile_shader)
    )


def reset(tm):
    owner = getattr(tm, "_kirx_owner", None)
    if owner is not None:
        tm._kirx_owner = None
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
    return tab.id, setup, tuple(
        (g.id, g.windows[0].geometry, tuple(g.windows[0].effective_padding(side) for side in sides))
        for g in tab.windows.iter_visible_groups()
    )


def scene(tm, width, height, drawn):
    """`drawn`: device px per logical px of the sidebar. It includes the font's size, so it decides whether the bar is the rail."""
    from kitty.fast_data_types import get_options, pt_to_px, viewport_for_window
    from kittymux_pxbar import RAIL_MAX
    import kittymux_agents as agents
    from kittymux_place import clean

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
            or width < 152 * scale
            or width < RAIL_MAX * drawn
            or vh != height
            or max(vw, vh) > 4095
            or width * height > 8_000_000
        ):
            reset(tm)
            return None
        groups = list(tab.windows.iter_visible_groups())
        h = round(36 * scale)
        tile_height = (height + 7) // 8 if width >= (vw + 7) // 8 else 0
        start = height - (len(groups) + 1) * h - 16
        if start - tile_height < 200 * scale:
            tile_height = 0
        start -= tile_height
        if not 1 <= len(groups) <= 8 or start < 175 * scale:
            reset(tm)
            return None
        setup = bounds, scale, (cw, ch)
        if getattr(tm, "_kirx_owner", None) is None and getattr(tm, "_kirx_rejected", None) == shape(tab, setup):
            return None                     # it did not fit and nothing changed: do not resize the panes to find out again
        if getattr(tm, "_kirx_owner", None) is not tab or getattr(tab, "_kirx_cards", None) != setup:
            reset(tm)
            tm._kirx_owner = tab
            tab._kirx_cards = setup
            tab.relayout()
        if tab._kirx_small:
            reset(tm)
            tm._kirx_rejected = shape(tab, setup)
            return None
        tm._kirx_rejected = None
        panes = []
        for group in groups:
            w = group.windows[0]
            g = w.geometry
            s = g.spaces
            rect = card((g.left - s.left, g.top - s.top, g.right + s.right, g.bottom + s.bottom), bounds, scale)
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
                    clean(cwd)[:240],
                    agents.brand_of(agent) if agent else "",
                )
            )
        return (
            scale,
            start,
            disambiguate(panes),
            int(get_options().background),
            get_options().background_opacity,
            tile_height,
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
    from kittymux_theme import pane_lines
    from kittymux_barpx import _faded, _mark, _scale_run

    scale, start, panes, bg, opacity, tile_height = scene
    width, h = side.get_width(), round(36 * scale)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    cr = cairo.Context(surface)
    cr.set_source_surface(side, 0, 0)
    cr.paint()
    cr.set_source_rgba(*rgb(bg))
    cr.rectangle(0, start, width, height - start)
    cr.fill()
    pt = Painter(cr, scale, pal, resources)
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
        if buttons:
            fields[5] = i + 1
        fields.extend(rect)
        y = (start + (i + 0.5) * h) / scale
        room = min((width - 4) / scale, (drag[2] - drag[0]) / scale - 6)
        _mark(pt, 9, y, mark, pal.text, side=16)
        if room > 32:
            n = _faded(pt, 32, y, name, 13, pal.text, room - 32)
            if room > n + 54:
                _faded(pt, 39 + n, y, path, 13, pal.muted, room - 39 - n)
    glyphs(cr, scale, start + len(panes) * h, pal.muted)
    _scale_run(cr, pal.bar, height, bar_scale)
    for i, v in enumerate(fields):
        cr.set_source_rgb(*(levels[(v >> shift) & 15] for shift in (8, 4, 0)))
        cr.rectangle(4 + i, 0, 1, 1)
        cr.fill()
    # Reserve the precise header background and tile levels before Pango's
    # antialiasing shades fill the indexed PNG palette. The shader masks row 0.
    cr.set_source_rgba(*rgb(bg))
    cr.rectangle(48, 0, 1, 1)
    cr.fill()
    for i, level in enumerate(levels):
        cr.set_source_rgb(level, level, level)
        cr.rectangle(49 + i, 0, 1, 1)
        cr.fill()
    for i, line in enumerate(pane_lines(bg, pal.fg, pal.accent)):
        cr.set_source_rgba(*rgb(line))
        cr.rectangle(66 + i, 0, 1, 1)
        cr.fill()
    for i, tag in enumerate(tags.values()):
        cr.set_source_rgb(*tag)
        cr.rectangle(68 + i, 0, 1, 1)
        cr.fill()
    surface.flush()
    buf = ct.create_string_buffer(2 * width * height + 4096)
    src = ct.c_ubyte.from_buffer(surface.get_data())
    size = encoder()(ct.byref(src), width, height, buf, len(buf))
    if not size:
        raise ValueError("cards PNG rejected")
    return buf[:size]
