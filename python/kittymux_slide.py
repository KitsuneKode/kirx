"""A one-way read of a clipped title. No polling and no mouse capture."""
from __future__ import annotations

import ctypes as ct
import os
import sys
from types import SimpleNamespace

import kittymux_motion as motion
import kittymux_timers as timers
import kittymux_switches as switches

DWELL = .600
SPEED = 40  # device pixels per second


def offset(elapsed, overflow):
    return min(overflow, max(0, round((elapsed - DWELL) * SPEED)))


def cancel(tm):
    from kitty.fast_data_types import remove_timer
    slide = getattr(tm, "_kirx_slide", None)
    if slide:
        tm._kirx_slide = None
        if slide.timer is not None:
            remove_timer(slide.timer)
        return bool(slide.pixels)
    return False


def redraw(tm):
    # Reuse the current groups. No scan, process lookup or filesystem work
    # to reconstruct tab titles between adjacent pixels.
    import kittymux_pxbar as px
    state = px._S.windows.get(tm.os_window_id)
    if state:
        sig = state["sig"]
        px.publish(tm.os_window_id, sig[0], sig[1], sig[8])


def point(tm, x, y):
    from kitty.fast_data_types import get_boss, monotonic
    import kittymux_pxbar as px
    state = px._S.windows.get(tm.os_window_id, {})
    row = None
    if (0 <= x < state.get("right", 0) and y >= 0 and not get_boss().mouse_handler
            and not getattr(tm, "_kirx_drop", None)):
        row = next((key for lo, hi, key in state.get("clipped", ()) if lo <= y < hi), None)
    if getattr(getattr(tm, "_kirx_slide", None), "row", None) == row:
        return
    reset = cancel(tm)
    if reset:
        redraw(tm)
    if row and switches.enabled("motion") and not motion.reduced():
        tm._kirx_slide = SimpleNamespace(row=row, pixels=0, start=monotonic(),
                                         timer=timers.add(__name__, "tick", DWELL, False))


def tick(timer_id):
    from kitty.fast_data_types import get_boss, monotonic
    import kittymux_pxbar as px
    for tm in get_boss().os_window_map.values():
        slide = getattr(tm, "_kirx_slide", None)
        if not slide or slide.timer != timer_id:
            continue
        slide.timer = None  # one-shot, already removed by kitty
        state = px._S.windows.get(tm.os_window_id, {})
        if (get_boss().mouse_handler or motion.reduced()
                or not any(key == slide.row for _, _, key in state.get("clipped", ()))):
            if cancel(tm):
                redraw(tm)
            return
        distance = slide.row[-1]
        pixels = offset(monotonic() - slide.start, distance)
        if pixels != slide.pixels:
            slide.pixels = pixels
            redraw(tm)
        if pixels < distance and tm._kirx_slide is slide:
            slide.timer = timers.add(__name__, "tick", 1 / SPEED, False)
        return


def listen(tm, clipped):
    """Kitty filters idle tab-bar moves out of its Python callbacks. Chain
    its GLFW callbacks on this window only. Never redirect input, replace
    its handler on reload, or retain a native handle after window teardown.
    """
    from kitty.constants import version, is_wayland, glfw_path
    from kitty.fast_data_types import get_os_window_size, handle_for_window_id
    slide = getattr(tm, "_kirx_slide", None)
    if slide and not any(key == slide.row for _, _, key in clipped):
        cancel(tm)
    if not clipped or tuple(version)[:3] != (0, 51, 1) or not sys.platform.startswith("linux"):
        return
    osw = tm.os_window_id
    size = get_os_window_size(osw)
    if not size:
        return
    tm._kirx_ratio = (size["framebuffer_width"] / max(1, size["width"]),
                      size["framebuffer_height"] / max(1, size["height"]))
    if getattr(tm, "_kirx_listening", False):
        return
    # Only use the backend kitty already loaded. Kitty 0.51.1 returns
    # GLFWwindow* from handle_for_window_id. Both setters return the old
    # function pointer. PYFUNCTYPE keeps the GIL when invoking kitty.
    lib = ct.PyDLL(glfw_path("wayland" if is_wayland() else "x11"), mode=os.RTLD_NOLOAD)
    handle = handle_for_window_id(osw)
    if not handle:
        return
    move, enter = lib.glfwSetCursorPosCallback, lib.glfwSetCursorEnterCallback
    for setter in (move, enter):
        setter.argtypes = (ct.c_void_p, ct.c_void_p)
        setter.restype = ct.c_void_p
    position = ct.PYFUNCTYPE(None, ct.c_void_p, ct.c_double, ct.c_double)
    crossing = ct.PYFUNCTYPE(None, ct.c_void_p, ct.c_int)
    # Pin one pair for the lifetime of kitty, not a closure per window.
    # Resolve the manager on each event so closing a window frees its tabs.
    rt = sys.modules.setdefault("_kittymux_slide_rt", SimpleNamespace(windows={}))
    if not hasattr(rt, "moved"):
        @position
        def moved(window, x, y):
            rt.move(window, x, y)
            dispatch(rt, window, x, y)

        @crossing
        def crossed(window, inside):
            rt.enter(window, inside)
            if not inside:
                dispatch(rt, window, -1, -1)

        rt.moved, rt.crossed = moved, crossed

    old_move, old_enter = move(handle, rt.moved), enter(handle, rt.crossed)
    if not hasattr(rt, "original") and old_move and old_enter:
        rt.original = old_move, old_enter
        rt.move, rt.enter = position(old_move), crossing(old_enter)
    if (old_move, old_enter) != getattr(rt, "original", None):
        move(handle, old_move)
        enter(handle, old_enter)
        return
    from kitty.fast_data_types import get_boss
    rt.windows = {h: n for h, n in rt.windows.items() if n in get_boss().os_window_map}
    rt.windows[handle] = osw
    tm._kirx_listening = True


def dispatch(rt, window, x, y):
    from kitty.fast_data_types import get_boss
    tm = get_boss().os_window_map.get(rt.windows.get(window))
    if tm:
        sx, sy = tm._kirx_ratio
        point(tm, x * sx, y * sy)
