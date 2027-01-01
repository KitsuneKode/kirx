"""Passive compact-row previews. Only a change of row can start a timer."""
import os
import sys
import time
import types

_RT = sys.modules.setdefault("_kittymux_peek_rt", types.SimpleNamespace(windows={}))
DELAY = .350
WIDTH = 246
GAP = 12
INSET = 12
LINE = 18
RADIUS = 12
PANE_LINE = 22
LABEL = {"waiting": "Needs you", "limited": "Usage limit", "working": "Working",
         "error": "Failed", "done": "Finished", "unread": "New output"}


def observe(osw, enabled):
    """Kitty drops bar motion before its Python handlers. Chain its own
    GLFW callbacks on the tested ABI. Keep the original callable and the
    trampoline alive over config reloads. No capture or event synthesis.
    """
    from kitty.constants import glfw_path, is_wayland, version
    from kitty.fast_data_types import get_boss, handle_for_window_id, get_os_window_size
    if tuple(version)[:3] != (0, 51, 1) or not sys.platform.startswith("linux"):
        return
    states = _RT.windows
    for dead in states.keys() - get_boss().os_window_map.keys():
        states.pop(dead)
    if not enabled:
        if osw in states:
            dismiss(states[osw])
            states[osw].enabled = False
        return
    if osw not in states:
        import ctypes as ct
        install()
        lib = ct.PyDLL(glfw_path("wayland" if is_wayland() else "x11"), mode=os.RTLD_NOLOAD)
        handle = handle_for_window_id(osw)
        state = states[osw] = types.SimpleNamespace(
            osw=osw, callbacks=[], enabled=False, timer=None, row=0, layer=None, pressed=False)

        def chain(name, *args):
            setter = getattr(lib, "glfwSet" + name + "Callback")
            setter.argtypes, setter.restype = (ct.c_void_p, ct.c_void_p), ct.c_void_p
            signature = ct.PYFUNCTYPE(None, ct.c_void_p, *args)

            @signature
            def callback(window, *values):
                try:
                    if state.enabled:
                        event(state, name, values)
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
    if state.row:
        dismiss(state)
    if not state.enabled:
        state.pressed = False
    size = get_os_window_size(osw)
    state.ratio = tuple(size["framebuffer_" + k] / max(1, size[k]) for k in ("width", "height"))
    import kittymux_pxbar as px
    state.width = px._S.windows[osw]["right"]
    state.enabled = True


def install():
    """Dismiss before a normal key dispatch or a structural change. The
    original method always gets its arguments and decides what to do."""
    from kitty.boss import Boss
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

    _hook(Boss, "dispatch_possible_special_key", before)
    _hook(Window, "__init__", before)
    cancel()


def cancel():
    for state in tuple(_RT.windows.values()):
        if state.row:
            dismiss(state)


def dismiss(state):
    from kitty.fast_data_types import remove_timer
    state.row = 0
    if state.timer is not None:
        timer, state.timer = state.timer, None
        remove_timer(timer)
    if state.layer:
        layer, state.layer = state.layer, None
        layer.finish()


def event(state, kind, values):
    if kind != "CursorPos":
        if kind == "MouseButton":
            state.pressed = bool(values[1])
        elif kind == "WindowFocus":
            state.pressed = False
        if state.row:
            dismiss(state)
        return
    if state.pressed or (not state.row and values[0] * state.ratio[0] >= state.width):
        return
    import kittymux_pxbar as px
    x, y = values[0] * state.ratio[0], values[1] * state.ratio[1]
    band = px.band_at(state.osw, x, y)
    tid = band.tab_id if band and band.kind == "tab" else band if band and band.kind == "foot" else 0
    if tid == state.row:
        return
    immediate = bool(state.layer)
    dismiss(state)
    if tid:
        state.row = tid
        if immediate:
            show(state)
        else:
            import kittymux_timers
            state.timer = kittymux_timers.add(__name__, "ready", DELAY, False)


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
    from kitty.fast_data_types import get_boss, viewport_for_window
    import kittymux_above as above
    import kittymux_pxbar as px
    boss = get_boss()
    osw = state.osw
    tm = boss.os_window_map.get(osw)
    foot = not isinstance(state.row, int)           # a line at the foot: the row is its band
    tab = tm.active_tab if foot and tm else boss.tab_for_id(state.row)
    picture = px._S.windows.get(osw)
    if not tm or not tab or not picture or not tm.active_tab or boss.current_visual_select:
        return
    origin = tm.active_tab.active_window
    if not origin or origin.overlay_parent is not None or getattr(origin, "_kirx_above", False):
        return
    groups, pal, _, _, scale = picture["sig"][:5]
    if foot:
        line = next((x for h, x in zip([h for h in picture["hits"] if h.kind == "foot"], picture["foot"][::-1]) if h == state.row), None)
        if line:
            png, width, height = words(line, pal, scale, px._resources())
            central, _, vw, vh, cw, ch = viewport_for_window(osw)
            left, middle = central.left + round(GAP * scale), (state.row.y0 + state.row.y1) // 2
            if left + width < vw and height < vh:
                state.layer = above.Preview(origin, png, (left, min(vh - height, max(0, middle - height // 2)), width, height), (cw, ch), vw)
        return
    row = next((r for g in groups for r in g.rows if r.tab_id == state.row), None)
    band = next((h for h in picture["hits"] if h.tab_id == state.row), None)
    if not row or not band:
        return
    central, _, vw, vh, cw, ch = viewport_for_window(osw)
    left = central.left + round(GAP * scale)
    width = min(round(WIDTH * scale), vw - left - round(GAP * scale))
    if width < 120 * scale or vh < 110 * scale:
        return
    import kittymux_psp
    import kittymux_switches
    from kittymux_place import clean
    windows = px._panes(tab)
    if not windows:
        return
    panes = [pane_info(w) for w in windows]
    index = next((i for i, w in enumerate(windows) if str(w.id) == row.speaker), 0)
    report = {}
    private = kittymux_switches.enabled("notify-private")
    if not private and row.speaker:
        rec = kittymux_psp.read_window(windows[index], time.monotonic())
        if rec and rec["state"] == ("blocked" if row.state == "waiting" else row.state):
            report = rec
    label = "Waiting for permission" if report.get("kind") == "permission" else LABEL.get(row.state, "")
    detail = "" if private else clean(report.get("msg") or row.message or row.meta)[:400]
    png, h = render(row, panes, panes[index][0], label, detail, pal, width, vh - 2 * GAP, scale, px._resources())
    _, top = above.position(vw, vh, width, h, (left, band.y0))
    state.layer = above.Preview(origin, png, (left, top, width, h), (cw, ch), vw)


def words(line, pal, scale, resources):
    """What a line at the foot of the compact bar says: (png, width, height) in device pixels."""
    import cairo
    import kittymux_barpx as bar
    from kittymux_paint import Painter
    from kittymux_theme import raised, blend

    rows = [(line.text, pal.text, bar.T_TITLE)] + ([(line.hint, pal.muted, bar.T_META)] if line.hint else [])
    measure = Painter(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)), scale, pal, resources)
    w = max(measure.text_w(text, size, family=bar.UI) for text, _, size in rows) + 2 * INSET
    h = len(rows) * LINE + 2 * bar.STEP
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, round(w * scale), round(h * scale))
    pt = Painter(cairo.Context(surface), scale, pal, resources)
    base = raised(pal)
    pt.fill_rrect(0, 0, w, h, RADIUS, base)
    pt.stroke_rrect(.5, .5, w - 1, h - 1, RADIUS, blend(pal.text, base, .18), width=1)
    for i, (text, ink, size) in enumerate(rows):
        pt.text(INSET, bar.STEP + (i + .5) * LINE, text, size, ink, family=bar.UI)
    return bar._png(surface), surface.get_width(), surface.get_height()


def render(row, panes, app, label, detail, pal, width, limit, scale, resources):
    import cairo
    import kittymux_agents as agents
    import kittymux_barpx as bar
    from kittymux_paint import Painter
    from kittymux_theme import raised, blend

    w = width / scale
    room = w - 2 * INSET
    measure = Painter(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)), scale, pal, resources)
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
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, h)
    pt = Painter(cairo.Context(surface), scale, pal, resources)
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
