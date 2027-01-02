"""Change just the vertical bar width, without reloading kitty's config or plugins."""
import copy
import math
import os
import sys

import kittymux_layout as L


RAIL_WIDTH = 48
RAIL_LIMIT = 56


def rail_cells(cell, scale, margin=0):
    """Round up unless that would exceed the cap. Kitty needs two cells."""
    wanted = math.ceil((RAIL_WIDTH * scale - margin) / cell)
    limit = math.floor((RAIL_LIMIT * scale - margin) / cell)
    return max(2, min(wanted, limit))


def _rail_cells_for(tm, opts):
    """Exact cell count for the 48 px rail on kitty 0.51.1, else None."""
    from kitty.constants import version
    from kitty.fast_data_types import LEFT_EDGE, pt_to_px, viewport_for_window
    if (tuple(version)[:3] != (0, 51, 1) or opts.tab_title_max_length != L.COMPACT_WIDTH
            or opts.tab_bar_edge != LEFT_EDGE or opts.tab_bar_style != "custom"):
        return None
    osw = tm.os_window_id
    central, bar, _, _, cell, _ = viewport_for_window(osw)
    if not cell or not central.left:
        return None
    import kittymux_switches
    if not kittymux_switches.enabled("pxbar"):
        return None
    return rail_cells(cell, pt_to_px(72, osw) / 96, central.left - bar.width), bar.width, cell


def _set_options(opts, boss, cells=None):
    from kitty.constants import is_wayland
    from kitty.fast_data_types import set_options
    if cells is None:
        set_options(opts, is_wayland(), boss.args.debug_rendering, boss.args.debug_font_fallback)
        return
    saved = opts.tab_bar_style, opts.tab_separator
    opts.tab_bar_style, opts.tab_separator = "separator", " " * (cells - 2)
    try:
        set_options(opts, is_wayland(), boss.args.debug_rendering, boss.args.debug_font_fallback)
    finally:
        opts.tab_bar_style, opts.tab_separator = saved


def fit_rail(tm):
    """Before TabBar.layout, including a font change and a fresh config.

    In 0.51.1 state.c caches decoration padding at set_options. 'custom'
    always adds eight cells. Request the separator style's exact padding
    for that conversion only, keeping kitty's Python renderer and the
    saved title limit intact. Never reload options from inside layout.
    """
    from kitty.fast_data_types import get_boss, get_options

    peek = sys.modules.get("kittymux_peek")
    if peek:
        peek.cancel()
    opts = get_options()
    spec = _rail_cells_for(tm, opts)
    if not spec or spec[1] == spec[0] * spec[2]:
        return
    _set_options(copy.copy(opts), get_boss(), spec[0])


def apply_width(boss, n: int, final: bool = True, minimum=None) -> None:
    from kitty.fast_data_types import get_options, mark_os_window_dirty, wakeup_main_loop

    opts = copy.copy(get_options())
    opts.tab_title_max_length = n
    if minimum is not None:
        opts.tab_bar_min_tabs = minimum
    tms = list(boss.all_tab_managers)
    spec = _rail_cells_for(tms[0], opts) if n == L.COMPACT_WIDTH and tms else None
    _set_options(opts, boss, spec[0] if spec else None)
    for tm in tms:
        # Native viewport geometry reads the process option. Only the title
        # formatter reads draw_data. apply_options would reload tab_bar.py
        # and publish once with the OLD bar geometry.
        bar = tm.tab_bar
        if hasattr(bar.draw_data, "max_tab_title_length"):
            bar.draw_data = bar.draw_data._replace(max_tab_title_length=n)
        else:
            bar.apply_options()  # older bar without the named width field
        owner_before = getattr(tm, "_kirx_owner", None)
        tm.layout_tab_bar()
        tm.update_tab_bar_data()
        # Publishing a card scene (or resetting it) already fitted that tab.
        fitted = {id(t) for t in (owner_before, getattr(tm, "_kirx_owner", None)) if t is not None}
        for tab in tm:
            if id(tab) in fitted:
                continue
            if final or tab is tm.active_tab:
                tab.relayout()
        mark_os_window_dirty(tm.os_window_id)
    wakeup_main_loop()


def _live_layout(tm) -> "L.Layout":
    """The layout the bar has RIGHT NOW (edge from kitty's options, mode from its width) — the truth
    when nothing was saved for this kitty, e.g. a bar placed by a plain `tab_bar_edge left` line."""
    from kitty.fast_data_types import LEFT_EDGE, RIGHT_EDGE, TOP_EDGE, get_options
    opts = get_options()
    edge = {LEFT_EDGE: "left", RIGHT_EDGE: "right", TOP_EDGE: "top"}.get(opts.tab_bar_edge, "bottom")
    bar = tm.tab_bar
    compact = (bar.window_geometry.right - bar.window_geometry.left) / bar.cell_width <= L.COMPACT_MAX_COLS
    return L.Layout(edge, "compact" if compact else "full", int(opts.tab_title_max_length or L.DEFAULT_WIDTH)).normalized()


def change(tm, action):
    """Save before drawing. Return False when kitty must re-read the config."""
    from kitty.fast_data_types import get_boss, get_options

    sdir, pid = L.state_dir(), os.getpid()
    base = L.load(sdir, pid) or _live_layout(tm)
    new = L.next_mode(base) if action == "cycle" else L.toggle_collapsed(base, action)
    L.save(sdir, pid, new)
    if "hidden" in (base.mode, new.mode) or not L.is_vertical(new) or new.edge != _live_layout(tm).edge:
        return False
    cards = new.edge == "left" and "kittymux-pxbar-cards.pipeline" in str(getattr(get_options(), "custom_shaders", ()))
    apply_width(get_boss(), L.COMPACT_WIDTH if new.mode == "compact" else new.width, minimum=1 if cards else 2)
    return True
