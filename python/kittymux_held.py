"""A held key counts once. kitty runs a mapped key again for every repeat of a held one, so a close key held for two thirds of a second used
to answer the question it had just asked. A kitten is not told which it was: this remembers it while kitty handles the key."""
from __future__ import annotations

import sys
import types

_RT = sys.modules.setdefault("_kittymux_held_rt", types.SimpleNamespace(repeat=False))


def held() -> bool:
    """Is the action running now one more repeat of a key that is still down? False for a click, a command or a first press."""
    return _RT.repeat


def wrap(original):
    from kitty.fast_data_types import GLFW_REPEAT

    def dispatch(mappings, ev):
        _RT.repeat = ev.action == GLFW_REPEAT
        try:
            return original(mappings, ev)
        finally:
            _RT.repeat = False
    return dispatch


def install() -> None:
    from kitty.keys import Mappings
    from kittymux_barsize import _hook
    _hook(Mappings, "dispatch_possible_special_key", wrap)
