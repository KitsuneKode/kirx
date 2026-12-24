"""The key sheet (pure but for reading files): every kirX key and what it does, read live from the generated conf so it never
drifts, then your own kitty and Hyprland keys, then the mouse and kitty's own. The palette's Keys page lists it; bin/mux-keys.py
prints it; tools/export_facts.py puts it on the docs site."""
from __future__ import annotations

import os
import re

import kittymux_keymap

# ── conf parsing ────────────────────────────────────────────────────────────

_KEY_IN_COMMENT = re.compile(
    r"^#\s*((?:ctrl|shift|alt|kitty_mod|cmd|super|caps_lock)\+[+\w;,.\[\]/=`\\-]+"
    r"|[+\w;,.\[\]/=`\\-]+[+][\w;,.\[\]/=`\\-]+)\s*(?:\(.*?\))?\s*[-—–]{1,2}\s*(.+)$")

_SECTION_MARK = re.compile(r"^#\s*=+\s*$")
_MAP_LINE = re.compile(r"^map(?:\s+--when-focus-on\s+\S+)?\s+(\S+)\s+(.*)$")

_LABELS = {
    "kitty-sessionizer": "Kitty Home — session ops",
    "session-cycle": "session cycle",
    "session-nav": "session-scoped tab nav",
    "new-tab-before-scratch": "new tab",
    "move-tab": "move tab to OS window",
    "save_session": "save session",
    "scratch-tab": "scratch tab",
    "project-picker": "project picker",
    "agent-picker": "agent picker",
    "agent-send": "send prompt to agent pane",
    "agent-jump": "cycle agent panes",
    "agent-usage": "agent usage HUD",
    "cwd-hud": "location pill",
    "tab-edge-toggle": "tab bar edge",
    "font-toggle": "font size toggle",
    "snap": "screenshot → ~/Pictures",
    "kittymux_usagecollect": "usage collection (background)",
    "mux-agents": "agent picker",
    "mux-send": "send prompt to agent pane",
    "mux-jump": "cycle agent panes",
    "mux-cwd": "location pill",
    "mux-edge": "tab bar edge",
    "mux-newtab": "new tab",
    "mux-nav": "session-scoped tab nav",
    "mux-cycle": "session cycle",
    "mux-movetab": "move tab to OS window",
    "mux-save": "save session",
    "mux-scratch": "scratch tab",
    "mux-projects": "project picker",
    "mux-sessionizer": "Kitty Home",
    "mux-zoom": "zoom pane",
}

_ACTION_LABELS = {
    "neighboring_window": "focus pane",
    "nth_window": "pane",
    "detach_window": "pane →",
    "set_tab_title": "rename tab",
    "new_os_window_with_cwd": "new OS window (cwd)",
    "move_tab_backward": "move tab ←",
    "move_tab_forward": "move tab →",
    "next_layout": "next layout",
    "toggle_layout": "layout",
    "layout_action": "layout",
    "close_tab": "close tab",
    "close_window": "close pane",
    "show_last_command_output": "last command output",
    "show_scrollback": "scrollback pager",
    "scroll_to_prompt": "scroll to prompt",
    "scroll_page_up": "scroll up one page",
    "scroll_page_down": "scroll down one page",
    "scroll_home": "scroll to the top of the scrollback",
    "scroll_end": "scroll to the bottom (the live screen)",
    "goto_tab": "previously active tab",
    "resize_window": "resize pane",
    "send_text": "send text",
    "toggle_fullscreen": "fullscreen",
    "load_config_file": "reload config",
    "goto_session": "session",
}

_TAIL_WORDS = {
    "prev": "prev", "previous": "prev", "next": "next", "last": "last",
    "left": "←", "right": "→", "up": "↑", "down": "↓",
    "hsplit": "horizontal", "vsplit": "vertical",
    "maximize": "zoom/unzoom", "equalize": "equalize",
    "new-tab-right": "→ new tab", "ask": "chooser",
}


def _humanize(rest: str) -> str:
    parts = rest.split()
    action = parts[0] if parts else ""
    if "mux-newtab" in rest and "--home" in rest:
        return "new tab in your home directory"
    if "modal-kit.py" in rest and parts[-1:] == ["usage"]:
        return "agent usage HUD"
    for stem, label in _LABELS.items():
        if stem in rest:
            tail = parts[-1] if parts else ""
            suffix = ""
            if tail and tail in _TAIL_WORDS:
                suffix = " " + _TAIL_WORDS[tail]
            elif tail and re.fullmatch(r"\d+", tail):
                suffix = " " + tail
            return label + suffix
    if action == "resize_window" and len(parts) >= 2 and parts[1] in ("narrower", "wider", "taller", "shorter"):
        n = parts[2] if len(parts) > 2 and parts[2].isdigit() else ""
        unit = "columns" if parts[1] in ("narrower", "wider") else "rows"
        return f"resize pane {parts[1]}" + (f" by {n} {unit}" if n else "")
    if action == "scroll_to_prompt" and len(parts) == 2:
        return "scroll to the previous shell prompt" if parts[1].startswith("-") else "scroll to the next shell prompt"
    if action == "goto_tab" and parts[1:2] == ["-1"]:
        return "flip to the previously active tab"
    if action == "nth_window" and len(parts) == 2 and re.fullmatch(r"\d+", parts[1]):
        return f"focus pane {int(parts[1]) + 1}"                    # kitty counts from 0, the digit on screen from 1
    label = _ACTION_LABELS.get(action, "")
    if label:
        if action == "launch":
            return _humanize_launch(rest) or label
        for p in reversed(parts[1:]):
            if p in _TAIL_WORDS:
                return f"{label} {_TAIL_WORDS[p]}"
            if re.fullmatch(r"-?\d+", p):
                return f"{label} {p}" if p != "-1" else "last pane"
        if action == "send_text":
            return "app newline escape"
        return label
    if action == "launch":
        return _humanize_launch(rest) or "launch"
    if action == "combine":
        return "reload config (+ notify)"
    return action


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


def _humanize_launch(rest: str) -> str:
    if "--location=hsplit" in rest:
        return "split horizontal (cwd)"
    if "--location=vsplit" in rest:
        return "split vertical (cwd)"
    return ""

_SECTION_ORDER = {
    "SESSIONS": 0, "TABS": 1, "PANES": 2, "LAYOUTS": 3, "RESIZE, SCROLLBACK & HELP": 4, "HUDS": 5,
    "PROJECT PICKER + SCRATCH CONFIG TAB": 6, "OTHER": 9,
}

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
        ("SIDEBAR  (mouse)", [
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
    return lead + [(re.sub(r"\s*\(.*\)$", "", head).capitalize(), rows) for head, rows in ours + list(yours or []) + extras]
