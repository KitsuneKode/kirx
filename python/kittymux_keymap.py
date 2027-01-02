# kittymux keymap — reading YOUR shortcuts, never writing them.
#
# kittymux ships key bindings, and you have your own: kitty maps in kitty.conf and the files it includes (kitty-scrollback in nvim, quick config
# edits …), Hyprland binds for terminals and scratchpads. They must coexist: the keymap overlay lists them next to ours, and `kittymux doctor` says
# when a chord is defined twice (kitty loads kittymux-keys.conf after your files, so for a clash OURS silently wins — which is how a shortcut of yours
# can stop working without a word).
#
# Pure Python, no kitty imports. Every reader is tolerant: nonsense in a config never raises.

import os
import re

import kittymux_files
import kittymux_confread

_MODS = (("super", "super"), ("cmd", "super"), ("ctrl", "ctrl"), ("control", "ctrl"), ("alt", "alt"), ("opt", "alt"), ("option", "alt"), ("shift", "shift"),
         ("⌘", "super"), ("⌃", "ctrl"), ("⌥", "alt"), ("⇧", "shift"))
_MOD_ORDER = {"super": 0, "ctrl": 1, "alt": 2, "shift": 3}
_MOD_NAME = dict(_MODS)
_KEY_WORDS = {"slash": "/", "comma": ",", "period": ".", "semicolon": ";", "backslash": "\\", "bracketleft": "[", "bracketright": "]",
              "grave_accent": "`", "equal": "=", "minus": "-"}
_MOUSE_BUTTON = {"left": "left-click", "right": "right-click", "middle": "middle-click"}
_MANAGED = {"kirx-actions.conf", "kittymux.conf", "kittymux-keys.conf", "kittymux-leader.conf", "include-tab-edge.conf", "include-tab-bar.conf"}
CONFIG_BYTES = 1024 * 1024                                             # a whole kitty config, includes and all: far above any real one
CONFIG_FILES = 256
_MAP_OPTION = re.compile(r"""--([a-z-]+)(?:=|\s+)("[^"]*"|'[^']*'|\S+)\s+""")
_DECORATION = re.compile(r"^[=\-_*~#\s]*$")
_KEY_COMMENT = re.compile(r"^((?:[A-Za-z0-9_]+\+)+[^\s+—–]+|[A-Za-z0-9_]+\+\+)\s*[—–]\s*(.+)$|^((?:[A-Za-z0-9_]+\+)+[^\s+—–]+)\s+-\s+(.+)$")
_HYPR_MODS = ((64, "super"), (4, "ctrl"), (8, "alt"), (1, "shift"))
_HYPR_RELEVANT = re.compile(r"terminal|kitty|scratch|special|dropdown|--class|pypr|ghostty|\bfoot\b|alacritty|wezterm|float-term|drop-term", re.I)
_HYPR_CATEGORY = re.compile(r"^\[[^\]]*\]\s*")                         # HyDE writes "[Launcher|Apps] terminal emulator"


def chord_key(chord: str) -> str:
    """One spelling per chord, for comparing: modifier ORDER, case and `slash` vs `/` do not matter. A sequence keeps every step."""
    c = chord.strip().lower()
    steps = c.split(">")
    if len(steps) > 1 and all(steps):
        return ">".join(chord_key(step) for step in steps)
    key = "+" if c.endswith("++") else c.rsplit("+", 1)[-1]
    head = c[:-2] if c.endswith("++") else (c.rpartition("+")[0])
    mods = sorted({_MOD_NAME[m] for m in head.split("+") if m in _MOD_NAME}, key=_MOD_ORDER.get)
    return "+".join(mods + [_KEY_WORDS.get(key, key)])


def _map_options(rest: str) -> tuple[dict[str, str], str]:
    """({option: value}, what follows them) of a `map` line. A quoted value is one value, spaces and all."""
    options, rest = {}, rest.strip() + " "
    while m := _MAP_OPTION.match(rest):
        options[m[1]], rest = m[2].strip("\"'"), rest[m.end():]
    return options, rest.strip()


def _collapse(action: str) -> str:
    return " ".join(action.split())


def _kitty_mod(lines: list[str], default: str = "ctrl+shift") -> str:
    out = default
    for line in lines:
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "kitty_mod":
            out = parts[1].lower()
    return out


def _parse(lines: list[str], kitty_mod: str) -> list[tuple[str, str, str, str]]:
    """(key as written, description, action, condition) for every map / mouse_map, last definition of a key winning, in order of first appearance.
    `condition` is the `--when-focus-on` text of a conditional map ("" for a plain one): it only applies while that window has focus, so it is
    kept apart from the plain map of the same chord."""
    commented: dict[str, str] = {}
    for raw in lines:
        line = raw.strip()
        if line.startswith("#"):
            m = _KEY_COMMENT.match(line.lstrip("#").strip())
            if m:
                key, desc = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
                commented[chord_key(key)] = desc.strip()
    rows: dict[str, tuple[str, str, str, str]] = {}
    comment = ""
    for raw in lines:
        line = raw.strip()
        if line.startswith("#"):
            text = line.lstrip("#").strip()
            if not text or _DECORATION.match(text):
                comment = ""                                          # a rule or a section banner describes nothing below it
            elif _KEY_COMMENT.match(text):
                pass                                                  # `# key — description`: attached to ITS key, not to the next line
            else:
                comment = text
            continue
        parts = line.split()
        if not parts:
            comment = ""
            continue
        key = action = cond = ""
        if parts[0] == "map":
            options, rest = _map_options(line[3:])
            cond = options.get("when-focus-on", "")
            args = rest.split()
            if len(args) >= 2:
                key, action = args[0], " ".join(args[1:])
        elif parts[0] == "mouse_map" and len(parts) >= 4:
            mods, _, button = parts[1].rpartition("+")
            key = (mods + "+" if mods else "") + _MOUSE_BUTTON.get(button.lower(), button)
            if parts[2] != "press":
                key += f" ({parts[2]})"
            action = " ".join(parts[4:])
        if key:
            key = key.lower().replace("kitty_mod", kitty_mod)
            ck = chord_key(key)
            desc = commented.get(ck) or comment or (action if len(action) <= 70 else action[:69] + "…")
            rows[ck + ("@" + cond if cond else "")] = (key, desc, action, cond)
        comment = ""
    return list(rows.values())


def _read_config(cfg_dir: str, conf: str | None = None, *, ours: bool = False) -> tuple[list[tuple[str, list[str]]], bool]:
    """([(file name, its own lines)], whether all of it was read), in kitty's reading order: kitty.conf and everything it includes. The files
    kittymux wrote are left out unless `ours`. Missing files and include cycles are skipped; the whole read stops at CONFIG_BYTES."""
    conf = conf or os.path.join(cfg_dir, "kitty.conf")
    seen: set[str] = set()
    out: list[tuple[str, list[str]]] = []
    left, whole = CONFIG_BYTES, True

    def visit(path: str) -> None:
        nonlocal left, whole
        path = os.path.abspath(os.path.expanduser(path))             # a relative include is relative to the path as written, not to a link's target
        real = os.path.realpath(path)
        if real in seen or not os.path.isfile(real):
            return
        if len(seen) >= CONFIG_FILES:
            whole = False
            return
        seen.add(real)
        base = os.path.basename(real)
        if not ours and base in _MANAGED:
            return
        text = kittymux_files.read_text(real, left)
        if text is None:
            whole = False
            return
        left -= len(text.encode("utf-8", "replace"))
        left = max(0, left)
        lines = re.sub(r"\r?\n[ \t]*\\", "", text).splitlines()       # a line that starts with a backslash continues the one before
        mine: list[str] = []
        out.append((base, mine))
        for line in lines:
            parts = line.strip().split(None, 1)
            if len(parts) == 2 and parts[0] in ("include", "globinclude"):
                target = os.path.expanduser(os.path.expandvars(parts[1].strip()))
                if not os.path.isabs(target):
                    target = os.path.join(os.path.dirname(path), target)
                if parts[0] == "include":
                    visit(target)
                else:
                    try:
                        hits = kittymux_confread.bounded_glob(target)
                    except kittymux_confread.TooBig:
                        hits, whole = [], False
                    for hit in hits:
                        visit(hit)
                out.append((base, mine := []))                       # what follows the include is read after it
            else:
                mine.append(line)

    try:
        visit(conf)
    except Exception:
        return [], False
    return [(name, lines) for name, lines in out if lines], whole


def _segments(cfg_dir: str, conf: str | None) -> list[tuple[str, list[str]]]:
    """YOUR part of the config: see _read_config."""
    return _read_config(cfg_dir, conf)[0]


def setting(cfg_dir: str, name: str) -> str:
    """The value kitty uses for a plain option (the last one wins), or "" when it is not set or the config is too big to read."""
    segs, whole = _read_config(cfg_dir, ours=True)
    found = [parts[1].strip() for _n, lines in segs for line in lines if len(parts := line.split(None, 1)) == 2 and parts[0] == name]
    return found[-1] if found and whole else ""


def _global_maps(lines: list[str]) -> list[tuple[str, str]]:
    """(chord, action) for every shortcut that works everywhere, as kitty resolves them: read in order, the last definition of a chord wins, a
    mode's own keys and conditional ones are left out, and `kitty_mod` is the final value for all of them."""
    mod = _kitty_mod(lines)
    found: dict[str, tuple[str, str]] = {}
    for line in lines:
        head, rest = (line.split(None, 1) + ["", ""])[:2]
        rest = rest.strip()
        if head == "clear_all_shortcuts" and rest.lower() in ("y", "yes", "true"):
            found.clear()
        if head != "map":
            continue
        options, rest = _map_options(rest)
        key, action = (rest.split(None, 1) + ["", ""])[:2]
        if not key or options.get("mode") or options.get("when-focus-on"):
            continue
        key = key.strip(">").lower().replace("kitty_mod", mod)
        ck = chord_key(key)
        # Where one is the start of the other (`ctrl+x` and `ctrl+x>a`), kitty runs only what was defined last.
        for old in [o for o in found if f"{o}>".startswith(f"{ck}>") or f"{ck}>".startswith(f"{o}>")]:
            del found[old]
        found[ck] = (key, "" if options.get("new-mode") else action.strip())
    return list(found.values())


def effective_maps(cfg_dir: str) -> list[tuple[str, str]] | None:
    """Every global (chord, action) in kitty.conf and its includes, ours and yours; None when there is no config, or it is too big to read whole."""
    segs, whole = _read_config(cfg_dir, ours=True)
    if not whole or not segs:
        return None
    return _global_maps([line for _n, lines in segs for line in lines])


def maps_in(path: str) -> list[tuple[str, str]]:
    """The same, for one file on its own."""
    return _global_maps((kittymux_files.read_text(os.path.realpath(path), CONFIG_BYTES) or "").splitlines())


# These extra defaults yield to personal shortcuts even when installed after them.
_OPTIONAL = {"ctrl+shift+p", "ctrl+shift+f", "ctrl+,", "ctrl+shift+n", "ctrl+shift+d"}


def _generated(lines) -> bool:
    """Whether a program or the environment adds to the config: that cannot be read here, so it may hold any key. Our own generator, which
    install.sh adds, holds none."""
    return any(line.split(None, 1)[:1] in (["envinclude"], ["geninclude"]) and not line.rstrip().endswith("/python/kittymux_layout.py")
               for line in lines)


def respect_user_shortcuts(template: str, cfg_dir: str) -> str:
    """Omit both the default and its focus-specific maps for a user-owned key or sequence prefix."""
    segments, whole = _read_config(cfg_dir)
    lines = [line for _, group in segments for line in group]
    mod = _kitty_mod(lines)

    def first_key(line):
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[0] == "map":
            options, rest = _map_options(parts[1])
            if rest and not options.get("mode"):
                return chord_key(rest.split()[0].lower().replace("kitty_mod", mod)).partition(">")[0]
        return ""

    taken = _OPTIONAL if not whole or _generated(lines) else _OPTIONAL.intersection(map(first_key, lines))
    return "".join(line for line in template.splitlines(keepends=True) if first_key(line) not in taken)


def user_map_sources(cfg_dir: str, conf: str | None = None) -> dict[str, tuple[str, str]]:
    """chord_key → (the file of yours that defines it, its action); the last definition wins, as in kitty."""
    segs = _segments(cfg_dir, conf)
    mod = _kitty_mod([line for _n, ls in segs for line in ls])
    src: dict[str, tuple[str, str]] = {}
    for name, lines in segs:
        for key, _desc, action, cond in _parse(lines, mod):
            if not cond:
                src[chord_key(key)] = (name, action)
    return src


def key_owners(cfg_dir: str, templates) -> tuple[dict[str, str], str]:
    """({chord: "your kitty config" or "kirX"}, why that may not be all of them or ""): every key an optional shortcut must leave alone. A
    conditional map, a mode's key, the first step of a sequence and a bare `map KEY` all count."""
    segments, whole = _read_config(cfg_dir)
    yours = [line for _, group in segments for line in group]
    unseen = "" if whole else "your kitty config could not be read"
    if _generated(yours):
        unseen = "part of your kitty config comes from geninclude or envinclude, which kirX cannot read"
    ours = []
    for path in templates:
        text = kittymux_files.read_text(path, CONFIG_BYTES)
        if text is None:
            unseen = unseen or f"{path} could not be read"
        ours += (text or "").splitlines()
    owners, mod = {}, _kitty_mod(ours + yours)
    for who, lines in (("kirX", ours), ("your kitty config", yours)):
        for line in lines:
            head, rest = (line.split(None, 1) + ["", ""])[:2]
            if head != "map":
                continue
            key = (_map_options(rest)[1].split() or [""])[0].strip(">").lower().replace("kitty_mod", mod)
            if key.startswith("--"):
                unseen = unseen or "a map line in your kitty config could not be read"
            elif key:
                owners[chord_key(key).partition(">")[0]] = who
    return owners, unseen


def user_kitty_maps(cfg_dir: str, conf: str | None = None) -> list[tuple[str, str]]:
    """(key, description) for the maps in YOUR kitty config (kitty.conf and its includes, kittymux's own files excluded)."""
    segs = _segments(cfg_dir, conf)
    mod = _kitty_mod([line for _n, ls in segs for line in ls])
    rows: dict[str, tuple[str, str]] = {}
    for _name, lines in segs:
        for key, desc, _action, cond in _parse(lines, mod):
            if not cond:
                rows[chord_key(key)] = (key, desc)
    return list(rows.values())


def conflicts(ours: str, user: dict) -> list[tuple[str, str, str, str]]:
    """(chord, your file, your action, our action) for every chord both define with a DIFFERENT action. `ours` is the text of kittymux-keys.conf
    (or the template); `user` is user_map_sources(). Our file is read later by kitty, so for these ours is the one in effect."""
    lines = ours.splitlines()
    out = []
    for key, _desc, action, cond in _parse(lines, _kitty_mod(lines)):
        hit = None if cond else user.get(chord_key(key))
        if hit and _collapse(hit[1]) != _collapse(action):
            out.append((key, hit[0], hit[1], action))
    return out


def hypr_rows(binds) -> list[tuple[str, str]]:
    """(chord, description) for the Hyprland binds (`hyprctl binds -j`) that open terminals or scratchpads. Never raises."""
    out: list[tuple[str, str]] = []
    for b in binds if isinstance(binds, list) else []:
        try:
            if not isinstance(b, dict):
                continue
            key = str(b.get("key", "")).strip()
            if not key:
                continue
            mask = int(b.get("modmask", 0))
            desc = _HYPR_CATEGORY.sub("", str(b.get("description") or "").strip())
            dispatcher, arg = str(b.get("dispatcher") or ""), str(b.get("arg") or "")
            if not _HYPR_RELEVANT.search(" ".join((desc, dispatcher, arg))):
                continue
            chord = "+".join([name for bit, name in _HYPR_MODS if mask & bit] + [key.lower()])
            out.append((chord, desc or f"{dispatcher} {arg}".strip()))
        except (TypeError, ValueError):
            continue
    return out


def yours_groups(kitty_rows: list, hypr: list) -> list[tuple[str, list[tuple[str, str]]]]:
    out = []
    if kitty_rows:
        out.append(("YOURS · KITTY  (your own config — kirX leaves these alone)", list(kitty_rows)))
    if hypr:
        out.append(("YOURS · HYPRLAND  (terminals & scratchpads — Hyprland sees these first)", list(hypr)))
    return out


def drop_overridden(groups: list, keys: set) -> list:
    """Kitty's built-in rows you have re-mapped (ctrl+shift+h is YOUR scrollback-in-nvim) must not be listed twice with two meanings."""
    gone = {k.lower() for k in keys}
    return [(title, [(k, d) for k, d in rows if k.lower() not in gone]) for title, rows in groups]


if __name__ == "__main__":
    import sys
    sys.stdout.write(respect_user_shortcuts(sys.stdin.read(), sys.argv[1]))
