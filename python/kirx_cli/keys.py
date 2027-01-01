import json
import os
import re
import sys

import kittymux_keymap

from . import HOME_DIR
from .common import CFG, OK, WARN, c
from .sockets import _run


_KEYNAMES = {"comma": ",", "period": ".", "slash": "/", "semicolon": ";", "space": "space",
             "enter": "return", "bracketleft": "[", "bracketright": "]", "backslash": "\\",
             "minus": "-", "equal": "="}
_MOD_MASK = 1 | 4 | 8 | 64   # shift ctrl alt super — ignore caps/numlock bits


_MOD_BITS = {"shift": 1, "ctrl": 4, "control": 4, "alt": 8, "super": 64, "cmd": 64}
_KEY_ALIASES = {"left": "left", "right": "right", "up": "up", "down": "down", "enter": "return", "grave_accent": "`"}


def chords_in_tpl(tpl_text: str) -> list[tuple[str, int, str]]:
    """Every global chord a kittymux key template binds: (as written, modifier mask, key). Chords inside a
    leader/other mode (`map --mode …`) are not global and are skipped."""
    out = []
    for line in tpl_text.splitlines():
        m = re.match(r"^map\s+((?:--(?!mode)\S+\s+\S+\s+)*)(\S+)\s", line)
        if not m or line.startswith("map --mode"):
            continue
        parts = m.group(2).lower().split("+")
        mask = 0
        for p in parts[:-1]:
            mask |= _MOD_BITS.get(p, 0)
        key = parts[-1]
        out.append((m.group(2), mask, _KEYNAMES.get(key, _KEY_ALIASES.get(key, key))))
    return out


def conflicts_from_binds(binds: list, tpl_text: str) -> list[str]:
    """kittymux chords (any modifiers) that the window manager binds with EXACTLY those modifiers — the WM gets
    the key first, so kitty never sees it (or both react). A super+ctrl+alt bind is a different chord."""
    taken = {(b.get("modmask", 0) & _MOD_MASK, str(b.get("key", "")).lower()) for b in binds
             if not b.get("submap") or _universal(b)}  # a submap's binds act only while it is entered, unless universal (`u`)
    return sorted({written for written, mask, key in chords_in_tpl(tpl_text) if (mask, key) in taken})


def _universal(bind: dict) -> bool:
    """A bind with Hyprland's `u` flag acts in every submap. hyprctl reports it as the string "true"/"false" (0.54+)."""
    v = bind.get("submap_universal")
    return v is True or (isinstance(v, str) and v.strip().lower() == "true")


# A kittymux chord the window manager may take, and a chord for the same job that reaches kitty anyway (kitty's own
# default, or a second kittymux key). doctor names it beside the conflict, so a taken key is not a dead job.
TWINS = {"ctrl+alt+e": "ctrl+shift+f7 (kitty's own: number the panes)", "ctrl+alt+shift+w": "ctrl+shift+q (close the tab)"}


def twin_hints(conflicts) -> list[str]:
    return [f"{c} → {TWINS[c]}" for c in conflicts if c in TWINS]


def _hypr_conflicts() -> list[str]:
    rc, out = _run(["hyprctl", "binds", "-j"])
    if rc != 0:
        return []
    try:
        binds = json.loads(out)
    except ValueError:
        return []
    tpl = os.path.join(HOME_DIR, "kittymux-keys.conf.tpl")
    return conflicts_from_binds(binds, open(tpl, encoding="utf-8").read())


def _key_clashes() -> list:
    """Chords both YOUR kitty config and kittymux's rendered keys file define with different actions. Never raises."""
    try:
        with open(os.path.join(CFG, "kittymux-keys.conf"), encoding="utf-8") as f:
            ours = f.read()
        return kittymux_keymap.conflicts(ours, kittymux_keymap.user_map_sources(CFG))
    except Exception:
        return []


def keys_cmd(argv: list[str]) -> int:
    """`kirx keys [conflicts]` — the chords your own kitty config and kirX both define. kitty reads kittymux-keys.conf AFTER your files and the
    last definition wins, so for each of these kittymux's action is the one in effect and yours is switched off. (Most are intended: kirX's scripts
    replace your older ones. Anything else: rebind ours in the template, or remove yours.)"""
    if argv and argv[0] not in ("conflicts",):
        print("usage: kirx keys [conflicts]", file=sys.stderr)
        return 2
    clashes = _key_clashes()
    if not clashes:
        print(f"{OK} no chord is defined by both your kitty config and kirX")
        return 0
    print(f"{WARN} {len(clashes)} chords are defined by both your kitty config and kirX — kirX's loads later, so ITS action is the one in effect:\n")
    short = lambda s: s if len(s) <= 96 else s[:95] + "…"        # noqa: E731
    for chord, source, yours, ours in clashes:
        print(f"  {c('1', chord)}")
        print(f"      yours ({source}): {short(yours)}")
        print(f"      ours:  {short(ours)}")
    return 0
