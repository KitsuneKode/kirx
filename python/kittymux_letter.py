"""One frame for a typed letter instead of two.

kitty 0.51.1 draws a whole frame for every key that goes down as soon as a custom shader is on, also when nothing in it can
have changed (kitty/shaders.c, custom_shader_needs_render: any event is enough). That frame is drawn before the program had time
to answer, and the letter waits behind it: on a laptop's chip that is most of the wait. Nothing in a pipeline turns it off.

So the frame waits for the letter. A shell or an editor answers in about a millisecond; `settle` runs just before kitty draws,
reads what came in meanwhile, and the one frame shows it. A program that answers slowly (an agent) is asked a few times and then
left alone. tests/smoke_frames.sh counts the frames; docs/upstream-kitty-frame-per-key.md is the repair in kitty itself.
"""
from __future__ import annotations

import sys
import time
import types

_S = sys.modules.setdefault("_kittymux_letter_rt", types.SimpleNamespace(window=0, slow={}))      # survives a config reload
ANSWER_S = 0.002        # a program that answers at all at once does it in this time
STEP_S = 0.0003
GIVE_UP = 2             # answers missed in a row before a pane is left alone
ASK_AGAIN = 25          # and then asked again at every so many keys: the slow program may have ended


def pressed(window_id: int) -> None:
    """A key went to the program in this pane."""
    _S.window = window_id


def waits(window_id: int) -> bool:
    """Is it worth waiting for this pane's answer? Counts the keys of a pane that is left alone."""
    missed = _S.slow.get(window_id, 0)
    if missed < GIVE_UP:
        return True
    _S.slow[window_id] = missed + 1
    return missed % ASK_AGAIN == 0


def settle(read, hold: float, clock=time.monotonic, sleep=time.sleep) -> bool:
    """Read input until something was there, for `hold` (kitty's input_delay) and ANSWER_S at most. True when a letter is in."""
    window, _S.window = _S.window, 0
    if not window or not waits(window):
        return False
    end = clock() + hold + ANSWER_S
    while not read():
        if clock() >= end:
            if len(_S.slow) > 64:                       # panes that are gone
                _S.slow.clear()
            _S.slow[window] = missed + 1 if (missed := _S.slow.get(window, 0)) < GIVE_UP else missed
            return False
        sleep(STEP_S)
    _S.slow.pop(window, None)
    return True


def install() -> bool:
    from kitty.boss import Boss
    from kitty.constants import version
    from kitty.fast_data_types import get_options, is_modifier_key
    from kittymux_barsize import _hook

    if tuple(version) < (0, 51, 1):                     # where this was measured first
        return False

    def key(original):
        def dispatch(boss, ev):
            used = original(boss, ev)
            if not used and get_options().custom_shaders and not is_modifier_key(ev.key):
                window = boss.active_window
                pressed(window.id if window is not None else 0)
            return used
        return dispatch

    def before_drawing(original):
        def cache(boss, enable):
            if enable and _S.window:
                settle(boss.child_monitor.parse_input_once, get_options().input_delay / 1000)
            return original(boss, enable)
        return cache

    return _hook(Boss, "dispatch_possible_special_key", key) and _hook(Boss, "cache_process_data", before_drawing)
