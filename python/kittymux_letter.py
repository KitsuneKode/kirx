"""One frame for a typed letter instead of two.

kitty 0.51.1 draws a whole frame for every key that goes down as soon as a custom shader is on, also when nothing in it can
have changed (kitty/shaders.c, custom_shader_needs_render: any event is enough). That frame is drawn before the program had time
to answer, and the letter waits behind it: on a laptop's chip that is most of the wait. Nothing in a pipeline turns it off.

So the frame waits for the answer. A shell or an editor answers in about a millisecond; `settle` runs just before kitty draws and
looks for it, for 2 ms at most. kitty itself holds what came in for `input_delay` and does not draw a window with held input
(child-monitor.c, mark_os_windows_with_held_input), so nothing waits for that here. A program that answers slowly (an agent) is
asked twice and then left alone. All of kitty stands still while `settle` waits, the other windows too: keep it this short.
tests/smoke_frames.sh counts the frames; docs/upstream-kitty-frame-per-key.md is the repair in kitty itself.
"""
from __future__ import annotations

import sys
import time
import types

# Survives a config reload. key: (pane, what it showed) until the next frame; asked: the same with a deadline, when no answer was seen yet.
_S = sys.modules.setdefault("_kittymux_letter_rt", types.SimpleNamespace(on=False, key=None, asked=None, slow={}, card=None, card_missed=0))
ANSWER_S = 0.002        # a program that answers at all at once does it in this time
STEP_S = 0.0003
CARD_WAIT_S = 0.045     # a forked warm card finishes its first PNG in ~10-20 ms: hold the blank pre-card swap once
CARD_STEP_S = 0.0005
GIVE_UP = 2             # answers missed in a row before a pane is left alone
ASK_AGAIN = 25          # and then asked again at every so many keys: the slow program may have ended


def shown(boss, window_id: int):
    """What a letter changes in a pane: the cursor and its line, as a hash (no screen text is kept). None when the pane is gone."""
    window = boss.window_id_map.get(window_id)
    if window is None:
        return None
    cursor = window.screen.cursor
    return cursor.x, cursor.y, hash(str(window.screen.line(cursor.y)))


def waits(window_id: int) -> bool:
    """Is it worth waiting for this pane's answer? Counts the keys of a pane that is left alone."""
    missed = _S.slow.get(window_id, 0)
    if missed < GIVE_UP:
        return True
    _S.slow[window_id] = missed + 1
    return missed % ASK_AGAIN == 0


def judge(show, now: float) -> None:
    """Did the pane that was asked last answer in time? kitty hands out an answer `input_delay` after it came, so this is known a frame later."""
    if _S.asked is None:
        return
    window, before, deadline = _S.asked
    after = show(window)
    if after == before and now < deadline:
        return
    _S.asked = None
    if after is None or (after != before and now < deadline):
        _S.slow.pop(window, None)
    elif (missed := _S.slow.get(window, 0)) < GIVE_UP:
        if len(_S.slow) > 64:                           # panes that are gone
            _S.slow.clear()
        _S.slow[window] = missed + 1


def pressed(show, window_id: int, clock=time.monotonic) -> None:
    """A key goes to the program in this pane."""
    judge(show, clock())
    _S.key = window_id, show(window_id)


def settle(read, show, hold: float, clock=time.monotonic, sleep=time.sleep) -> None:
    """Before a frame: when a key caused it, let the answer come in. `read` takes in what every pane wrote, `hold` is input_delay."""
    judge(show, clock())
    key, _S.key = _S.key, None
    if key is None or not waits(key[0]):
        return
    window, before = key
    end = clock() + ANSWER_S
    while (now := show(window)) == before and clock() < end:            # other panes write too, and this one may close
        sleep(STEP_S)
        read()
    if now == before:
        _S.asked = window, before, end + hold + 2 * ANSWER_S
    else:
        _S.slow.pop(window, None)


def _waits_card() -> bool:
    """Stop holding for slow or dying card openings after GIVE_UP consecutive misses; probe again every ASK_AGAIN openings."""
    missed = getattr(_S, "card_missed", 0)
    if missed < GIVE_UP:
        return True
    _S.card_missed = missed + 1
    return missed % ASK_AGAIN == 0


def wait_card(overlay, clock=time.monotonic) -> None:
    """Hold one pre-card frame while a forked warm card sends its first PNG and size, so it lands on the first swap."""
    if _waits_card():
        _S.card = overlay, clock() + CARD_WAIT_S
    else:
        _S.card = None


def settle_card(read, clock=time.monotonic, sleep=time.sleep) -> None:
    """Wait at most CARD_WAIT_S once for a freshly forked warm card's Layer.frame."""
    pending, _S.card = getattr(_S, "card", None), None
    if pending is None:
        return
    overlay, deadline = pending
    while clock() < deadline:
        layer = getattr(overlay, "_kirx_layer", None)
        if getattr(overlay, "destroyed", True) or layer is None or not getattr(layer, "floats", True) or getattr(layer, "size", None) is not None:
            _S.card_missed = 0
            return
        read()
        layer = getattr(overlay, "_kirx_layer", None)
        if getattr(overlay, "destroyed", True) or layer is None or not getattr(layer, "floats", True) or getattr(layer, "size", None) is not None:
            _S.card_missed = 0
            return
        sleep(CARD_STEP_S)
    missed = getattr(_S, "card_missed", 0)
    if missed < GIVE_UP:
        _S.card_missed = missed + 1


def key_pressed(boss, event) -> None:
    """kittymux_rest.keyboard: kitty had no use for this key, the program gets it."""
    from kitty.fast_data_types import get_options, is_modifier_key
    window = boss.active_window
    if _S.on and window is not None and get_options().custom_shaders and not is_modifier_key(event.key):
        pressed(lambda w: shown(boss, w), window.id)


def install() -> bool:
    """With every load of tab_bar.py, whether there is a sidebar picture or not."""
    from kitty.boss import Boss
    from kitty.constants import version
    from kitty.fast_data_types import get_options
    from kittymux_barsize import _debug_exc, _hook
    import kittymux_kitty

    def before_drawing(original):
        def cache(boss, enable):
            try:
                if enable and getattr(_S, "card", None) is not None:
                    settle_card(boss.child_monitor.parse_input_once)
                if enable and (_S.key or _S.asked):
                    settle(boss.child_monitor.parse_input_once, lambda w: shown(boss, w), getattr(get_options(), "input_delay", 0) / 1000)
            except Exception:                           # typing works without this, a frame later
                _debug_exc()
            return original(boss, enable)
        return cache

    _S.on = (tuple(version) >= (0, 51, 1)
             and kittymux_kitty.accepts(Boss, "cache_process_data", None, True)
             and _hook(Boss, "cache_process_data", before_drawing))      # where this was measured first
    return _S.on
