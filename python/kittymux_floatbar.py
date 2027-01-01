"""A standalone card. Kitty's column width is global but visibility is per OS
window. Hide only this window's bar and store its atlas in the outside inset."""
from __future__ import annotations

import kittymux_float as floats


def dirty(original):
    def mark(tm):
        if tm.wm_class != floats.FLOAT_CLASS:
            return original(tm)
        from kitty.fast_data_types import get_options
        from kittymux_cards import PIPE
        if PIPE not in get_options().custom_shaders:
            return original(tm)
        tm.tab_bar_hidden = True
        original(tm)
        if not getattr(tm, "_kirx_busy", False) and not getattr(tm, "_kirx_frame", None):
            import kittymux_timers
            tm._kirx_frame = kittymux_timers.add(__name__, "frame", .001, False)
    return mark


def frame(timer):
    from kitty.fast_data_types import get_boss, mark_os_window_dirty, viewport_for_window
    import kittymux_barsize
    import kittymux_cards as cards
    import kittymux_divider
    import kittymux_pxbar as px
    from kittymux_paint import cairo

    boss = get_boss()
    for osw, tm in boss.os_window_map.items():
        if getattr(tm, "_kirx_frame", None) != timer:
            continue
        tm._kirx_frame = None
        if not tm.active_tab or not tm.active_window:
            return
        width, height = viewport_for_window(osw)[2:4]
        scene = cards.scene(tm, width, height, 1)
        pal = kittymux_divider.theme(kittymux_barsize._S)
        if not scene or not pal:
            px.clear(osw)
            return
        sig = ((), pal, width, height, 1, scene)
        if px._S.windows.get(osw, {}).get("sig") == sig:
            return
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
        hits = {}
        png = cards.encode(surface, scene, pal, px._resources(), height, 1, hits)
        boss.set_background_image(px.PLACEHOLDER, (osw,), False, "clamped", png_data=png)
        # The menu still needs to protect the atlas and tag its overlay.
        margin = scene[1].margin
        px._S.windows[osw] = dict(sig=sig, hits=(), right=margin, atlas_inset=margin, cards=hits, shown=0, total=0)
        mark_os_window_dirty(osw)
        return


def install():
    from kitty.tabs import TabManager
    from kittymux_barsize import _hook
    _hook(TabManager, "mark_tab_bar_dirty", dirty)
