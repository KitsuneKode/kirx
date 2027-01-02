"""The pixel tab bar inside kitty (plan 015; the `pxbar` switch). tab_bar.py draws blank cells in the default background
and hands this module the rows; it renders them (kittymux_barpx) and sets the picture as the OS window's background
image, which kitty shows through those cells. It keeps the picture's hit bands so a click lands on the tab drawn there.

Verified in kitty 0.50 (docs/agents/conventions.md): graphics sent into the tab bar's Screen draw as black boxes, but the
OS window's background image shows through cells drawn with bg 0. `Boss.set_background_image` takes PNG bytes with any
non-empty path (None clears it) and needs `mark_os_window_dirty` + `wakeup_main_loop` to show at once. A swap costs
1.5 to 3.5 ms and happens only when what the picture shows changed.

State lives in sys.modules["_kittymux_pxbar_rt"]: a config reload re-runs this module, and the picture's hit bands and
signature and a pending reorder must survive it.
"""
from __future__ import annotations

import os
import sys
import time
import types

import kittymux_groups
from kittymux_atlas import pixel_scale

PLACEHOLDER = "/kittymux/pxbar"          # any non-empty path: kitty takes the PNG bytes, the path only says "an image"
_S = sys.modules.setdefault("_kittymux_pxbar_rt", types.SimpleNamespace(windows={}, resources=None, last_ms=0.0, expanded=set()))
if not hasattr(_S, "expanded"):
    _S.expanded = set()
if not hasattr(_S, "folds"):
    _S.folds = {}                         # preferences survive picture resets on config reload
if not hasattr(_S, "view"):
    _S.view = {}                          # os window id → {"start", "user", "active"}: where the picture is scrolled to; dropped by clear()
if not hasattr(_S, "step_at"):
    _S.step_at = None                     # monotonic time of the last sidebar draw showing working steps (all agents together)
if not hasattr(_S, "step_timer"):
    _S.step_timer = None                  # one-shot timer id while a visible working step waits for STEP_S


_no_painter = ""                          # why nothing here can draw, once that is known; a reload, which may bring a library, asks again


def can_draw() -> bool:
    return not _no_painter


def rex_hosts() -> tuple:
    feed = getattr(_S, "rex_feed", None)
    if feed is not None and not getattr(feed, "window_rows", False):
        # A pre-window feed (and its running worker methods) survived a hot upgrade.
        stop_rex()
        feed = None
    if feed is None:
        from kittymux_rex import Feed
        feed = _S.rex_feed = Feed()
    return feed.hosts()


def changed_rex_windows() -> tuple:
    feed = getattr(_S, "rex_feed", None)
    if feed is None:
        return ()
    if not _S.windows:
        stop_rex()
        return ()
    hosts = feed.hosts()
    if hosts == getattr(_S, "rex_snapshot", None):
        return ()
    _S.rex_snapshot = hosts
    return tuple(_S.windows)


def stop_rex() -> None:
    feed = vars(_S).pop("rex_feed", None)
    if feed is not None:
        feed.close()
    _S.rex_snapshot = None


def release_cairo() -> None:
    """Let go of every cairo object the picture keeps alive, before kitty exits (why: kittymux_paint.release). Nothing drawn, nothing to do."""
    _S.resources = None
    try:
        paint = sys.modules.get("kittymux_paint")
        if paint is not None:
            paint.release()
    except Exception:
        pass


def hook_exit(boss) -> None:
    """Run release_cairo right after Boss.destroy(): kitty resets cairo in main()'s `finally`, after destroy and BEFORE Python's
    atexit (an atexit hook ran too late). Once per kitty; the wrapper looks this module up when it runs, so a hot reload's
    newer release_cairo is the one called."""
    original = getattr(boss, "destroy", None)
    if not callable(original) or getattr(boss, "_kittymux_cairo_hooked", False):
        return

    def destroy(*args, **kwargs):
        try:
            return original(*args, **kwargs)
        finally:
            mod = sys.modules.get(__name__)
            if mod is not None:
                mod.stop_rex()
                mod.release_cairo()

    try:
        boss.destroy = destroy
        boss._kittymux_cairo_hooked = True
    except Exception:                     # never let the exit hook cost a frame of the bar
        pass


def _resources():
    import kittymux_paint as dp
    if type(_S.resources) is not dp.Resources:      # after a reload it is the previous version's, without the caches this one uses
        _S.resources = dp.Resources()
    return _S.resources


def metrics(os_window_id: int):
    """(bar_right_px, window_height_px, scale) for an OS window whose bar is on the left and shown, else None (publish then
    takes the picture away). A hidden bar (one tab under `tab_bar_min_tabs 2`, or hidden) still gets drawn by kitty, with
    the geometry of its last layout: without this check every redraw put the picture back behind the terminal's text."""
    from kitty.fast_data_types import get_boss, get_os_window_size
    tm = get_boss().os_window_map.get(os_window_id)
    if tm is None or getattr(tm, "tab_bar", None) is None:
        return None
    import kittymux_barsize
    if not kittymux_barsize.bar_shown(tm):
        return None
    g = tm.tab_bar.window_geometry
    size = get_os_window_size(os_window_id) or {}
    fb_h = int(size.get("framebuffer_height") or g.bottom)
    try:
        from kitty.fast_data_types import pt_to_px
        scale = pixel_scale(pt_to_px(72, os_window_id) / 96)
    except ImportError:
        scale = pixel_scale(float(size.get("xscale") or 1.0))
    if g.left > 2 * scale * 10:               # the bar is not at the left edge (a right-hand bar): not handled yet
        return None
    return int(g.right), fb_h, scale


PIC_MAX_PX = 8192          # kitty refuses a background PNG past 10000 px a side ("PNG image is too large"), and then the bar retried on
                           # every redraw. No screen is this tall; a window that is (Xvfb with a remembered size) gets the top of it


def picture_height(fb_h) -> int:
    """The picture's height in device px for a window `fb_h` tall: the window's own, capped where kitty would refuse it."""
    try:
        return max(1, min(int(fb_h), PIC_MAX_PX))
    except (TypeError, ValueError):
        return 1


def folds(osw, order="activity"):
    return _S.folds.setdefault(osw, {}).setdefault(order, set())


def fold_project(osw, project, fold):
    hidden = folds(osw, "project")
    folds(osw, "opened").discard(project)
    if fold:
        hidden.add(project)
        _S.expanded.discard(project)
    else:
        hidden.discard(project)
        _S.expanded.add(project)


def prune(live) -> None:
    """Drop pictures, scroll positions and fold preferences when their OS window goes away."""
    for table in (_S.windows, _S.view, _S.folds):
        for osw in [k for k in table if k not in live]:
            table.pop(osw, None)
    _cancel_step_timer_if_idle()


ORDER_FLAG = "bar-activity"       # $KITTYMUX_STATE/bar-activity present: the sidebar orders its rows by activity, not by project


def _order_flag() -> str:
    import kittymux_switches
    return os.path.join(kittymux_switches.state_dir(), ORDER_FLAG)


def by_activity() -> bool:
    return os.path.exists(_order_flag())


def toggle_order() -> bool:
    """The other order, kept across restarts; returns whether it is by activity now. The next pass redraws."""
    flag = _order_flag()
    if by_activity():
        os.unlink(flag)
        return False
    os.makedirs(os.path.dirname(flag), mode=0o700, exist_ok=True)
    open(flag, "a").close()
    return True


def draw_scale(scale):
    return pixel_scale(scale * ui_scale(font_points()))


def is_rail(osw):
    m = metrics(osw)
    return bool(m and m[0] < RAIL_MAX * draw_scale(m[2]))


def commands(window, read):
    try:
        cmds = read(window)
    except (OSError, ValueError, TypeError):
        cmds = None
    return cmds or [list(window.child.argv or ())]


def _panes(tab):
    return [w for w in tab if getattr(w, "overlay_parent", None) is None]


def rail_lead(tab, read):
    """First agent in tab order, otherwise the first pane. Focus is irrelevant."""
    import kittymux_agents
    import kittymux_closeguard

    panes = _panes(tab) if tab else []
    if len(panes) < 2:
        return None
    states = kittymux_closeguard.window_states(panes)
    for w in panes:
        if states[str(w.id)][1] or any(kittymux_agents.agent_in(cmd) for cmd in commands(w, read)):
            return w
    return panes[0]


def home_cwd(boss, tab_id, read):
    """The folder a tab is listed under: that of `rail_lead`. "" for a single pane. A click into another pane must not move the
    row, and every row below it, to another project's heading."""
    try:
        w = rail_lead(boss.tab_for_id(tab_id), read)
        return (w.child.current_cwd or w.child.cwd or "") if w else ""
    except Exception:
        return ""


def stack(tab, lead, read):
    import kittymux_closeguard
    import kittymux_logos as logos

    panes = _panes(tab)
    if len(panes) < 2:
        return ()
    states = kittymux_closeguard.window_states(panes)
    others = []
    for w in panes:
        if w is not lead:
            agent = states[str(w.id)][1]
            key = logos.key_for_agent(agent) if agent else logos.logo_for_cmdlines(commands(w, read))
            others.append((agent, key))
    return logos.stack(others)


def _laid_out(os_window_id, fb_h) -> bool:
    """Has kitty laid the panes out for the window's present height? It learns the size first. Cards drawn in between have no panes
    to go with: they were taken down, and kitty's own title lines showed for a moment."""
    from kitty.fast_data_types import viewport_for_window
    return viewport_for_window(os_window_id)[3] == int(fb_h)


def _upload(boss, os_window_id: int, png: bytes) -> None:
    """kitty sends a picture to the GPU in whatever GL context is current, and right after an OS window closed there is none: then make this
    window's current, as kitty does before it draws. Without it the sidebar and the cards went away and came back, and the panes with them."""
    def send():
        boss.set_background_image(PLACEHOLDER, (os_window_id,), False, "clamped", png_data=png)
    try:
        send()
    except ValueError:
        import ctypes as ct
        from kitty.constants import glfw_path, is_wayland
        from kitty.fast_data_types import handle_for_window_id
        glfw = ct.PyDLL(glfw_path("wayland" if is_wayland() else "x11"), mode=os.RTLD_NOLOAD)
        glfw.glfwGetCurrentContext.restype = ct.c_void_p
        if glfw.glfwGetCurrentContext():
            raise                                  # something else is wrong with it
        glfw.glfwMakeContextCurrent(ct.c_void_p(handle_for_window_id(os_window_id)))
        send()


REST_S = 0.45
STEP_S = 2.0                              # at most one working-step redraw every 2 s for all agents together


def _window_hidden(os_window_id: int) -> bool:
    """True when kitty reports this OS window is hidden or minimized."""
    try:
        from kitty.fast_data_types import os_window_is_invisible
        return bool(os_window_is_invisible(os_window_id))
    except Exception:
        return False


def _without_steps(groups) -> tuple:
    """Groups with working-row step text cleared so step-only updates stay distinct from state, title or layout changes."""
    from dataclasses import replace
    return tuple(
        replace(g, rows=tuple(
            replace(r, meta="", meta_tone="") if r.state == "working" and r.meta_tone != "waiting" else r
            for r in g.rows
        ))
        for g in groups
    )


def _cancel_step_timer_if_idle() -> None:
    if any(v.get("step_dirty") for v in _S.view.values()):
        return
    timer, _S.step_timer = getattr(_S, "step_timer", None), None
    if timer is not None:
        try:
            from kitty.fast_data_types import remove_timer
            remove_timer(timer)
        except Exception:
            pass


def _step_flush(timer_id) -> None:
    if timer_id != getattr(_S, "step_timer", None):
        return
    _S.step_timer = None
    try:
        from kitty.fast_data_types import get_boss
        import kittymux_scan
        boss = get_boss()
    except Exception:
        return
    for osw, view in tuple(_S.view.items()):
        if view.pop("step_dirty", False):
            tm = boss.os_window_map.get(osw)
            if tm is not None:
                kittymux_scan.refresh_bar(tm)


def _settle_peek(os_window_id: int) -> None:
    peek = sys.modules.get("kittymux_peek")
    if peek and os_window_id in peek._RT.windows:
        peek.settle(peek._RT.windows[os_window_id])


def toggle_section(osw, project):
    view = _S.view[osw]
    folds(osw).symmetric_difference_update({project})
    view.update(immediate=True, user=True)


def _settle(timer):
    from kitty.fast_data_types import get_boss
    import kittymux_scan
    for osw, view in tuple(_S.view.items()):
        if view.get("pending") == timer:
            view.pop("pending")
            tm = get_boss().os_window_map.get(osw)
            if tm:
                kittymux_scan.refresh_bar(tm)


def _defer(view, old, groups):
    """Coalesce only background reorders. A later change never moves the first deadline."""
    def snapshot(seq):
        order = tuple((g.project, g.members, tuple((r.tab_id, r.pane) for r in g.rows)) for g in seq)
        active = next(((r.tab_id, r.pane) for g in seq for r in g.rows if r.active), None)
        urgent = tuple(group for group in order if group[0] in ("Needs you", "Failed"))
        return order, active, urgent

    def members(order):
        return {key for _, folded, rows in order for key in (rows or folded)}

    before, focus, urgent = snapshot(old)
    after, selected, requests = snapshot(groups)
    if (view.pop("immediate", False) or not old or before == after or focus != selected or urgent != requests
            or not members(before).issubset(members(after))):
        view.pop("deadline", None)
        return False
    now = time.monotonic()
    wait = view.setdefault("deadline", now + REST_S) - now
    if wait <= 0:
        view.pop("deadline", None)
        return False
    if not view.get("pending"):
        import kittymux_timers
        view["pending"] = kittymux_timers.add(__name__, "_settle", wait, False)
    return bool(view.get("pending"))


def publish(os_window_id: int, groups, pal, activity: bool = False) -> bool:
    """Render and show the picture when what it shows changed. Returns True when it swapped."""
    try:
        from kitty.fast_data_types import get_boss
        prune(get_boss().os_window_map)
    except Exception:
        pass
    m = metrics(os_window_id)
    if m is None:                             # no bar shown on the left (hidden, or on another edge): no picture, no hit bands,
        clear(os_window_id)
        return False
    right, fb_h, scale = m
    fb_h = picture_height(fb_h)
    scale = pixel_scale(scale) if right < RAIL_MAX * scale else draw_scale(scale)
    alpha = material_alpha(os_window_id)
    try:
        from kitty.fast_data_types import get_options
        tm = get_boss().os_window_map.get(os_window_id)
    except (ImportError, AttributeError):
        tm = None
    if getattr(tm, "_kirx_owner", None) and os_window_id in _S.windows and not _laid_out(os_window_id, m[1]):
        return False                          # halfway through a resize: the layout that follows draws the bar again
    scene, card_hits, encode = None, {}, None
    if tm and ("kittymux-pxbar-cards.pipeline" in str(get_options().custom_shaders) or getattr(tm, "_kirx_owner", None)):
        import kittymux_cards as cards
        scene = cards.scene(tm, right, fb_h, scale)
        if scene:
            def encode(surface, opaque):
                return cards.encode(surface, scene, pal, _resources(), fb_h, scale, card_hits)
    import kittymux_undo
    closed = kittymux_undo.row(os_window_id)
    rail = right < RAIL_MAX * scale
    raw_rows = {r.tab_id: r for g in groups for r in g.rows if r}
    if not activity:
        hidden = folds(os_window_id, "project")
        if hidden:
            hidden.intersection_update(g.project for g in groups)
            groups = [g.fold()
                      if g.project in hidden and g.rows and not g.heading else g for g in groups]
    render_groups = tuple(groups)
    groups = kittymux_groups.drawn(groups, activity=activity, rail=rail)
    if activity or rail:
        render_groups = groups
    rows = [r for g in groups for r in (g.rows or ((None,) if rail else ()))]
    active = next(((r.tab_id, r.pane) for r in rows if r and r.active), None)
    view = _S.view.setdefault(os_window_id, {"start": 0, "user": False, "active": active})
    prior = _S.windows.get(os_window_id, {}).get("sig")
    if activity and not rail and prior and len(prior) >= 10 and prior[8] and prior[1:5] == (pal, right, fb_h, scale):
        if _defer(view, prior[0], groups):
            # Headers may already need a new atlas. Keep only the sidebar in its old order.
            render_groups = groups = prior[0]
            rows = [r for g in groups for r in g.rows]
            active = view["active"]
    else:
        view.pop("cache", None)
        view.pop("deadline", None)
    if view["active"] != active:                 # you moved to another tab: the view follows it again
        view.update(user=False, active=active)
    sig = (groups, pal, right, fb_h, scale, view["start"], view["user"], alpha, activity, scene, closed)
    w = _S.windows.get(os_window_id)
    if w is not None and w.get("sig") == sig:
        view.pop("step_dirty", None)
        _cancel_step_timer_if_idle()
        w["rows"] = raw_rows
        _settle_peek(os_window_id)
        return False
    step_only = (w is not None and prior is not None and len(prior) == len(sig)
                 and prior[1:] == sig[1:] and _without_steps(prior[0]) == _without_steps(groups))
    if step_only:
        if _window_hidden(os_window_id):
            view.pop("step_dirty", None)
            _cancel_step_timer_if_idle()
            w["rows"] = raw_rows
            _settle_peek(os_window_id)
            return False
        start, shown = view["start"], int(w.get("shown") or 0)
        prior_rows = [r for g in prior[0] for r in (g.rows or ((None,) if rail else ()))]
        if not any(a != b for a, b in zip(prior_rows[start:start + shown], rows[start:start + shown])):
            view.pop("step_dirty", None)
            _cancel_step_timer_if_idle()
            w["rows"] = raw_rows
            _settle_peek(os_window_id)
            return False
        now = time.monotonic()
        last = getattr(_S, "step_at", None)
        wait = 0.0 if last is None else (last + STEP_S - now)
        if wait > 0.01:
            if getattr(_S, "step_timer", None) is None:
                import kittymux_timers
                _S.step_timer = kittymux_timers.add(__name__, "_step_flush", wait, False)
            if getattr(_S, "step_timer", None) is not None:
                view["step_dirty"] = True
                w["rows"] = raw_rows
                _settle_peek(os_window_id)
                return False
    try:
        import kittymux_paint  # noqa: F401
    except (ImportError, ValueError) as e:       # not an error: the sidebar is text, and `kirx doctor` says why
        global _no_painter
        _no_painter = str(e) or "no painter"
        clear(os_window_id)
        return False
    import kittymux_barpx as bp
    t0 = time.perf_counter()
    pic = None
    for _ in range(4):                           # at most a few renders: the "↑ above" band changes how many fit
        pic = bp.render(render_groups, pal, width=right / scale, height=fb_h / scale,
                        scale=scale, **{name: v for name, v in (("encode", encode), ("closed", closed)) if v},
                        **({"row_cache": view.setdefault("cache", {})} if activity and not rail else {}),
                        resources=_resources(), start=view["start"], alpha=alpha, activity=activity)
        i = next((k for k, r in enumerate(rows) if r and r.active), None)
        if view["user"] or i is None or pic.start <= i < pic.start + max(1, pic.shown):
            break
        shown = max(1, pic.shown)
        margin = min(MARGIN, max(0, shown - 1) // 2)          # a little context around the active tab, never past the ends
        view["start"] = max(0, i - margin) if i < pic.start else max(0, i - shown + 1 + min(margin, len(rows) - 1 - i))
    view["start"] = pic.start
    sig = (groups, pal, right, fb_h, scale, view["start"], view["user"], alpha, activity, scene, closed)
    from kitty.fast_data_types import get_boss, mark_os_window_dirty, wakeup_main_loop
    hook_exit(get_boss())
    _upload(get_boss(), os_window_id, pic.png)
    mark_os_window_dirty(os_window_id)
    wakeup_main_loop()
    _S.last_ms = (time.perf_counter() - t0) * 1000
    rest = sys.modules.get("kittymux_rest")
    if rest is not None and hasattr(rest, "note_activity"):
        rest.note_activity()
    inset = scene[1].margin if scene else 0
    _S.windows[os_window_id] = {"sig": sig, "hits": pic.hits, "cards": card_hits, "atlas_inset": inset,
                              "right": right, "shown": pic.shown, "total": pic.total, "rows": raw_rows}
    view.pop("step_dirty", None)
    _cancel_step_timer_if_idle()
    if step_only or (not rail and any(r and r.state == "working" and not r.muted for r in rows[view["start"]:view["start"] + pic.shown])):
        _S.step_at = time.monotonic()
    try:
        import kittymux_peek
        kittymux_peek.observe(os_window_id, rail)
    except (ImportError, AttributeError, OSError):
        pass
    return True


def page(os_window_id: int, direction: int) -> None:
    """A click on "↑ N above" (-1) or "↓ N below" (+1): scroll a page that way. The view stays there until you change tab."""
    w = _S.windows.get(os_window_id)
    view = _S.view.get(os_window_id)
    if w is None or view is None:
        return
    shown, total = max(1, int(w.get("shown") or 1)), int(w.get("total") or 0)
    if total <= shown and view["start"] == 0:
        return                                    # everything fits: nothing to page to (leader . on a short list)
    step = max(1, shown - 1)
    view["start"] = max(0, min(max(0, total - shown), view["start"] + direction * step))     # the last full page, not past it
    view["user"] = True


UI_TITLE_PX = 13.0          # kittymux_barpx.T_TITLE: the size every other dimension of the picture is designed around
UI_PER_FONT_PX = 0.82       # the title against the terminal's font size (the mockup: 13 px beside 14 px Inter-ish; a monospace
                            # font reads a little larger at the same px, so a little under the mockup's 0.93)
UI_SCALE_MAX = 1.5


def ui_scale(font_pt) -> float:
    """How much larger than designed the picture is drawn so it sits with the terminal's text: the title follows the font
    (14.5 pt -> ~16 px). Never smaller than designed, never more than UI_SCALE_MAX; 1.0 when the size is unknown."""
    try:
        px = float(font_pt) * 4.0 / 3.0                        # points -> logical px (1/96 in)
    except (TypeError, ValueError):
        return 1.0
    if px <= 0:
        return 1.0
    return round(min(UI_SCALE_MAX, max(1.0, px * UI_PER_FONT_PX / UI_TITLE_PX)), 3)


def font_points():
    try:
        from kitty.fast_data_types import get_options
        return getattr(get_options(), "font_size", None)
    except Exception:
        return None


def glass_alpha(opacity) -> float:
    """Kitty applies opacity to terminal cells. The background picture owns its own alpha."""
    try:
        return max(0.0, min(1.0, float(opacity)))
    except (TypeError, ValueError):
        return 1.0


def material_alpha(os_window_id) -> float:
    try:
        from kitty.fast_data_types import background_opacity_of
        return glass_alpha(background_opacity_of(os_window_id))
    except (ImportError, AttributeError):
        pass
    try:
        from kitty.fast_data_types import get_options
        return glass_alpha(getattr(get_options(), "background_opacity", 1.0))
    except Exception:
        return 1.0


def configured_background(opts) -> tuple:
    """(path, layout) of the background_image in kitty.conf, or (None, None): what the window shows without the picture."""
    path = getattr(opts, "background_image", None)
    if isinstance(path, (tuple, list)):        # kitty 0.51: tuple[str, ...]; kitty itself shows the first (boss.py)
        path = path[0] if path else None
    if not path or str(path).lower() == "none":
        return None, None
    return str(path), getattr(opts, "background_image_layout", None)


def clear(os_window_id: int) -> None:
    """Take the picture away (the switch went off, the bar moved, the client attached): the window's own background, the
    one kitty.conf configures if any, comes back."""
    try:
        from kitty.fast_data_types import get_boss
        tm = get_boss().os_window_map.get(os_window_id)
        if getattr(tm, "_kirx_owner", None):
            import kittymux_cards
            kittymux_cards.reset(tm)
    except Exception:
        pass
    peek = sys.modules.get("kittymux_peek")
    if peek and os_window_id in peek._RT.windows:
        peek.observe(os_window_id, False)
    _S.view.pop(os_window_id, None)
    _cancel_step_timer_if_idle()
    if _S.windows.pop(os_window_id, None) is None:
        return
    restore_background(os_window_id)


def restore_background(os_window_id):
    try:
        from kitty.fast_data_types import get_boss, get_options, mark_os_window_dirty, wakeup_main_loop
        path, layout = configured_background(get_options())
        get_boss().set_background_image(path, (os_window_id,), False, layout)
        mark_os_window_dirty(os_window_id)
        wakeup_main_loop()
    except Exception:
        pass


def drawn_groups(os_window_id: int):
    """The groups the picture on screen shows (its rows in drawn order, folded groups empty), or None when none is up."""
    w = _S.windows.get(os_window_id)
    sig = (w or {}).get("sig") or ()
    return list(sig[0]) if sig else None


def row(os_window_id: int, tab_id: int):
    """What the bar knows about a tab, drawn or not (the compact bar draws no text), or None."""
    return ((_S.windows.get(os_window_id) or {}).get("rows") or {}).get(tab_id)


def drop_spans(bar, y, coordinate, spans):
    """Absolute row bands for a drawn rail. Elsewhere trim the first cell
    span so the header cannot shift the insertion boundary."""
    import kittymux_layout as layout
    try:
        if not getattr(bar, "is_vertical", False):
            return coordinate, spans
        osw = getattr(bar, "os_window_id", None)
        if rail(osw):
            return y, [(h.tab_id, h.y0, h.y1) for h in _S.windows[osw]["hits"] if h.kind == "tab"]
        if spans:
            # The first cell extent includes the header. Do not count it
            # toward the insertion midpoint of the first tab.
            g = bar.window_geometry
            compact = (g.right - g.left) / bar.cell_width <= layout.COMPACT_MAX_COLS
            lines = int((g.bottom - g.top) // bar.cell_height)
            hdr_px = layout.header_rows(lines, bar.max_tab_title_lines, compact) * bar.cell_height
            tid, start, end = spans[0]
            if end - start > hdr_px and start == 0:
                spans = [(tid, start + hdr_px, end)] + list(spans[1:])
    except (AttributeError, TypeError, ValueError):
        pass
    return coordinate, spans


def details(entry, message):
    """The verdict and question belong to the pane that decided the tab's state."""
    return dict(speaker=str(entry.get("wid") or ""), since=entry.get("ts_state") or 0, message=message)


def active(os_window_id: int) -> bool:
    return os_window_id in _S.windows


def band_at(os_window_id: int, x_px: float, y_px: float):
    """The picture's band under a window-pixel point: a kittymux_barpx.Hit, or None (no picture here, or outside it)."""
    w = _S.windows.get(os_window_id)
    if w is None or x_px < 0 or x_px >= w["right"]:
        return None
    whole = None
    for h in w["hits"]:
        if h.y0 <= y_px < h.y1:
            x0, x1 = getattr(h, "x0", 0), getattr(h, "x1", 0)
            if x1 > x0:                                   # a control with its own x range wins over the band under it
                if x0 <= x_px < x1:
                    return h
            elif whole is None:
                whole = h
    return whole


RAIL_MAX = 130          # logical px, kittymux_barpx.RAIL_MAX (no cairo import here)
MARGIN = 2              # tab rows kept in view beyond the active one when the view follows it
CLOSE_W = 34            # logical px at a row's right end that are the close cross (matches the shader's cover)
TITLE_LINE = 32         # logical px: the cross sits in a row's first line


def cross_shown(opts=None) -> bool:
    """The close cross is drawn by kittymux-pxbar.slang: without that shader running there is no cross, so no click may
    close a tab (the geninclude loads it only with kitty >= 0.49, slangc and the switch on)."""
    try:
        if opts is None:
            from kitty.fast_data_types import get_options
            opts = get_options()
        return "kittymux-pxbar" in str(getattr(opts, "custom_shaders", "") or "")
    except Exception:
        return False


def close_hit(os_window_id: int, x_px: float, y_px: float):
    """The window, tab and pane whose close cross is under a window-pixel point, else 0 (also when the cross is not drawn)."""
    if not cross_shown():
        return 0
    w = _S.windows.get(os_window_id)
    band = band_at(os_window_id, x_px, y_px)
    if w is None or band is None or band.kind != "tab":
        return 0
    scale = w["sig"][4] if w.get("sig") else 1.0
    if w["right"] / scale < RAIL_MAX:
        # The cross replaces the tile's badge. Keep the centre free for selection.
        left = min(w["right"] - 20 * scale, w["right"] / 2 + 2 * scale)
        return (os_window_id, band.tab_id, 0) if left <= x_px < left + 20 * scale and y_px < band.y0 + 20 * scale else 0
    if x_px < w["right"] - CLOSE_W * scale or y_px >= band.y0 + TITLE_LINE * scale:
        return 0
    return os_window_id, band.tab_id, getattr(band, "pane", 0)


def toggle_group(project: str, osw=None) -> None:
    """Open a folded group, or fold it again (a click on its label). The next pass redraws."""
    if osw is not None:
        folds(osw, "project").discard(project)
    if project in _S.expanded:
        _S.expanded.discard(project)
    else:
        _S.expanded.add(project)


def toggle_folds(os_window_id: int) -> bool:
    """The keyboard's way to the folds (leader f): open every group this window's bar shows folded, or, when none is, fold
    back the ones opened. True when something changed (the next pass redraws)."""
    groups = drawn_groups(os_window_id)
    if not groups:
        return False
    shown = {g.project for g in groups}                       # only what THIS window's bar shows: another window keeps its own
    folded = {g.project for g in groups if g.hidden}
    by_hand, opened = folds(os_window_id, "project"), folds(os_window_id, "opened")        # opened: were folded by hand
    if folded:
        opened |= folded & by_hand
        by_hand -= folded
        _S.expanded |= folded
        return True
    by_hand |= opened & shown
    opened.clear()
    mine = _S.expanded & shown
    _S.expanded -= mine
    return bool(mine)


def expanded() -> frozenset:
    return frozenset(_S.expanded)


def prune_expanded(live_projects) -> None:
    """Forget opened groups whose tabs are all gone, so the set never outgrows the projects on screen."""
    _S.expanded &= set(live_projects)


def row_box(os_window_id: int, tab_id: int):
    """A tab's row in window pixels, or None when it is not on screen."""
    w = _S.windows.get(os_window_id)
    row = next((h for h in w["hits"] if h.kind == "tab" and h.tab_id == tab_id), None) if w else None
    return row and (row.x0, row.y0, row.x1 or w["right"], row.y1)


def rail(os_window_id: int) -> bool:
    """Is the compact bar drawn here?"""
    w = _S.windows.get(os_window_id)
    return bool(w and w["right"] / (w["sig"][4] if w.get("sig") else 1.0) < RAIL_MAX)


def close_tab(boss, tab_id: int, again: str = "click ×") -> None:
    """The close cross, and the menu's Close: kittymux_ask.ask_close at the tab's row."""
    import kittymux_ask
    kittymux_ask.ask_close(boss, [tab_id], again=again)
