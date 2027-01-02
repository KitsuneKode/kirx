"""Wake the scanner for local changes and skip redundant publication on steady screens."""
import sys
import time
import types

import kittymux_timers


IDLE_TRIM_S = 30.0
TRIM_LIMIT_S = 0.006
TRIM_SLOW_LIMIT = 2


def runtime():
    return types.SimpleNamespace(timer=None, callbacks=(), muted=None, trim_timer=None,
                                 trim_needed=False, trim_disabled=False, trim_slow=0, last_active=0.0, last_trim_ms=None, trim_count=0)


_RT = sys.modules.setdefault("_kittymux_rest_rt", runtime())


def note_activity(now: float | None = None) -> None:
    if getattr(_RT, "trim_needed", False) or getattr(_RT, "trim_timer", None) is not None:
        _RT.last_active = time.monotonic() if now is None else now


def _cancel_trim() -> None:
    timer = getattr(_RT, "trim_timer", None)
    _RT.trim_timer = None
    if timer is not None:
        try:
            from kitty.fast_data_types import remove_timer
            remove_timer(timer)
        except Exception:
            pass


def card_opened() -> None:
    _RT.last_active = time.monotonic()
    _cancel_trim()


def card_closed() -> None:
    """Arm one single-shot trim after the last card closes and kitty has been quiet for IDLE_TRIM_S."""
    if not sys.platform.startswith("linux") or getattr(_RT, "trim_disabled", False):
        return
    _RT.last_active = time.monotonic()
    _RT.trim_needed = True
    if getattr(_RT, "trim_timer", None) is None:
        _RT.trim_timer = kittymux_timers.add(__name__, "_idle_trim", IDLE_TRIM_S, False)


def _busy_now(boss) -> tuple[bool, bool]:
    """(anything moving, a card is open). Never trim while typing, dragging, resizing, working or showing a card."""
    open_card = any(getattr(w, "_kirx_above", False) or getattr(w, "_kirx_small", False) for w in getattr(boss, "all_windows", ()))
    if open_card:
        return True, True
    if _RT.timer is not None or getattr(boss, "mouse_handler", None) is not None or getattr(boss, "drag_resize_of_window", None):
        return True, False
    try:
        from kitty.fast_data_types import get_tab_being_dragged, get_window_being_dragged
        if get_tab_being_dragged()[1] or get_window_being_dragged()[1]:
            return True, False
    except Exception:
        pass
    start = sys.modules.get("_kittymux_start_rt")
    if start is not None and (getattr(start, "shaders", ()) or getattr(start, "timer", None) is not None):
        return True, False
    scan = sys.modules.get("kittymux_scan")
    if scan is not None and getattr(scan._RT, "interval", 0) == scan.SCAN_FAST:
        return True, False
    return False, False


def _idle_trim(timer_id) -> None:
    """At most one malloc_trim per idle period after a card closed, bounded to TRIM_LIMIT_S on kitty's main thread."""
    if timer_id is None or timer_id != getattr(_RT, "trim_timer", None):
        return
    _RT.trim_timer = None
    if not getattr(_RT, "trim_needed", False) or getattr(_RT, "trim_disabled", False):
        return
    try:
        from kitty.fast_data_types import get_boss
        boss = get_boss()
    except Exception:
        return
    if boss is None:
        return
    busy, open_card = _busy_now(boss)
    if busy:
        if not open_card:
            _RT.trim_timer = kittymux_timers.add(__name__, "_idle_trim", IDLE_TRIM_S, False)
        return
    quiet = time.monotonic() - getattr(_RT, "last_active", 0.0)
    if quiet < IDLE_TRIM_S:
        _RT.trim_timer = kittymux_timers.add(__name__, "_idle_trim", max(1.0, IDLE_TRIM_S - quiet), False)
        return
    _RT.trim_needed = False
    import ctypes
    try:
        trim = ctypes.CDLL(None).malloc_trim
        trim.argtypes = [ctypes.c_size_t]
        t0 = time.perf_counter()
        trim(0)
        dt = time.perf_counter() - t0
        _RT.last_trim_ms = round(dt * 1000, 3)
        _RT.trim_count = getattr(_RT, "trim_count", 0) + 1
        if dt > TRIM_LIMIT_S:
            _RT.trim_slow = getattr(_RT, "trim_slow", 0) + 1
            if _RT.trim_slow >= TRIM_SLOW_LIMIT:
                _RT.trim_disabled = True
        else:
            _RT.trim_slow = 0
    except (AttributeError, OSError):
        _RT.trim_disabled = True


def keyboard(original):
    from kitty.fast_data_types import GLFW_FKEY_ENTER, GLFW_FKEY_KP_ENTER

    def key(boss, event):
        note_activity()
        peek = sys.modules.get("kittymux_peek")
        try:
            if peek is not None:
                peek.cancel()               # a key puts the hover card away; one hook serves both (test_rewrap)
        except Exception:                   # and a damaged preview must never drop a key
            import kittymux_barsize
            kittymux_barsize._debug_exc()
        if event.key in (GLFW_FKEY_ENTER, GLFW_FKEY_KP_ENTER):
            wake()
        used = original(boss, event)
        if used:
            try:
                if boss is not None and boss.mappings.current_keyboard_mode_name == "leader":
                    import kittymux_warm
                    kittymux_warm.hint()
            except Exception:
                import kittymux_barsize
                kittymux_barsize._debug_exc()
        else:
            letter = sys.modules.get("kittymux_letter")
            try:
                if letter is not None:
                    letter.key_pressed(boss, event)     # the frame this key causes waits for its letter
            except Exception:
                import kittymux_barsize
                kittymux_barsize._debug_exc()
        return used
    return key


def wake(*_):
    note_activity()
    if _RT.timer is None:
        _RT.timer = kittymux_timers.add(__name__, "deliver", .16, False)


def cancel():
    _cancel_trim()
    timer, _RT.timer = _RT.timer, None
    if timer is not None:
        try:
            from kitty.fast_data_types import remove_timer
            remove_timer(timer)
        except Exception:
            pass


def remember(w):
    import kittymux_titles
    w._kirx_name = kittymux_titles.clean(w.title)


def title(boss, w, data):
    old = getattr(w, "_kirx_name", None)
    remember(w)
    if w._kirx_name != old:
        w._kirx_title_dirty = True
        wake()


def deliver(timer_id):
    if timer_id != _RT.timer:
        return
    _RT.timer = None
    import kittymux_scan
    kittymux_scan.scan_all()


def output(original):
    def notify(w):
        # Kitty calls once for unread output when a tab symbol is configured. Otherwise
        # disarm our opt-in after the first chunk so a stream doesn't call Python per line.
        unread = original(w)
        if not unread:
            if not getattr(w, "_kirx_tracking", False):
                return unread
            from kitty.fast_data_types import get_options
            w.screen.track_activity = bool(get_options().tab_activity_symbol)
            w._kirx_tracking = False
        # Splits share a tab. A scan may rearm every screen before the burst ends.
        import kittymux_scan as scan
        tab = w.tabref() or w
        now = time.monotonic()
        if now >= getattr(tab, "_kirx_output_due", 0):
            tab._kirx_output_due = now + (scan._RT.interval or scan.SCAN_IDLE)
            wake()
        return unread
    return notify


def track(w):
    if not hasattr(w, "__dict__"):
        return False
    if not hasattr(w, "_kirx_name"):
        remember(w)
    screen = getattr(w, "screen", None)
    if hasattr(screen, "track_activity") and not screen.track_activity:
        screen.track_activity = True
        w._kirx_tracking = True
    return vars(w).pop("_kirx_title_dirty", False)


def resized(boss, w, data):
    if not hasattr(w, "_kirx_name"):
        wake()                              # new pane, including one launched in the background


def install():
    """Watcher modules are cached forever. Replace our handlers in existing and future copies."""
    from kitty.fast_data_types import get_boss
    from kitty.window import Window, global_watchers
    from kitty.boss import Boss
    from kittymux_barsize import _hook
    handlers = (("on_title_change", title), ("on_cmd_startstop", wake), ("on_close", wake), ("on_resize", resized))
    gw = global_watchers()
    if _RT.callbacks == handlers and title in gw.on_title_change:
        return
    _hook(Window, "on_activity_since_last_focus", output)
    _hook(Boss, "dispatch_possible_special_key", keyboard)
    for ws in [gw, *(w.watchers for w in get_boss().all_windows)]:
        for name, old in _RT.callbacks:
            if old in getattr(ws, name):
                getattr(ws, name).remove(old)
        for name, fn in handlers:
            if fn not in getattr(ws, name):
                getattr(ws, name).append(fn)
    _RT.callbacks = handlers


def changed_mutes(muted):
    # Only the mutes for this PID. Watching the shared state directory would
    # turn peers' heartbeat writes into an endless wake-up loop.
    old, _RT.muted = _RT.muted, frozenset(muted)
    return old is not None and old != _RT.muted


def looking(boss):
    """Which tab and pane is the active one, everywhere. tabs.json says it too, and moving between two busy panes changes nothing else."""
    return [(getattr(tm.active_tab, "id", None), [getattr(t.active_window, "id", None) for t in tm])
            for tm in list(getattr(boss, "os_window_map", {}).values())]


def steady(boss, now):
    """A timer poll can stop at a confirmed, identical busy screen until the next heartbeat.

    Never skip an event, an expiry, or a mixed set of windows. A hash is kept only
    for positive working markers, not the contents of a screen. Read the live
    screen even here: erasing a line need not trigger kitty's activity callback.
    """
    import kittymux_scan as scan
    import kittymux_psp
    rt = scan._RT
    if (not rt.verdicts or now - rt.last_write >= scan.HEARTBEAT or _RT.timer is not None
            or getattr(rt, "pending_inbox", None) or getattr(rt, "prompt", None)
            or getattr(rt, "unread", None) or getattr(rt, "children", None)
            or getattr(rt, "changes", {}).get("procs") or getattr(rt, "journal", {}).get("dirty")
            or getattr(sys.modules.get("_kittymux_pxbar_rt"), "rex_snapshot", None)):
        return False
    try:
        windows = list(boss.all_windows)
        if len(windows) != len(rt.verdicts) or _RT.muted != scan._mutes() or scan._private():
            return False
        if looking(boss) != getattr(_RT, "active", None):
            return False
        panes = scan._panes()
        for w in windows:
            wid = str(w.id)
            verdict = rt.verdicts[wid]
            if (verdict["state"] != "working" or panes.get(wid, {}).get("status")
                    or not getattr(w, "_kirx_busy", None) or getattr(w, "_kirx_title_dirty", False)
                    or kittymux_psp.read_window(w, now) or scan.agent_of(w) != verdict["agent"]
                    or w._kirx_busy != (w.title, hash(scan._screen_text(w)))):
                return False
        for w in windows:
            rt.book[str(w.id)]["marker_ts"] = now  # the repaint grace starts at the latest positive observation
        return True
    except Exception:
        return False                            # use the normal scan when any evidence is missing
