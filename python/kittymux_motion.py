"""Short movements after a click or an agent's news. One number with the start time goes to the shader, which does the easing.

kitty keeps four numbers for the space around the cells of the focused pane. They move nothing but its scrollbar and its progress bar, and
a custom shader can read them. So a movement is written there (the code is beside `Move` in kittymux-cards.slang): no new picture, no second
pass over the window, no texture. While something moves a timer asks kitty for frames. At the end the numbers go back and the timer is gone.

Only with pane cards (`cards`), and only for the mouse and for agents: a key, typing and a tab switch never wait for a movement."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

FOCUS, BAR, HOVER, LIGHT, OPEN, LAND, DROP = range(1, 8)
LASTS = {FOCUS: .120, OPEN: .140, LAND: .180, BAR: .160, DROP: .120, HOVER: .090, LIGHT: .184}      # seconds, as in the shaders
TICK = .005
HEAD_S = .016              # a card and a collapsed sidebar come with their first picture already under way, not empty
PRESS_S = 1.0               # a card that opens this long after the click was opened by it
ASK_S = 60.0                # how long the desktop's answer about reduced motion counts
MARK_S = 3.0                # news waits this long for the picture with its mark. The scanner looks at every pane within two seconds
PEAK, PEAK_PALE = 30, 18    # a light at its strongest, in hundredths of its colour. Dark text would drown in the one for a dark theme
LEFT, LEFT_PALE = 4, 3      # the surface a row had under the pointer, in white and in black (`bar` in kittymux-pxbar.slang)
# An agent's news: its mark in the row (kittymux_barpx.state_mark), and the colour of that mark.
NEWS = {"permission": ("waiting", "accent"), "question": ("waiting", "accent"), "limit": ("limited", "accent"), "done": ("done", "ok"),
        "error": ("error", "alert")}

# One entry for each window of the desktop, gone with the window. A reload of this file keeps it.
_RT = sys.modules.setdefault("_kittymux_motion_rt", SimpleNamespace(windows={}, timer=None, reduced=None, asked=None, job=None))


def _now() -> float:
    from kitty.fast_data_types import monotonic
    return monotonic()


def ease(age: float, lasts: float) -> float:
    """What is left of a movement, 1 to 0: `left` in the shaders."""
    return min(1.0, max(0.0, 1 - age / lasts)) ** 3


# ── when nothing may move ─────────────────────────────────────────────────────
def _portal() -> None:
    """Ask the desktop, without waiting for it."""
    gdbus = shutil.which("gdbus")
    if not gdbus or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        _RT.reduced = False
        return
    _RT.job = subprocess.Popen(
        [gdbus, "call", "--session", "--timeout", "2", "--dest", "org.freedesktop.portal.Desktop", "--object-path",
         "/org/freedesktop/portal/desktop", "--method", "org.freedesktop.portal.Settings.ReadAll",
         "['org.freedesktop.appearance', 'org.gnome.desktop.interface']"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, close_fds=True)


def says_reduced(answer: str) -> bool:
    return "'reduced-motion': <uint32 1>" in answer or "'enable-animations': <false>" in answer


def reduced() -> bool:
    """Whether colours may change but nothing may travel. Until the desktop has answered, nothing travels."""
    said = os.environ.get("REDUCE_MOTION", "").lower()
    if said:
        return said not in ("0", "false", "no", "off")
    try:
        job = _RT.job
        if job is not None and job.poll() is not None:
            _RT.job = None
            with job.stdout as out:
                _RT.reduced = says_reduced(out.read())
        if _RT.job is None and (_RT.asked is None or _now() - _RT.asked > ASK_S):
            _RT.asked = _now()
            _portal()
    except (OSError, ValueError):
        _RT.reduced = False
    return _RT.reduced is not False


def allowed(tm) -> bool:
    import kittymux_switches
    return getattr(tm, "_kirx_owner", None) is not None and kittymux_switches.enabled("motion")


def _pane(tm):
    """The focused pane, when its four numbers are ours to use: a card or a preview keeps something else there."""
    w = tm.active_window
    if w is None or w.destroyed or getattr(w, "_kirx_above", False):
        return None
    peek = (getattr(sys.modules.get("_kittymux_peek_rt"), "windows", None) or {}).get(tm.os_window_id)
    return None if peek is not None and peek.layer is not None else w


def free(w, whole: bool = True) -> bool:
    """Nothing is drawn from the numbers: the progress bar uses all four, the scrollbar all but the first."""
    return not w.progress.state.value and not (whole and w.screen.has_scrollbar(False))


# ── the numbers ───────────────────────────────────────────────────────────────
def stamp(at: float) -> int:
    return int(at * 1024) & 4095


def word(kind: int, at: float, number: int = 0) -> int:
    return 1 << 20 | kind << 16 | (number & 15) << 12 | stamp(at)


def rect_words(rect, strength: float) -> tuple[int, int, int]:
    """(top, right, bottom) for DROP and LAND: `plate` in the shader."""
    l, t, r, b = (min(4095, max(0, round(v))) for v in rect)
    return b, l | r >> 4 << 12, t | (r & 15) << 12 | round(15 * strength) << 16


def spaces(w, track) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) for set_window_render_data."""
    real = w.geometry.spaces
    first = word(track.kind, track.start, track.number)
    if track.words is None:
        return first, real.top, real.right, real.bottom
    top, right, bottom = track.words
    if top is None:
        return first, real.top, right, bottom
    header = getattr(w, "_kirx_header", None)
    extra = max(0, w.geometry.top - header[1]) if header and not w.show_title_bar else 0        # kitty adds the title's height
    return first, (1 << 19 | top) - extra, right, bottom


def _write(w, values) -> None:
    from kitty.fast_data_types import set_window_render_data
    g = w.geometry
    set_window_render_data(w.os_window_id, w.tab_id, w.id, w.screen, *g[:4], *values, *g.compensatory)


def _restore(track) -> None:
    w, track.window = track.window, None
    if w is not None and not w.destroyed:
        _write(w, w.geometry.spaces)


def _apply(tm, track) -> bool:
    """Write the movement where the focused pane is now. False: it has no place any more."""
    if track.layer is not None:
        if track.layer.overlay.destroyed:
            return False
        track.layer.paint()                       # asks `opening` for the first number
        return True
    w = _pane(tm)
    if w is None or not free(w, track.words is not None):
        return False
    if track.window is not w:
        _restore(track)
        track.window = w
    _write(w, spaces(w, track))
    return True


def _row(osw: int, y0: int, y1: int, colour: int, strength: int, pane: int = 0) -> tuple[int, int, int]:
    """(top, right, bottom) for HOVER and LIGHT: a row's first and last pixel, a colour and how much of it, in hundredths, and the sidebar's
    scale in 32nds above 1 for the row's round corners."""
    import kittymux_pxbar as px
    scale = px._S.windows[osw]["sig"][4]
    rgb = (colour >> 18 & 63) << 13 | (colour >> 9 & 127) << 6 | colour >> 2 & 63
    return rgb, y0 | pane << 12 | strength << 16, y1 | min(255, max(0, round((scale - 1) * 32))) << 12


def _pale(osw: int) -> bool:
    import kittymux_pxbar as px
    from kittymux_theme import luminance
    return luminance(px._S.windows[osw]["sig"][1].bg) >= .4


def _begin(tm, kind: int, number: int = 0, words=None, **more) -> bool:
    """A new movement takes the place of the one before."""
    from kitty.fast_data_types import mark_os_window_dirty, wakeup_main_loop
    import kittymux_timers
    state = _state(tm)
    old = state.track
    track = SimpleNamespace(kind=kind, start=_now(), number=number, words=words, window=old and old.window, layer=None)
    vars(track).update(more)
    if old is not None and old.layer is not None:
        state.track = None
        if not old.layer.overlay.destroyed:
            old.layer.paint()
    state.track = track
    if not _apply(tm, track):
        _end(tm)
        return False
    mark_os_window_dirty(tm.os_window_id)
    if _RT.timer is None:
        _RT.timer = kittymux_timers.add(__name__, "tick", TICK)
        wakeup_main_loop()
    return True


def _end(tm) -> None:
    from kitty.fast_data_types import mark_os_window_dirty
    state = _state(tm)
    track, state.track = state.track, None
    if track is None:
        return
    if track.layer is not None and not track.layer.overlay.destroyed:
        track.layer.paint()
    _restore(track)
    mark_os_window_dirty(tm.os_window_id)


def _state(tm):
    return _RT.windows.setdefault(tm.os_window_id, SimpleNamespace(track=None, row=None, pressed=0.0, bar=False, light=None, lit={}))


def tick(timer) -> None:
    from kitty.fast_data_types import get_boss, mark_os_window_dirty, remove_timer
    managers, busy = get_boss().os_window_map, False
    for osw in [osw for osw in _RT.windows if osw not in managers]:
        del _RT.windows[osw]
    for osw, state in _RT.windows.items():
        track, tm = state.track, managers[osw]
        if track is None:
            continue
        over = _now() - track.start >= LASTS[track.kind]
        held = track.kind == DROP and track.target is not None
        if held and track.settled:
            continue                                  # it stays for as long as the drag is over it, and asks for nothing
        if track.kind == DROP:
            track.words = _plate(track)
            track.settled = over
        if over and not held:
            _end(tm)
            _shine(tm)
            busy = busy or state.track is not None
            continue
        if _apply(tm, track):
            mark_os_window_dirty(osw)
            busy = True
        else:
            _end(tm)
    if not busy and timer == _RT.timer:
        _RT.timer = None
        remove_timer(timer)


def stop(osw: int) -> None:
    """Something else needs the numbers now."""
    from kitty.fast_data_types import get_boss
    state, tm = _RT.windows.get(osw), get_boss().os_window_map.get(osw)
    if state is not None and state.track is not None and tm is not None:
        _end(tm)


def typed(osw: int) -> None:
    """A key goes to the program: what moves is over, so its letter never waits behind a frame of ours. A pane in the hand stays."""
    state = _RT.windows.get(osw)
    if _RT.timer is not None and state is not None and state.track is not None and state.track.kind != DROP:
        stop(osw)
        state.light = None


def again(w) -> None:
    """kitty wrote a pane's own numbers (a layout): a movement there goes on."""
    state = _RT.windows.get(w.os_window_id)
    track = state and state.track
    if track is not None and track.window is w and not w.destroyed and free(w, track.words is not None):
        _write(w, spaces(w, track))


# ── what moves ────────────────────────────────────────────────────────────────
def _cards(osw: int) -> list:
    """(pane, its card) in the order the picture numbers them: from the left."""
    import kittymux_pxbar as px
    cards = (px._S.windows.get(osw) or {}).get("cards") or {}
    return sorted(((wid, c[0]) for wid, c in cards.items()), key=lambda p: p[1])


def _corner(tm) -> int:
    """The radius of a pane's corner, as the shader's `plate` reads it."""
    from kittymux_cards import frame
    return max(0, min(15, round(10 * frame(tm.os_window_id)[1]) - 10))


def focused(tm, before: int) -> None:
    """A click moved the focus here from the pane `before`."""
    try:
        w = tm.active_window
        if w is None or w.id == before or not allowed(tm):
            return
        panes = [wid for wid, _ in _cards(tm.os_window_id)]
        if before not in panes or w.id not in panes:
            return
        track, now = _state(tm).track, _now()
        lit = {before: 1.0}
        if track is not None and track.kind == FOCUS and track.to == before:          # in the middle: from where the lines are now
            k = ease(now - track.start, LASTS[FOCUS])
            lit = {p: k * v + (1 - k) * (p == before) for p, v in track.lit.items()}
            lit.setdefault(before, 1 - k)
        words = [0, 0]
        for i, wid in enumerate(panes):
            words[i >> 2] |= round(31 * lit.get(wid, 0)) << 5 * (i & 3)
        _begin(tm, FOCUS, words=(None, *words), to=w.id, lit=lit)
    except Exception:
        _log()


def pressed(tm) -> None:
    """A click that may open a card."""
    _state(tm).pressed = time.monotonic()


def opens(layer) -> None:
    """A card is complete for the first time. Only one that a click opened fades."""
    try:
        tab = layer.overlay.tabref()
        tm = tab.tab_manager_ref() if tab else None
        if tm is None:
            return
        state = _state(tm)
        at, state.pressed = state.pressed, 0.0
        if not at or time.monotonic() - at > PRESS_S or not layer.view[3] or not allowed(tm):
            return
        (x, y), (px, py) = layer.place, layer.pointer or layer.place
        corner = (px - x > layer.size[0] / 2) | (py - y < layer.size[1] / 2) << 1
        _begin(tm, OPEN, corner, layer=layer, start=_now() - HEAD_S)
    except Exception:
        _log()


def opening(layer) -> int:
    """The first number of a card: 1, the mark of every card (kittymux_above), or its fade."""
    state = _RT.windows.get(layer.overlay.os_window_id)
    track = state and state.track
    return word(OPEN, track.start, track.number) if track is not None and track.layer is layer else 1


def _half(card, quadrant: int):
    l, t, r, b = card
    x, y = (l + r) / 2, (t + b) / 2
    return {1: (l, t, x, b), 2: (x, t, r, b), 3: (l, t, r, y), 4: (l, y, r, b)}.get(quadrant, card)


def _drawn(track):
    """Where the plate is now, and how strong."""
    k = ease(_now() - track.start, LASTS[DROP])
    end = track.target or track.rect
    return [a * k + b * (1 - k) for a, b in zip(track.rect, end)], track.strength * k + (1 - k) * (track.target is not None)


def _plate(track):
    rect, strength = _drawn(track)
    return rect_words(rect, strength)


def dropping(tm, wid: int, quadrant: int) -> bool:
    """The pane that is dragged would land on this part of `wid` (0: nowhere). True: the plate says so, and kitty's own must not."""
    try:
        state = _RT.windows.get(tm.os_window_id)
        track = state and state.track
        if track is not None and track.kind != DROP:
            track = None
        target = _half(dict(_cards(tm.os_window_id))[wid], quadrant) if wid and getattr(tm, "_kirx_owner", None) else None
        if target is None and track is None:
            return False
        rect, strength = _drawn(track) if track else (target, 0.0)
        # "Motion" off still has the plate: where a pane lands is no decoration. It is just there at once.
        if not allowed(tm):
            if target is None:
                _end(tm)
                return False
            rect, strength = target, 1.0
        elif target is not None and (reduced() or strength < .2):
            rect = target                              # it comes up in its place, and travels only between two
        track = SimpleNamespace(rect=rect, strength=strength, target=target, start=_now())
        return _begin(tm, DROP, _corner(tm), _plate(track), rect=rect, strength=strength, target=target, settled=False)
    except Exception:
        _log()
        return False


def settle(tm) -> None:
    """The focused pane just got its place by a click or a drop: a plate over it that goes away."""
    try:
        w = tm.active_window
        if w is None or not allowed(tm):
            return
        header = getattr(w, "_kirx_header", None)
        if header:
            from kittymux_cards import card, frame, outer_box
            bounds, scale, _ = frame(tm.os_window_id)
            _begin(tm, LAND, _corner(tm), rect_words(card(outer_box(w.geometry), bounds, scale), 1))
    except Exception:
        _log()


def resized(tm) -> None:
    """A click made the sidebar wide or narrow. Its rows come up when the picture for the new width is there (`published`)."""
    if allowed(tm):
        _state(tm).bar = True


def published(tm) -> None:
    """A new picture of the sidebar is up: what waited for it starts."""
    state = _RT.windows.get(getattr(tm, "os_window_id", 0))
    if state is None:
        return
    for wid, (tab_id, mark) in list(state.lit.items()):
        if _mark(tm, tab_id) != mark:
            del state.lit[wid]                        # its mark is gone: the next one shines again
    if state.bar:
        state.bar = False
        if allowed(tm):
            _begin(tm, BAR, start=_now() - HEAD_S)
    _shine(tm)


def observes(tm) -> bool:
    """Whether the sidebar's rows need to hear where the pointer goes."""
    return allowed(tm)


def hover(osw: int, band) -> None:
    """The pointer is on another row of the sidebar, or on none. The row under it is lit by the shader in the same picture, at full
    strength. Only the surface of the one it left goes out slowly."""
    try:
        state = _RT.windows.get(osw)
        row = (band.tab_id, band.y0, band.y1) if band is not None and band.kind == "tab" else None
        if (state.row if state else None) == row:
            return
        from kitty.fast_data_types import get_boss
        tm = get_boss().os_window_map.get(osw)
        if tm is None:
            return
        state = _state(tm)
        before, state.row = state.row, row
        track = state.track
        if track is not None and track.kind != HOVER:
            return
        if before is not None and allowed(tm):
            white_or_black = (0, LEFT_PALE) if _pale(osw) else (0xFFFFFF, LEFT)
            _begin(tm, HOVER, 0, _row(osw, *before[1:], *white_or_black), old=before)
        elif track is not None and track.old == row:
            _end(tm)                                  # back on the one that was still going out
    except Exception:
        _log()


def news(window, kind: str, quiet) -> None:
    """An agent started to need you, finished or failed: one light on its row, and on its header when that is on screen. It starts in
    the picture that brings the mark, never before it, and once for each mark."""
    try:
        mark, tone = NEWS.get(kind, ("", ""))
        tab = getattr(window, "tabref", lambda: None)() if mark and not quiet else None
        tm = tab.tab_manager_ref() if tab else None
        if tm is None or not allowed(tm):
            return
        state = _state(tm)
        if state.lit.get(window.id) != (tab.id, mark) and (state.light is None or _now() - state.light[-1] > MARK_S):
            state.light = tab.id, window.id, mark, tone, _now()         # in a burst the first one shines
            _shine(tm)
    except Exception:
        _log()


def _mark(tm, tab_id: int) -> str:
    """The state that the row of a tab shows in the picture that is up now. '': none, or no such row in sight."""
    import kittymux_pxbar as px
    row = (px._S.windows.get(tm.os_window_id) or {}).get("rows", {}).get(tab_id)
    return row.state if row is not None and not row.muted and px.row_box(tm.os_window_id, tab_id) else ""


def _shine(tm) -> None:
    """The light that waits, if its mark is there and nothing else moves."""
    import kittymux_pxbar as px
    state = _state(tm)
    if state.light is None or state.track is not None and state.track.kind != HOVER:
        return
    tab_id, wid, mark, tone, since = state.light
    if _now() - since > MARK_S:
        state.light = None
    elif _mark(tm, tab_id) == mark:
        state.light, state.lit[wid] = None, (tab_id, mark)
        _, y0, _, y1 = px.row_box(tm.os_window_id, tab_id)
        pane = next((i for i, (w, _) in enumerate(_cards(tm.os_window_id), 1) if w == wid), 0)
        colour = getattr(px._S.windows[tm.os_window_id]["sig"][1], tone)
        _begin(tm, LIGHT, 0, _row(tm.os_window_id, y0, y1, colour, PEAK_PALE if _pale(tm.os_window_id) else PEAK, pane))


def _log() -> None:
    import traceback
    sys.stderr.write("kirx motion: " + traceback.format_exc())


# ── kitty's methods ───────────────────────────────────────────────────────────
def install() -> None:
    from kitty.boss import Boss
    from kitty.tabs import TabManager
    from kittymux_barsize import _hook

    def click(original):
        def switch(boss, wid):
            tm = boss.active_tab_manager
            before = tm.active_window.id if tm and tm.active_window else 0
            result = original(boss, wid)
            if tm:
                focused(tm, before)
            return result
        return switch

    def target(original):
        def over(tm, wid, quadrant=0, direction=None):
            result = original(tm, wid, quadrant, direction)
            held = tm.window_being_dropped
            if dropping(tm, held.window_id if held else 0, held.quadrant if held else 0):
                from kitty.fast_data_types import get_boss, set_window_drag_overlay
                w = get_boss().window_id_map.get(wid)
                if w is not None:
                    set_window_drag_overlay(tm.os_window_id, w.tab_id, wid, 0)
            return result
        return over

    def drop(original):
        def dropped(tm, x, y, wid):
            result = original(tm, x, y, wid)
            w = tm.active_window
            if w is not None and w.id == wid:
                settle(tm)
            return result
        return dropped

    _hook(Boss, "switch_focus_to_in_active_tab", click)
    _hook(TabManager, "_set_drag_target_window", target)
    _hook(TabManager, "on_window_drop", drop)
