"""Passive compact-row previews. Only a change of row can start a timer."""
import os
import sys
import time
import types

_RT = sys.modules.setdefault("_kittymux_peek_rt", types.SimpleNamespace(windows={}))
DELAY = .350
SWITCH_DELAY = .040
WARM_S = .300
WIDTH = 246
GAP = 12
INSET = 12
LINE = 18
RADIUS = 12
PANE_LINE = 22
LABEL = {"waiting": "Needs you", "limited": "Usage limit", "working": "Working",
         "error": "Failed", "done": "Finished", "unread": "New output"}


def observe(osw, enabled, previews=True):
    """Kitty drops bar motion before its Python handlers. Chain its own
    GLFW callbacks on the tested ABI. Keep the original callable and the
    trampoline alive over config reloads. No capture or event synthesis.
    `previews` is for the rail. The wide bar only fades its rows (kittymux_motion).
    """
    from kitty.constants import glfw_path, is_wayland, version
    from kitty.fast_data_types import get_boss, handle_for_window_id, get_os_window_size
    if tuple(version)[:3] != (0, 51, 1) or not sys.platform.startswith("linux"):
        return
    states = _RT.windows
    for dead in states.keys() - get_boss().os_window_map.keys():
        dismiss(states.pop(dead))
    if not enabled:
        if osw in states:
            dismiss(states[osw])
            states[osw].enabled = False
        return
    install()
    if osw not in states:
        import ctypes as ct
        lib = ct.PyDLL(glfw_path("wayland" if is_wayland() else "x11"), mode=os.RTLD_NOLOAD)
        handle = handle_for_window_id(osw)
        state = states[osw] = types.SimpleNamespace(
            osw=osw, callbacks=[], enabled=False, timer=None, row=0, layer=None,
            pressed=0, focused=True, warm_until=0.0)

        def chain(name, *args):
            setter = getattr(lib, "glfwSet" + name + "Callback")
            setter.argtypes, setter.restype = (ct.c_void_p, ct.c_void_p), ct.c_void_p
            signature = ct.PYFUNCTYPE(None, ct.c_void_p, *args)

            @signature
            def callback(window, *values):
                try:
                    mod = sys.modules.get(__name__)
                    if state.enabled and mod is not None:
                        mod.event(state, name, values)
                finally:
                    if previous:
                        previous(window, *values)

            state.callbacks.append(callback)
            original = setter(handle, callback)
            previous = signature(original) if original else None

        chain("CursorPos", ct.c_double, ct.c_double)
        chain("CursorEnter", ct.c_int)
        chain("MouseButton", ct.c_int, ct.c_int, ct.c_int)
        chain("Scroll", ct.c_void_p)
        chain("WindowFocus", ct.c_int)
    state = states[osw]
    for attr, default in (("pressed", 0), ("focused", True), ("warm_until", 0.0)):
        if not hasattr(state, attr):
            setattr(state, attr, default)
    settle(state)
    if not state.enabled:
        state.pressed = 0
    size = get_os_window_size(osw)
    state.ratio = tuple(size["framebuffer_" + k] / max(1, size[k]) for k in ("width", "height"))
    import kittymux_pxbar as px
    state.width = px._S.windows[osw]["right"]
    state.enabled, state.previews, state.over = True, previews, None


def place(state):
    """Where the pointer's row is drawn, and everything else that decides how its card looks."""
    import kittymux_pxbar as px
    picture = px._S.windows.get(state.osw) or {"hits": (), "sig": ()}
    return next((h for h in picture["hits"] if h.tab_id == state.row), None), picture["sig"][1:5]


def titles(tab):
    """The names of the panes on a card, as the scanner compares them: an agent's spinner in its title is no change."""
    import kittymux_pxbar as px
    from kittymux_titles import clean
    return [clean(w.title) for w in px._panes(tab)] if tab else []


def settle(state):
    """The bar changed. The card stays while its own row does, and is drawn again only for its own tab."""
    import kittymux_pxbar as px
    if not state.row or place(state) != getattr(state, "place", None):
        dismiss(state)
    elif state.layer is not None and state.timer is None:
        from kitty.fast_data_types import get_boss
        if px.row(state.osw, state.row) == state.text and titles(get_boss().tab_for_id(state.row)) == getattr(state, "titles", None):
            return
        import kittymux_timers
        state.timer = kittymux_timers.add(__name__, "ready", SWITCH_DELAY, False)       # not from inside a draw


def install():
    """Dismiss before a structural change (a key: kittymux_rest.keyboard). The
    original method always gets its arguments and decides what to do."""
    from kitty.tabs import Tab, TabManager
    from kitty.window import Window
    from kittymux_barsize import _hook

    def before(original):
        def wrapped(*args, **kwargs):
            try:
                cancel()
            except Exception:
                # A damaged preview must never drop a key or prevent a launch.
                from kittymux_barsize import _debug_exc
                _debug_exc()
            return original(*args, **kwargs)
        return wrapped

    _hook(Window, "__init__", before)
    _hook(TabManager, "remove", before)
    _hook(TabManager, "set_active_tab", before)
    _hook(Tab, "remove_window", before)


def cancel():
    for state in tuple(_RT.windows.values()):
        if state.row or state.timer is not None or state.layer is not None:
            dismiss(state)


def dismiss(state, *, keep_warm=False):
    state.row = 0
    if not keep_warm:
        state.warm_until = 0.0
    if state.timer is not None:
        from kitty.fast_data_types import remove_timer
        timer, state.timer = state.timer, None
        remove_timer(timer)
    if state.layer is not None:
        layer, state.layer = state.layer, None
        layer.finish()


def event(state, kind, values):
    import kittymux_motion as motion
    if kind != "CursorPos":
        if kind == "CursorEnter" and not values[0]:
            motion.hover(state.osw, None)
        if kind == "MouseButton":
            btn = int(values[0])
            pressed = int(state.pressed or 0)
            state.pressed = (pressed | (1 << btn)) if values[1] else (pressed & ~(1 << btn))
        elif kind == "WindowFocus":
            state.focused = bool(values[0])
            if not state.focused:
                state.pressed = 0
        dismiss(state)
        return
    if state.pressed or not getattr(state, "previews", True):
        rows(state, *values)
    if not getattr(state, "focused", True) or state.pressed or not getattr(state, "previews", True):
        if state.row or state.timer is not None or state.layer is not None:
            dismiss(state)
        return
    x, y = values[0] * state.ratio[0], values[1] * state.ratio[1]
    if not (state.row or state.timer is not None or state.layer is not None) and (x < 0 or x >= state.width or y < 0):
        return
    import kittymux_pxbar as px
    band = px.band_at(state.osw, x, y)
    tid = band.tab_id if band and band.kind == "tab" else 0
    if tid == state.row:
        return
    now = time.monotonic()
    warm = state.layer is not None or now < getattr(state, "warm_until", 0.0)
    dismiss(state, keep_warm=bool(tid and warm))
    motion.hover(state.osw, band)
    if tid:
        state.row = tid
        state.place = place(state)
        if warm:
            state.warm_until = now + WARM_S
        import kittymux_timers
        state.timer = kittymux_timers.add(__name__, "ready", SWITCH_DELAY if warm else DELAY, False)


def rows(state, x, y):
    """Only the sidebar's rows. Most of what the pointer does is over the panes, and ends at the first line."""
    x, y = x * state.ratio[0], y * state.ratio[1]
    inside = 0 <= x < state.width and y >= 0
    if inside or state.over is not None:
        import kittymux_motion as motion
        import kittymux_pxbar as px
        state.over = px.band_at(state.osw, x, y) if inside else None
        motion.hover(state.osw, state.over)


def ready(timer):
    for state in _RT.windows.values():
        if state.timer == timer:
            state.timer = None
            show(state)
            return


def pane_info(window):
    import kittymux_agents as agents
    from kittymux_cards import foreground
    from kittymux_place import clean
    cmd, _ = foreground(window.child)
    agent = agents.agent_in(cmd, window.user_vars)
    name = agents.product_label(agent) if agent else os.path.basename(cmd[0]).lstrip("-") if cmd else "Shell"
    return clean(name), clean(window.title)


def show(state):
    if not getattr(state, "focused", True) or state.pressed or not state.row:
        return
    if state.layer is not None:
        layer, state.layer = state.layer, None
        layer.finish()
    from kitty.fast_data_types import get_boss, viewport_for_window
    import kittymux_above as above
    import kittymux_pxbar as px
    boss = get_boss()
    osw = state.osw
    tm = boss.os_window_map.get(osw)
    tab = boss.tab_for_id(state.row)
    picture = px._S.windows.get(osw)
    if not tm or not tab or not picture or not tm.active_tab or boss.current_visual_select:
        return
    origin = tm.active_tab.active_window
    if not origin or origin.overlay_parent is not None or getattr(origin, "_kirx_above", False):
        return
    _, pal, _, _, scale = picture["sig"][:5]
    row = state.text = px.row(osw, state.row)
    band = next((h for h in picture["hits"] if h.tab_id == state.row), None)
    if not row or not band:
        return
    central, _, vw, vh, cw, ch = viewport_for_window(osw)
    left = central.left + round(GAP * scale)
    width = min(round(WIDTH * scale), vw - left - round(GAP * scale))
    if width < 120 * scale or vh < 110 * scale:
        return
    import kittymux_paint as dp
    import kittymux_psp
    import kittymux_switches
    from kittymux_place import clean
    windows = px._panes(tab)
    if not windows:
        return
    panes, state.titles = [pane_info(w) for w in windows], titles(tab)
    index = next((i for i, w in enumerate(windows) if str(w.id) == row.speaker), 0)
    report = {}
    private = kittymux_switches.enabled("notify-private")
    if not private and row.speaker:
        rec = kittymux_psp.read_window(windows[index], time.monotonic())
        if rec and rec["state"] == ("blocked" if row.state == "waiting" else row.state):
            report = rec
    label = "Waiting for permission" if report.get("kind") == "permission" else LABEL.get(row.state, "")
    detail = "" if private else clean(report.get("msg") or row.message or row.meta)[:400]
    try:
        png, h = render(row, panes, panes[index][0], label, detail, pal, width, vh - 2 * GAP, scale, px._resources())
    except dp.Error:              # the painter refused the picture: no preview this time
        return
    _, top = above.position(vw, vh, width, h, (left, band.y0))
    state.layer = above.Preview(origin, png, (left, top, width, h), (cw, ch), vw)
    state.warm_until = time.monotonic() + WARM_S


def render(row, panes, app, label, detail, pal, width, limit, scale, resources):
    import kittymux_agents as agents
    import kittymux_barpx as bar
    import kittymux_paint as dp
    from kittymux_theme import raised, blend

    w = width / scale
    room = w - 2 * INSET
    measure = dp.Painter(dp.Canvas(dp.Surface(1, 1)), scale, pal, resources)
    title = row.title or row.project or "Untitled"
    age = row.age
    if isinstance(row.since, (int, float)) and row.since and label:
        elapsed = max(0, time.monotonic() - row.since)
        age = agents.compact_age(elapsed) or f"{int(elapsed)}s"
    in_list = any(name == app and (not text or text == title) for name, text in panes) and len(panes) > 1
    meta = " · ".join(dict.fromkeys(x for x in (row.project, "" if in_list else app, age) if x and x != title))
    if detail in (label, title):
        detail = ""
    headings = bar.wrap(measure, title, room, max(3, int(limit / scale / LINE) - 8), bar.T_TITLE)
    messages = bar.wrap(measure, detail, room - 2 * bar.STEP, 3, bar.T_TITLE)
    y = INSET + (len(headings) + bool(meta)) * LINE
    panel = (len(messages) + bool(label)) * LINE + 2 * bar.STEP if label or messages else 0
    height = y + (bar.STEP + panel if panel else 0) + INSET
    items = panes if len(panes) > 1 else []
    capacity = max(0, int((limit / scale - height) / PANE_LINE))
    if len(items) > capacity:
        remaining = len(items) - capacity + 1
        items = items[:capacity - 1] + [("", f"+{remaining} more panes")] if capacity else []
    height += len(items) * PANE_LINE
    h = min(limit, round(height * scale))
    surface = dp.Surface(width, h)
    pt = dp.Painter(dp.Canvas(surface), scale, pal, resources)
    base = raised(pal)
    pt.fill_rrect(0, 0, w, h / scale, RADIUS, base)
    pt.stroke_rrect(.5, .5, w - 1, h / scale - 1, RADIUS, blend(pal.text, base, .18), width=1)
    y = INSET

    def line(text, ink, size=bar.T_TITLE, inset=0, weight=bar.REGULAR):
        nonlocal y
        bar._faded(pt, INSET + inset, y + LINE / 2, text, size, ink, room - 2 * inset, weight=weight, family=bar.UI)
        y += LINE

    for text in headings:
        line(text, pal.text, weight=bar.MEDIUM)
    if meta:
        line(meta, pal.muted, bar.T_META)
    if panel:
        y += bar.STEP
        pt.fill_rrect(INSET, y, room, panel, bar.STEP, blend(pal.text, base, .055))
        y += bar.STEP
        if label:
            tone = pal.waiting if row.state in bar.NEEDS else pal.alert if row.state == "error" else pal.ok if row.state == "done" else pal.text
            line(label, pal.muted if row.muted else tone, inset=bar.STEP, weight=bar.SEMIBOLD)
        for text in messages:
            line(text, pal.text, inset=bar.STEP)
        y += bar.STEP
    for i, (name, text) in enumerate(items, 1):
        y += PANE_LINE - LINE
        line(f"{i}   " + (text if text and text != title else name) if name else text, pal.muted, bar.T_META)
    return bar._png(surface), h
