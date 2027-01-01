"""Native divider placement and live theme for the bar edge."""
import os

import kittymux_layout as L


def theme(runtime):
    """The theme palette (cached per colour set) for the native divider. Never raises."""
    try:
        from kitty.fast_data_types import get_options
        from kitty.rgb import color_as_int
        import kittymux_theme as T
        o = get_options()
        bg = color_as_int(o.tab_bar_background or o.background)
        colors = T.colors_from_options(o, bg, color_as_int)
        key = (tuple(sorted(colors.items())), os.environ.get("KITTYMUX_ACCENT", ""))
        if runtime.pal_key != key:
            runtime.pal_key, runtime.pal = key, T.from_colors(colors)
        return runtime.pal
    except Exception:
        return None


def plan(os_window_id: int, runtime):
    """(side, geometry, central_rect) for this OS window's vertical bar, or None when the native divider does not apply (horizontal bar,
    too little padding, hooks missing, a kitty without the pieces)."""
    if not runtime.edge_installed:
        return None
    try:
        from kitty.constants import version
        if tuple(version) < L.NATIVE_EDGE_MIN:                  # a kitty we have not verified the border internals on: keep the cell divider
            return None
        from kitty.fast_data_types import LEFT_EDGE, RIGHT_EDGE, get_options, pt_to_px, viewport_for_window
        opts = get_options()
        if opts.tab_bar_edge not in (LEFT_EDGE, RIGHT_EDGE):
            return None
        side = "left" if opts.tab_bar_edge == LEFT_EDGE else "right"
        central, bar, _vw, _vh, cell_w, _cell_h = viewport_for_window(os_window_id)
        if bar.width <= 0:
            return None
        pad = pt_to_px(getattr(opts.window_padding_width, side), os_window_id)
        geo = L.edge_geometry(side, central.left, central.right, cell_w, pad)
        return (side, geo, central) if geo else None
    except Exception:
        return None
