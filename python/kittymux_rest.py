"""Wake the scanner for local changes. Return spare glibc pages only between bursts of work."""
import ctypes as ct
import os
import sys
import time
import types

import kittymux_timers

QUIET = 1.0
RECHECK = 300
MIN_FREE = 8 << 20
MIN_GROWTH = 4 << 20


def runtime():
    return types.SimpleNamespace(timer=None, callbacks=(), pending=True, check=0, sample=None, since=0,
                                 resident=0, worker=None, count=0, cpu_ms=0, io=None, supported=sys.platform.startswith("linux"),
                                 last_key=0, muted=None)


_RT = sys.modules.setdefault("_kittymux_rest_rt", runtime())


def request():
    _RT.pending = True
    _RT.sample = None


def activity():
    """The PTY I/O thread's byte counters include keys with echo off and output in hidden tabs.
    No screen content. Reading our own counters on the UI thread cannot change them."""
    if _RT.io is None:
        for tid in os.listdir("/proc/self/task"):
            path = f"/proc/self/task/{tid}"
            try:
                with open(path + "/comm") as f:
                    if f.read().strip() == "KittyChildMon":
                        _RT.io = path + "/io"
                        break
            except OSError:
                continue
    if _RT.io:
        with open(_RT.io, "rb") as f:
            return f.readline(), f.readline()
    return None


def keyboard(original):
    from kitty.fast_data_types import GLFW_FKEY_ENTER, GLFW_FKEY_KP_ENTER

    def key(boss, event):
        _RT.last_key = time.monotonic()
        if event.key in (GLFW_FKEY_ENTER, GLFW_FKEY_KP_ENTER):
            wake()
        return original(boss, event)
    return key


def blocked(boss):
    from kitty.fast_data_types import get_tab_being_dragged, get_window_being_dragged
    start = sys.modules.get("_kittymux_start_rt")
    bar = sys.modules.get("_kittymux_barsize_rt")
    if (time.monotonic() - _RT.last_key < QUIET or (start and (not start.pictures or start.timer is not None)) or getattr(bar, "drag", None)
            or boss.mouse_handler or boss.drag_resize_of_window or get_tab_being_dragged()[1] or get_window_being_dragged()[1]):
        return True
    return any(getattr(w, "overlay_parent", None) or getattr(getattr(w, "scroll_animation", None), "timer", None)
               for w in boss.all_windows)


class Heap(ct.Structure):
    _fields_ = [(name, ct.c_size_t) for name in
                "arena ordblks smblks hblks hblkhd usmblks fsmblks uordblks fordblks keepcost".split()]


def resident():
    with open("/proc/self/statm") as f:
        return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")


def worth(free, rss):
    # madvise returns pages without taking the holes off glibc's free lists.
    return free >= MIN_FREE and (not _RT.resident or rss - _RT.resident >= MIN_GROWTH)


def release(sample):
    try:
        libc = ct.CDLL(None)
        libc.gnu_get_libc_version.restype = ct.c_char_p
        if not libc.gnu_get_libc_version():
            return
        libc.mallinfo2.restype = Heap
        trim = libc.malloc_trim
        trim.argtypes = [ct.c_size_t]
        if not worth(libc.mallinfo2().fordblks, resident()):
            return
        if sample != activity() or time.monotonic() - _RT.last_key < QUIET:
            request()
            return
        # The UI can hold the GIL until its next tick. Wall time around the
        # ctypes call would include the wait to get back into Python.
        start = time.thread_time_ns()
        trim(0)                         # CDLL releases the GIL. Never run this on kitty's UI thread.
        _RT.cpu_ms = (time.thread_time_ns() - start) / 1e6
        _RT.count += 1
        _RT.resident = resident()
    except (AttributeError, OSError, ValueError):
        _RT.supported = False


def launch(sample):
    import threading
    if _RT.worker is not None and _RT.worker.is_alive():
        request()
        return
    _RT.worker = threading.Thread(target=release, args=(sample,), daemon=True)
    _RT.worker.start()


def maintain(boss, now):
    """Piggyback on scans. A busy terminal can defer this indefinitely, without an extra timer."""
    if not _RT.supported or (not _RT.pending and now < _RT.check):
        return
    try:
        if blocked(boss):
            _RT.sample = None
            return
        sample = activity()
        if sample is None:
            _RT.supported = False
        elif sample != _RT.sample:
            _RT.sample, _RT.since = sample, now
        elif now - _RT.since >= QUIET:
            _RT.pending, _RT.check, _RT.sample = False, now + RECHECK, None
            launch(sample)
    except (OSError, AttributeError, ValueError, RuntimeError, ImportError):
        _RT.supported = False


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


def close(boss, w, data):
    if getattr(w, "_kirx_above", False) or (getattr(w, "user_vars", None) or {}).get("kittymux_modal"):
        request()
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
        if unread:
            wake()
        elif getattr(w, "_kirx_tracking", False):
            from kitty.fast_data_types import get_options
            w.screen.track_activity = bool(get_options().tab_activity_symbol)
            w._kirx_tracking = False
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
    handlers = (("on_title_change", title), ("on_cmd_startstop", wake), ("on_close", close), ("on_resize", resized))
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
        maintain(boss, now)
        return True
    except Exception:
        return False                            # use the normal scan when any evidence is missing
