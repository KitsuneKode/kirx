"""Whether an action may have the key it asks for. A key that is taken, or that nobody can vouch for, is refused with the reason in one sentence."""
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import subprocess

import kittymux_custom as menu
import kittymux_keymap as keys
from . import HOME_DIR
from .common import CFG, STATE
from .keys import conflicts_from_binds
from .sockets import _run

# Ctrl+C, D and Z stop, end and pause programs; H, I, J and M are Backspace, Tab and Enter to them.
NEVER = {"ctrl+" + letter: "programs in the pane need ctrl+" + letter for letter in "cdzhijm"}
NEVER |= {f"ctrl+alt+f{n}": f"ctrl+alt+f{n} switches Linux to another console" for n in range(1, 13)}
# kitty's own keys, asked from the kitty that is installed: [[modifiers, key, action]], 256 standing for kitty_mod.
_ASK = ("import json; from kitty.options.types import defaults as d; "
        "print(json.dumps([[k.trigger.mods, k.trigger.key, k.definition] for k in d.map if not k.trigger.is_native]))")
_BITS = ((1, "shift"), (2, "alt"), (4, "ctrl"), (8, "super"), (256, "kitty_mod"))
_F1 = 57364


def _chord(mods, key, mod):
    name = f"f{key - _F1 + 1}" if _F1 <= key < _F1 + 12 else chr(key) if 32 < key < 127 else ""
    words = [word for bit, word in _BITS if mods & bit]
    return keys.chord_key("+".join(words + [name]).replace("kitty_mod", mod)) if name else ""


def defaults(save=False):
    """{chord: what kitty does with it} for kitty's built-in shortcuts, or None when kitty does not say."""
    exe = shutil.which("kitty")
    if not exe:
        return None
    info = os.stat(exe)
    stamp, cache = [os.path.realpath(exe), info.st_mtime_ns, info.st_size], Path(STATE) / "kitty-keys.json"
    try:
        known = json.loads(menu.read(cache))
        rows = known["keys"] if known["kitty"] == stamp else None
    except (OSError, ValueError, KeyError, TypeError):
        rows = None
    try:
        if rows is None:
            p = subprocess.run([exe, "+runpy", _ASK], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
            rows = json.loads(p.stdout) if p.returncode == 0 else []
            if save and rows:
                from .action_files import atomic
                atomic(cache, json.dumps(dict(kitty=stamp, keys=rows)))
        mod = keys.setting(CFG, "kitty_mod").lower() or "ctrl+shift"
        # A config that says another kitty_mod still leaves the usual one to people's hands: both count.
        return {chord: str(what) for m in ("ctrl+shift", mod) for mods, key, what in rows if (chord := _chord(mods, key, m))} or None
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return None


def _hyprland(chords):
    """(the chords Hyprland has, whether it answered)."""
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return set(), True
    rc, data = _run(["hyprctl", "binds", "-j"])
    try:
        return set(conflicts_from_binds(json.loads(data), "\n".join(f"map {k} noop" for k in chords))) if rc == 0 else set(), rc == 0
    except (TypeError, ValueError, AttributeError):
        return set(), False


def problems(wanted, approved, save=False):
    """{name: (sentence, certain)} for the keys in `wanted` ({name: chord}) that may not be used. `approved`: the names whose key was already
    approved. Not `certain` means that something could not be asked, and then an approved key stays."""
    if not wanted:
        return {}
    templates = [Path(HOME_DIR) / name for name in ("kittymux-keys.conf.tpl", "kittymux-leader.conf.tpl", "kittymux.conf")]
    templates += [path for name in ("kittymux-leader.conf", "kittymux-keys.conf") if (path := Path(CFG) / name).is_file()]
    owners, unseen = keys.key_owners(CFG, templates)
    own = defaults(save)
    window_manager, answered = _hyprland(wanted.values())
    counts = Counter(keys.chord_key(k) for k in wanted.values())
    held = Counter(keys.chord_key(k) for name, k in wanted.items() if name in approved)
    found = {}
    for name, written in wanted.items():
        chord = keys.chord_key(written)
        if chord in NEVER:
            why = NEVER[chord]
        elif chord in owners:
            why = f"{written} is already used by {owners[chord]}"
        elif own and chord in own:
            why = f"{written} is kitty’s own key for {own[chord].split()[0].replace('_', ' ')}"
        elif counts[chord] > 1 and not (name in approved and held[chord] == 1):
            why = f"another action asks for {written} too"
        elif written in window_manager:
            why = f"{written} is already used by Hyprland"
        else:
            unsure = unseen or ("" if own else "kitty did not say which keys it uses itself") or ("" if answered else "Hyprland did not say which keys it uses")
            if unsure:
                found[name] = f"kirX cannot tell whether {written} is free: {unsure}", False
            continue
        found[name] = why + ", choose another key", True
    return found
