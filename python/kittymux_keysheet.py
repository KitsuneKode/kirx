"""The key sheet (pure but for reading files): every kirX key and what it does, read live from the generated conf so it never
drifts, then your own kitty and Hyprland keys, then the mouse and kitty's own. The palette's Keys page lists it; bin/mux-keys.py
prints it; tools/export_facts.py puts it on the docs site."""
from __future__ import annotations

import os
import re

import kittymux_keymap

# ── conf parsing ────────────────────────────────────────────────────────────

_KEY_IN_COMMENT = re.compile(
    r"^#\s*([fF][0-9]{1,2}|(?:ctrl|shift|alt|kitty_mod|cmd|super|caps_lock)\+[+\w;,.\[\]/=`\\-]+"
    r"|[+\w;,.\[\]/=`\\-]+[+][\w;,.\[\]/=`\\-]+)\s*(?:\(.*?\))?\s*[-—–]{1,2}\s*(.+)$")

_SECTION_MARK = re.compile(r"^#\s*=+\s*$")
_MAP_LINE = re.compile(r"^map(?:\s+--when-focus-on\s+\S+)?\s+(\S+)\s+(.*)$")

def _humanize(rest: str) -> str:
    """A map without a comment: the digit runs of tabs and panes, else kitty's own action name in words."""
    parts = rest.split()
    if "mux-nav" in rest and parts[-1].isdigit():
        return f"go to tab {parts[-1]}"
    if parts[:1] == ["nth_window"] and parts[-1].isdigit():
        return f"go to pane {int(parts[-1]) + 1}"                    # kitty counts from 0, the digit on screen from 1
    return parts[0].replace("_", " ") if parts else ""


def _clean_section(name: str) -> str:
    name = re.sub(r"\s*[—–].*$", "", name)  # em/en dash separators only
    name = re.sub(r"\s+-\s.*$", "", name)  # spaced ascii hyphen
    name = re.sub(r"\s*\(.*?\)\s*$", "", name).strip()
    # the header comment and the title often merge: "SPLITS cwd-preserving,
    # same as before" → keep just the leading ALL-CAPS-ish title part
    m = re.match(r"^([A-Z][A-Z0-9 &/\-]+?)(?:\s+[a-z].*)?$", name)
    if m:
        name = m.group(1)
    return name.upper()


_SECTION_ORDER = {"AGENTS": 0, "TABS": 1, "PANES": 2, "SIDEBAR": 3, "SESSIONS": 4, "SCROLLING AND SIZES": 5, "OTHER": 9}

_KEY_WORDS = {"slash": "/", "comma": ",", "period": ".", "semicolon": ";", "backslash": "\\", "bracketleft": "[",
              "bracketright": "]", "grave_accent": "`", "minus": "-", "equal": "=", "page_up": "PgUp", "page_down": "PgDn",
              "left": "←", "right": "→", "up": "↑", "down": "↓", "enter": "enter", "home": "Home", "end": "End"}


def display_key(key: str) -> str:
    """`ctrl+alt+shift+bracketleft` → `ctrl+alt+shift+[`: kitty's spelling is for the config, not for reading."""
    head, sep, tail = key.rpartition("+")
    return head + sep + _KEY_WORDS.get(tail, tail) if sep else _KEY_WORDS.get(key, key)


def _comment_key(key: str) -> str:
    """The conf spells a key `ctrl+alt+slash`; its comment may say `ctrl+alt+/`. Compare them in one spelling."""
    head, sep, tail = key.rpartition("+")
    back = {v: k for k, v in _KEY_WORDS.items() if len(v) == 1}
    return (head + sep + back.get(tail, tail)).lower() if sep else key.lower()


def _collapse_digit_runs(rows: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """ctrl+alt+1..ctrl+alt+9 same-desc runs → one row 'ctrl+alt+1…9'."""
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(rows):
        key, desc = rows[i]
        m = re.match(r"^(.*?)(\d)$", key)
        if m:
            prefix, first = m.group(1), int(m.group(2))
            j = i
            while (j + 1 < len(rows)
                   and rows[j + 1][0] == f"{prefix}{int(rows[j][0][-1]) + 1}"
                   and rows[j + 1][1].rstrip(" 0123456789") == desc.rstrip(" 0123456789")):
                j += 1
            if j - i >= 2:
                base_desc = re.sub(r"\s*\d+\s*$", "", desc)
                out.append((f"{prefix}{first}…{j - i + first}", base_desc))
                i = j + 1
                continue
        out.append((key, desc))
        i += 1
    return out


def parse_conf(path: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """→ [(section, [(key, desc)])] in file order."""
    sections: list[tuple[str, list]] = []
    key_comments: dict[str, str] = {}
    current = "MISC"
    in_header = False
    seen_title = False

    with open(path, encoding="utf-8", errors="replace", ) as f:
        for raw in f:
            line = raw.rstrip("\n")
            if _SECTION_MARK.match(line):
                if not in_header:
                    in_header = True
                    seen_title = False
                else:
                    in_header = False
                continue
            if in_header and not seen_title:
                m = re.match(r"^#\s+(.+?)\s*$", line)
                if m and not _KEY_IN_COMMENT.match(line):
                    current = m.group(1).strip()
                    seen_title = True
                    if not any(s == current for s, _ in sections):
                        sections.append((current, []))
                continue
            m = _KEY_IN_COMMENT.match(line)
            if m:
                key_comments[_comment_key(m.group(1).strip())] = m.group(2).strip()
                continue
            if re.match(r"^map\s+--mode\s", line):
                continue                                       # a key INSIDE a mode (spawn, leader): the mode's own comment and card describe them
            m = _MAP_LINE.match(line)
            if m and m.group(1) == "--new-mode":               # `map --new-mode spawn <options> CHORD`: the chord that opens the mode is the row
                chord = line.split()[-1]
                m = re.match(r"^(\S+)\s+(.*)$", f"{chord} mode")
            if m and not line.startswith("map --when-focus-on"):
                key, rest = m.group(1), m.group(2)
                desc = key_comments.pop(_comment_key(key), None) or _humanize(rest)
                for s, rows in sections:
                    if s == current:
                        rows.append((key, desc))
                        break
                else:
                    sections.append((current, [(key, desc)]))
    return [(_clean_section(s), [(display_key(k), d) for k, d in _collapse_digit_runs(r)]) for s, r in sections if r]


# ── leader-mode card ────────────────────────────────────────────────────────

_LEADER_KEYS = {"backslash": "\\", "minus": "-", "equal": "=", "space": "␣",
                "semicolon": ";", "slash": "/", "shift+slash": "?", "comma": ",", "period": "."}


def _leader_key(k: str) -> str:
    if k in _LEADER_KEYS:
        return _LEADER_KEYS[k]
    if k.startswith("shift+") and len(k) == 7:
        return k[-1].upper()
    return k


def parse_leader(conf: str) -> tuple[str, list[list[tuple[str, str]]]]:
    """(leader key, groups of (key, description)) from kittymux-leader.conf.
    A `# description` line documents the `map --mode leader KEY …` line below it;
    blank lines separate groups."""
    leader, groups, cur, pending = "leader", [], [], ""
    try:
        text = open(conf, encoding="utf-8").read().splitlines()
    except OSError:
        return leader, []
    for line in text:
        line = line.strip()
        if not line:
            if cur:
                groups.append(cur)
                cur = []
            pending = ""
            continue
        m = re.match(r"^map\s+--new-mode\s+leader\b.*\s(\S+)$", line)
        if m:
            leader = m.group(1)
            continue
        if line.startswith("map --mode leader --when-focus-on "):
            continue
        m = re.match(r"^map\s+--mode\s+leader\s+(\S+)\s+.*$", line)
        if m:
            cur.append((_leader_key(m.group(1)), pending or "?"))
            pending = ""
            continue
        if line.startswith("#"):
            pending = line.lstrip("#").strip()
    if cur:
        groups.append(cur)
    # collapse "jump to tab N" runs into one row
    out = []
    for g in groups:
        rows, digits = [], [r for r in g if r[1].startswith("jump to tab")]
        for r in g:
            if r in digits:
                if r is digits[0] and len(digits) > 1:
                    rows.append((f"{digits[0][0]}…{digits[-1][0]}", "jump to tab N"))
                elif len(digits) == 1:
                    rows.append(r)
                continue
            rows.append(r)
        out.append(rows)
    return leader, out


def extra_groups() -> list[tuple[str, list[tuple[str, str]]]]:
    """What no line of the conf says: the mouse, and the kitty keys worth knowing."""
    return [
        ("WITH THE MOUSE", [
            ("click", "go to the tab"),
            ("right-click", "everything you can do with the tab"),
            ("drag a row", "move the tab"),
            ("drag the edge", "make the sidebar wider or narrower"),
            ("drag a pane title onto a row", "move that pane into the tab"),
            ("ctrl+shift+click", "open the file:line under the pointer in your editor"),
        ]),
        ("SCROLLBACK", [
            ("ctrl+shift+↑ ↓", "scroll a line"),
            ("ctrl+shift+PgUp / PgDn", "scroll a page"),
            ("ctrl+shift+Home / End", "oldest output / live screen"),
            ("ctrl+shift+z / x", "previous / next shell prompt"),
            ("ctrl+shift+h", "scrollback in a pager (/ searches)"),
            ("ctrl+shift+g", "last command's output"),
        ]),
        ("KITTY", [
            ("ctrl+shift+c / v", "copy / paste"),
            ("ctrl+shift+e", "open a URL by typing its letter"),
            ("ctrl+shift+p, n", "pick a file:line on screen, open it in the editor"),
            ("ctrl+shift+p, f / w / h", "insert a path / word / hash from the screen"),
            ("ctrl+shift+u", "unicode input"),
            ("ctrl+shift+alt+r", "reload config"),
            ("ctrl+shift+f3", "search every kitty action"),
        ]),
    ]


# ── your own shortcuts: read-only, shown beside ours ────────────────────────
# kittymux never edits your kitty or Hyprland config (python/kittymux_keymap.py reads them). The overlay lists the maps you wrote and the Hyprland binds
# that open terminals and scratchpads, so one list answers "what does this chord do here?" — and a clash with ours is visible, not a surprise.

def load_yours(cfg_dir: str) -> list:
    """Your kitty maps and Hyprland terminal/scratchpad binds, or [] when there is nothing to read. Never raises, never writes."""
    import json
    import subprocess
    kitty_rows = kittymux_keymap.user_kitty_maps(cfg_dir)
    binds = None
    try:
        out = subprocess.run(["hyprctl", "binds", "-j"], capture_output=True, text=True, timeout=2)
        binds = json.loads(out.stdout) if out.returncode == 0 else None
    except Exception:
        pass
    return kittymux_keymap.yours_groups(kitty_rows, kittymux_keymap.hypr_rows(binds))


def sections_for(cfg_dir: str, yours: list | None = None) -> list:
    """[(heading, [(chord, what it does)])]: the leader keys when that mode is installed, kirX's own, yours, then the mouse and kitty."""
    key, groups = parse_leader(os.path.join(cfg_dir, "kittymux-leader.conf"))
    lead = [(f"{key}, then", [row for g in groups for row in g])] if groups else []
    try:
        ours = sorted(parse_conf(os.path.join(cfg_dir, "kittymux-keys.conf")), key=lambda sr: _SECTION_ORDER.get(sr[0].upper(), 99))
    except OSError:
        ours = []
    extras = extra_groups()
    if yours:
        extras = kittymux_keymap.drop_overridden(extras, {k for _title, rows in yours for k, _d in rows})
    seen = set()
    ours = [(head, [(k, d) for k, d in rows if not (d in seen or seen.add(d))]) for head, rows in ours]      # a second chord for the same thing: once
    return lead + [(re.sub(r"\s*\(.*\)$", "", head).capitalize(), rows) for head, rows in ours + list(yours or []) + extras]
