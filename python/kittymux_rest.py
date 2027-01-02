"""Wake the scanner for local changes and skip redundant publication on steady screens."""
import sys
import time
import types

import kittymux_timers


def runtime():
    return types.SimpleNamespace(timer=None, callbacks=(), muted=None)


_RT = sys.modules.setdefault("_kittymux_rest_rt", runtime())


def keyboard(original):
    from kitty.fast_data_types import GLFW_FKEY_ENTER, GLFW_FKEY_KP_ENTER

    def key(boss, event):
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
    if _RT.timer is None:
        _RT.timer = kittymux_timers.add(__name__, "deliver", .16, False)


def cancel():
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
