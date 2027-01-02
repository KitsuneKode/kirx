"""Change just the vertical bar width, without reloading kitty's config or plugins."""
import copy
import math
import os
import sys
import types

import kittymux_layout as L

_RT = sys.modules.setdefault("_kittymux_barwidth_rt", types.SimpleNamespace(timer=None, levelling=False))

RAIL_WIDTH = 48
RAIL_LIMIT = 56
RAIL_LEAST = RAIL_LIMIT * 2 / 3         # two cells never come out narrower than this, and the marks fit in it


def rail_cells(cell, scale, margin=0):
    """Round up unless that would exceed the cap. Kitty needs two cells."""
    wanted = math.ceil((RAIL_WIDTH * scale - margin) / cell)
    limit = math.floor((RAIL_LIMIT * scale - margin) / cell)
    return max(2, min(wanted, limit))


def shared_cells(windows):
    """kitty keeps one rail width, in cells, for all its OS windows, and their cells can differ (a font size, another screen). The narrowest
    count any of `windows` [(cell, scale, margin)] wants; if that leaves another too narrow for its marks, as many as that one needs."""
    return max(min(rail_cells(*w) for w in windows), *(math.ceil((RAIL_LEAST * scale - margin) / cell) for cell, scale, margin in windows))


def _rail(tm, opts):
    """(its bar's width, (cell, scale, margin)) where the 48 px rail is drawn, else None."""
    import kittymux_kitty
    if not kittymux_kitty.supported():
        return None
    from kittymux_atlas import pixel_scale
    from kitty.fast_data_types import LEFT_EDGE, pt_to_px, viewport_for_window
    if (opts.tab_title_max_length != L.COMPACT_WIDTH
            or opts.tab_bar_edge != LEFT_EDGE or opts.tab_bar_style != "custom"):
        return None
    osw = tm.os_window_id
    central, bar, _, _, cell, _ = viewport_for_window(osw)
    if not cell or not central.left:
        return None
    import kittymux_switches
    if not kittymux_switches.enabled("pxbar"):
        return None
    return bar.width, (cell, pixel_scale(pt_to_px(72, osw) / 96), central.left - bar.width)


def _set_rail(tms, opts, boss, always=False):
    """Give kitty the rail width, in cells, that fits all of `tms`, when it has another (`always`: with the other options too)."""
    rails = [r for r in (_rail(tm, opts) for tm in tms) if r]
    cells = shared_cells([cell for _, cell in rails]) if rails else None
    if always or any(width != cells * cell for width, (cell, *_) in rails):
        _set_options(copy.copy(opts), boss, cells)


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
    boss = get_boss()
    others = [t for t in boss.all_tab_managers if t is not tm]
    if not _rail(tm, get_options()):
        return
    _set_rail([tm, *others], get_options(), boss)
    if any(_behind(t, get_options()) for t in others):
        level_soon()


def _behind(tm, opts):
    """Is this a rail that was laid out for another width than kitty has for it now?"""
    rail, geometry = _rail(tm, opts), tm.tab_bar.window_geometry
    return bool(rail) and rail[0] != geometry.right - geometry.left


def level_soon():
    """After whatever is being laid out now: a window is laid out once, for the width it keeps."""
    import kittymux_timers
    if _RT.timer is None and not _RT.levelling:
        _RT.timer = kittymux_timers.add(__name__, "level", 0, False)


def level(timer):
    """Another OS window changed the rail's width in cells, or is gone: lay out the windows for which it is another width now."""
    if timer != _RT.timer:
        return
    from kitty.fast_data_types import get_boss, get_options
    _RT.timer, _RT.levelling = None, True
    try:
        boss = get_boss()
        tms = list(boss.all_tab_managers)
        _set_rail(tms, get_options(), boss)
        for tm in tms:
            if _behind(tm, get_options()):
                _relayout(tm)
    finally:
        _RT.levelling = False


def install(hook):
    import kittymux_kitty
    if not kittymux_kitty.supported():
        return
    from kitty.boss import Boss
    from kitty.tabs import TabManager

    def sizes(original):
        def wrapped(boss, sz_map):
            # kitty changes a window's font and lays it out, then goes to the next: the first would be fitted to the others' old cells.
            if len(sz_map) > 1:
                from kitty.fast_data_types import os_window_font_size
                for osw, size in sz_map.items():
                    if osw in boss.os_window_map:
                        os_window_font_size(osw, size)
            return original(boss, sz_map)
        return wrapped

    def gone(original):
        def wrapped(*args, **kwargs):
            try:
                return original(*args, **kwargs)
            finally:
                level_soon()
        return wrapped

    hook(Boss, "_change_font_size", sizes)
    hook(TabManager, "destroy", gone)


def _relayout(tm, final=True):
    from kitty.fast_data_types import mark_os_window_dirty
    owner_before = getattr(tm, "_kirx_owner", None)
    tm.layout_tab_bar()
    tm.update_tab_bar_data()
    # Publishing a card scene (or resetting it) already fitted that tab.
    fitted = {id(t) for t in (owner_before, getattr(tm, "_kirx_owner", None)) if t is not None}
    for tab in tm:
        if id(tab) not in fitted and (final or tab is tm.active_tab):
            tab.relayout()
    mark_os_window_dirty(tm.os_window_id)


def apply_width(boss, n: int, final: bool = True, minimum=None) -> None:
    from kitty.fast_data_types import get_options, wakeup_main_loop

    opts = copy.copy(get_options())
    opts.tab_title_max_length = n
    if minimum is not None:
        opts.tab_bar_min_tabs = minimum
    tms = list(boss.all_tab_managers)
    _set_rail(tms, opts, boss, always=True)
    for tm in tms:
        # Native viewport geometry reads the process option. Only the title
        # formatter reads draw_data. apply_options would reload tab_bar.py
        # and publish once with the OLD bar geometry.
        bar = tm.tab_bar
        if hasattr(bar.draw_data, "max_tab_title_length"):
            bar.draw_data = bar.draw_data._replace(max_tab_title_length=n)
        else:
            bar.apply_options()  # older bar without the named width field
        _relayout(tm, final)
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
