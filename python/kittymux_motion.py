"""Short colour transitions. Kitty schedules the frames, the atlas carries
the start values. No callback runs at the end or on intermediate frames.
"""
from __future__ import annotations

from functools import lru_cache
from kittymux_atlas import CardField as slot
import os
import sys
from types import SimpleNamespace

FOCUS = .120
PREVIEW = .080
PULSE = .200
OPEN_BUDGET = .100
AGENT_INK = {"permission": "accent", "question": "accent", "limit": "accent", "done": "ok", "error": "alert"}


@lru_cache(maxsize=1)
def desktop():
    # Looking up an absent schema with Gio.Settings.new aborts the process.
    try:
        from gi.repository import Gio
        source = Gio.SettingsSchemaSource.get_default()

        def read(name, key):
            schema = source and source.lookup("org.gnome.desktop." + name, True)
            if schema and schema.has_key(key):
                return Gio.Settings.new_full(schema, None, None)

        return read("interface", "enable-animations"), read("a11y.interface", "reduced-motion")
    except (ImportError, AttributeError, ValueError):
        return None, None


def portal():
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return False
    try:
        from gi.repository import Gio, GLib
        return _portal(Gio, GLib)
    except (ImportError, AttributeError, ValueError, RuntimeError):
        return False


def _portal(Gio, GLib):
    """Start the XDG request once, keep listening across config reloads.
    Only dispatch this private context, without blocking or adding a timer."""
    name = "_kittymux_motion_portal"
    state = sys.modules.get(name)
    if state is None:
        state = sys.modules[name] = SimpleNamespace(context=GLib.MainContext.new(), reduce=None)
        key = ("org.freedesktop.appearance", "reduced-motion")

        def changed(proxy, sender, signal, params):
            if signal == "SettingChanged":
                namespace, setting, value = params.unpack()
                if (namespace, setting) == key:
                    state.reduce = value == 1

        def result(proxy, response):
            try:
                value, = proxy.call_finish(response).unpack()
                state.reduce = value == 1
            except GLib.Error:
                state.reduce = False

        def connected(source, response):
            try:
                proxy = state.proxy = Gio.DBusProxy.new_for_bus_finish(response)
                proxy.connect("g-signal", changed)
                proxy.call("ReadOne", GLib.Variant("(ss)", key), Gio.DBusCallFlags.NO_AUTO_START, 400, None, result)
            except GLib.Error:
                state.reduce = False

        state.context.push_thread_default()
        try:
            flags = Gio.DBusProxyFlags.DO_NOT_AUTO_START | Gio.DBusProxyFlags.DO_NOT_LOAD_PROPERTIES
            Gio.DBusProxy.new_for_bus(Gio.BusType.SESSION, flags, None, "org.freedesktop.portal.Desktop",
                                      "/org/freedesktop/portal/desktop", "org.freedesktop.portal.Settings", None, connected)
        finally:
            state.context.pop_thread_default()

    state.context.push_thread_default()
    try:
        for _ in range(8):
            if not state.context.iteration(False):
                break
    finally:
        state.context.pop_thread_default()
    return state.reduce is not False  # while the desktop replies, skip decoration


def reduced():
    if os.environ.get("REDUCE_MOTION", "").lower() in ("1", "true", "yes", "on"):
        return True
    settings, a11y = desktop()
    return bool((settings and not settings.get_boolean("enable-animations"))
                or (a11y and a11y.get_enum("reduced-motion") == 1) or portal())


def allowed(kind, enabled, reduce):
    return enabled and (not reduce or kind in ("focus", "preview", "row"))


def enabled(tm, kind):
    import kittymux_switches
    return (getattr(tm, "_kirx_owner", None) is not None
            and allowed(kind, kittymux_switches.enabled("motion"), reduced()))


def fire(tm, kind):
    from kitty.fast_data_types import fire_custom_shader_event
    return fire_custom_shader_event("kirx-" + kind, tm.os_window_id)


def sample(track, now):
    start, duration, source, dest = track
    left = min(1., max(0., 1 - (now-start)/duration)) ** 3
    values = {key: v * left for key, v in source.items() if v * left > 0}
    if dest and left < 1:
        values[dest] = values.get(dest, 0) + 1 - left
    return values


def retarget(track, old, new, now, duration):
    if old == new:
        return None
    source = (sample(track, now) if track and track[3] == old
              else {old: 1} if old else {})
    if duration == PREVIEW:
        # Up to 40 fixed pane zones, but an arbitrary number of sidebar
        # rows. Bound the latter to the three strongest interrupted fills.
        rows = [k for k in source if isinstance(k[0], str)]
        for key in sorted(rows, key=source.get, reverse=True)[3:]:
            del source[key]
    return now, duration, source, new


def transition(tm, kind, old, new):
    """Called only for a mouse action. A tab or layout change invalidates it."""
    if old == new or not enabled(tm, kind):
        return
    from kitty.fast_data_types import monotonic
    import kittymux_pxbar as px
    cards = px._S.windows.get(tm.os_window_id, {}).get("cards", {})
    if not cards:
        return
    shape = tuple((wid, c[0]) for wid, c in cards.items())
    tracks = vars(tm).setdefault("_kirx_tracks", {})
    prior, track = tracks.get(kind, (None, None))
    duration = FOCUS if kind == "focus" else PREVIEW
    if fire(tm, kind):
        tracks[kind] = shape, retarget(track if prior == shape else None, old, new, monotonic(), duration)


def focus(tm, wid):
    if tm and tm.active_window and not getattr(tm.active_window, "_kirx_above", False):
        transition(tm, "focus", tm.active_window.id, wid)


def mouse(original):
    def switch(boss, wid):
        tab = boss.active_tab
        if tab:
            focus(tab.tab_manager_ref(), wid)
        return original(boss, wid)
    return switch


def zone(dest):
    if not dest or dest[0] == "none":
        return None
    return dest[1:3] if dest[0] == "pane" else dest


def preview(tm, dest):
    if dest is None:
        if getattr(tm, "_kirx_tracks", {}).pop("preview", None):
            fire(tm, "drop-end")
    else:
        transition(tm, "preview", zone(getattr(tm, "_kirx_drop", None)), zone(dest))


def intensity(age, initial):
    rise = 1 - (1-initial) * max(0., 1 - age/.045)**3
    return rise * min(1., max(0., (PULSE-age)/(PULSE-.045)))**3


def pulse(tm, target, kind="row", ink="fg"):
    if not enabled(tm, kind):
        return
    from kitty.fast_data_types import monotonic
    now = monotonic()
    previous = getattr(tm, "_kirx_pulse", None)
    # All rows still get their new marks. Only the first arrival in a burst
    # starts a clock, and a user action can always supersede it.
    if (ink != "fg" and previous and previous[-1] != "fg"
            and previous[0] == tm.active_tab.id and now - previous[1] < PULSE):
        return
    if fire(tm, kind):
        strength = 0.
        if previous and previous[0] == tm.active_tab.id and previous[2] == target:
            strength = intensity(now - previous[1], previous[3])
        tm._kirx_pulse = (tm.active_tab.id, now, target, strength, ink)
        tm.mark_tab_bar_dirty()


def agent(window, kind, origin, quiet):
    if origin != "agent" or kind not in AGENT_INK:
        return
    try:
        tab = window.tabref()
        tm = tab.tab_manager_ref()
        if tm and tm.active_tab is not tab and not quiet(window):
            pulse(tm, ("restore", window.id) if getattr(window, "_kirx_min", None) else ("tab", tab.id), ink=AGENT_INK[kind])
    except Exception:
        pass  # Never hold back an inbox event or notification.


def snapshot(tm, scene):
    """The published signature changes once per action. Never include 'now'."""
    panes = scene[2]
    shape = tuple((w, box) for w, box, *_ in sorted(panes, key=lambda p: p[1]))
    active = next((p[0] for p in panes if p[2]), None)
    tracks = getattr(tm, "_kirx_tracks", {})
    for kind, dest in (("focus", active), ("preview", zone(scene[8] if len(scene) > 8 else None))):
        if kind in tracks:
            prior, track = tracks[kind]
            if prior != shape or track[3] != dest:
                del tracks[kind]
    light = getattr(tm, "_kirx_pulse", None)
    if light and (len(light) != 5 or light[0] != tm.active_tab.id):
        light = tm._kirx_pulse = None
    return tracks.get("focus"), tracks.get("preview"), light


def sidebar(zone, hits, height, scale):
    if not zone or zone[0] not in ("tab", "before"):
        return 0, 0
    if zone == ("before", 0):
        from kittymux_panedrag import new_tab_area
        last, limit = new_tab_area(hits, height / scale, scale)
        y = last + 2 if last + 28 <= limit else last - 2
        return round(y*scale), round((y + (26 if y > last else 2))*scale)
    for h in hits:
        if h.kind == "tab" and h.tab_id == zone[1]:
            return h.y0, h.y1 if zone[0] == "tab" else h.y0 + round(2*scale)
    return 0, 0


def encode_drop(field, preview, panes):
    """Resolve the destination once instead of looking up a pane for every pixel."""
    if not preview:
        field(slot.DROP_BOUNDS + 2, 0)  # no positive x can be inside
        return
    l, t, r, b = panes[(preview >> 3) - 1][1]
    edge = preview & 7
    if edge == 1:
        r = round((l+r)/2)
    elif edge == 2:
        l = round((l+r)/2)
    elif edge == 3:
        b = round((t+b)/2)
    elif edge == 4:
        t = round((t+b)/2)
    for i, v in enumerate((l, t, r, b)):
        field(slot.DROP_BOUNDS + i, v)


def encode(field, motion, panes, bands, height, scale):
    """Three 12-bit fields give the same clock as KittyCustomShaderData,
    without losing fractional resolution in a long-lived kitty."""
    def clock(i, stamp):
        field(i, int(stamp) >> 12)
        field(i+1, int(stamp) & 4095)
        field(i+2, int(stamp % 1 * 4096))

    focus, preview, light = motion
    if focus:
        clock(slot.FOCUS_CLOCK, focus[1][0])
        for i, (wid, *_) in enumerate(panes):
            field(slot.FOCUS_WEIGHTS+i, round(focus[1][2].get(wid, 0)*4095))
    if preview:
        clock(slot.PREVIEW_CLOCK, preview[1][0])
        # If the pointer doubles back, resume the destination's current lift.
        field(slot.DROP_START, round(preview[1][2].get(preview[1][3], 0)*4095))
        offset = slot.OLD_BANDS
        for key, weight in preview[1][2].items():
            if isinstance(key[0], str):
                top, bottom = sidebar(key, bands, height, scale)
                field(offset, top)
                field(offset+1, bottom)
                field(offset+2, round(weight*4095))
                offset += 3
        for i in range(offset, slot.TARGET_TOP, 3):
            field(i+2, 0)
        top, bottom = sidebar(preview[1][3], bands, height, scale)
        field(slot.TARGET_TOP, top)
        field(slot.TARGET_BOTTOM, bottom)
    if light:
        _, stamp, (kind, ident), strength, _ = light
        field(slot.PULSE_STRENGTH, round(strength*4095))
        clock(slot.PULSE_CLOCK, stamp)
        field(slot.PULSE_TOP, 0)
        field(slot.PULSE_BOTTOM, 0)
        if kind == "land":
            return next((i for i, p in enumerate(panes, 1) if p[0] == ident), 0)
        else:
            for band in bands:
                if (band.kind, band.tab_id) == (kind, ident):
                    field(slot.PULSE_TOP, band.y0)
                    field(slot.PULSE_BOTTOM, band.y1)
                    break
    return 0


def prime(origin):
    from kitty.fast_data_types import monotonic
    tm = origin.tabref().tab_manager_ref()
    start = getattr(tm, "_kirx_input", None)
    if start is not None and monotonic()-start <= OPEN_BUDGET and enabled(tm, "open") and fire(tm, "prime"):
        ticket = tm._kirx_opening = (tm, tm.active_tab.id, start)
        return ticket


def opened(ticket):
    from kitty.fast_data_types import monotonic
    tm, tab, start = ticket
    if tm._kirx_opening is ticket:
        elapsed = monotonic()-start
        if .016 < elapsed <= OPEN_BUDGET and tm.active_tab and tm.active_tab.id == tab:
            fire(tm, "open")
        else:
            finish(ticket)


def finish(ticket):
    tm = ticket[0]
    if tm._kirx_opening is ticket:
        tm._kirx_opening = None
        fire(tm, "cancel")
