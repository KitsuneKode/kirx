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
        if tm.active_window.user_vars.get(floats.MIN_VAR):
            # The scanner dirties the hidden manager on a verdict change.
            # Only its home has visible pixels to update.
            home = floats._home_tab(boss, tm.active_window)
            if home:
                home.mark_tab_bar_dirty()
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


def close(original):
    def ask(boss, tab):
        hidden = [w for w in floats.hidden_panes(boss) if floats._home_tab(boss, w) is tab]
        if not hidden:
            return original(boss, tab)

        def answer(ok, *_):
            if ok and boss.tab_for_id(tab.id) is tab:
                original(boss, tab)

        manager = tab.tab_manager_ref()
        if manager and manager.active_tab is not tab:
            manager.set_active_tab(tab)
        boss.confirm("Close tab and show its minimised panes as floats?", answer, window=tab.active_window,
                     title="Close tab?", confirm_on_accept=False)
    return ask


def removed(original):
    def remove(tm, tab):
        from kitty.fast_data_types import get_boss, toggle_os_window_visibility
        boss = get_boss()
        hidden = [w for w in floats.hidden_panes(boss) if floats._home_tab(boss, w) is tab]
        original(tm, tab)
        # Also handles a last shell exiting on its own. A hidden window must
        # never outlive its only way back into the UI.
        if not boss.shutting_down:
            for w in hidden:
                boss.os_window_map[w.os_window_id]._kirx_parked_for = None
                w.set_user_var(floats.MIN_VAR, None)
                toggle_os_window_visibility(w.os_window_id, True)
    return remove


def install():
    from kitty.boss import Boss
    from kitty.tabs import TabManager
    from kittymux_barsize import _hook
    _hook(TabManager, "mark_tab_bar_dirty", dirty)
    _hook(TabManager, "remove", removed)
    _hook(Boss, "close_tab_no_confirm", close)


def visible_focus(original):
    """Kitty 0.51.1 marks even WINDOW_HIDDEN as focused at creation.
    Focusing the already-focused native window generates no FocusIn event.
    Resolve only our own parking windows to their still-live source. Never
    redirect an explicitly addressed operation or another visible window.
    """
    from kitty.fast_data_types import get_boss

    def focused():
        osw = original()
        managers = get_boss().os_window_map
        parent = getattr(managers.get(osw), "_kirx_parked_for", None)
        return parent if parent in managers else osw
    return focused


def park(tm, parent):
    # These modules import the two native getters by value. The boss
    # dispatches keys, tabs publishes ls, and window matches focus selectors.
    from kitty import boss, tabs, window
    from kittymux_barsize import _hook
    for module in (boss, tabs, window):
        for getter in ("current_focused_os_window_id", "last_focused_os_window_id"):
            _hook(module, getter, visible_focus)
    tm._kirx_parked_for = parent
