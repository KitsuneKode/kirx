"""The command palette: one searchable list of everything you can go to or do, drawn with the shared kit.

Sources, in the order the list shows them:
  Needs you   unread attention events that ask for you (`pick` rows of kind `event`, urgent)      → jump to the agent
  Inbox       the other unread events (finished runs, limits)                                      → jump to the agent
  Tabs        every tab of this kitty with its state and folder                                    → focus the tab
  Reopen      conversations you closed; New agent: one per installed CLI                          → `kittymux act`
  Actions     a short fixed list; some open a page of the palette (Activity, Usage, Settings, Keys)  → `kittymux act`

Every item carries ONE `action` dict. The kitten hands it to `kittymux act`, which re-validates it (`validate_action`): the palette only ever asks
for things on a whitelist, with ids and names shaped like ids and names. Text from tabs, agents and events is untrusted and is cleaned before it
is drawn. Nothing here talks to kitty. Tab names use the local checkout and title preference."""
from __future__ import annotations

import os
import re
import unicodedata
from typing import NamedTuple

import kittymux_agents
import kittymux_bartext
import kittymux_features
import kittymux_git
import kittymux_keymap
import kittymux_logos
import kittymux_place
import kittymux_theme as T


def _rex():
    mod = globals().get("R")
    if mod is None:
        import kittymux_rex as mod
        globals().setdefault("R", mod)
    return mod


def _ui():
    mod = globals().get("U")
    if mod is None:
        import kittymux_ui as mod
        globals().setdefault("U", mod)
    return mod


def __getattr__(name: str):
    if name == "R":
        return _rex()
    if name == "U":
        return _ui()
    raise AttributeError(name)

GROUPS = ("Since you last looked", "Needs you", "Inbox", "Tabs", "Just closed", "Keep tabs running when kitty closes?", "Ports", "Left running", "Floating", "Sessions", "Reopen", "New agent", "Actions")
TITLE_MAX = 160
NEW_VISIBLE = 0                   # per-CLI spawn rows wait for a query; `+ New agent...` is the first Action

# Words that find an action although its title does not have them: what it was called before, or is called elsewhere.
ALSO = {
    "ideas": "board checklist tasks",
    "newagent": "spawn worktree claude codex", "splitright": "vsplit pane", "float": "put it back",
    "activity": "view inbox panel notifications quick look", "goto": "directory cd", "usage": "limits", "settings": "features options",
    "keys": "shortcuts help", "themes": "change colours", "mute": "quiet popups bells", "unmute": "bring popups bells back",
    "save": "agent conversations", "minfloats": "minimize", "headers": "hidden", "trail": "turn",
}

# Fixed actions executed directly inside kitty by palette-kit's handle_result.
KITTY_ACTIONS = {
    "newagent": "New agent...",
    "splitright": "Split right",
    "split": "Split along the longer side",
}

# Fixed actions: id -> (title, hint, kittymux argv). `act` runs exactly these argvs and nothing else.
# Shortcut hints are read live from the real keymap (`action_keys`); the middle field stays empty so nothing can drift.
ACTIONS = {
    "float": ("Float this pane", "", ["float", "toggle"]),
    "activity": ("Activity", "", ["modal", "activity"]),
    "settings": ("Settings", "", ["modal", "settings"]),
    "ideas": ("Ideas", "", ["board", "ideas"]),
    "projects": ("Projects", "", ["modal", "projects"]),
    "goto": ("Go to folder", "", ["modal", "goto"]),
    "usage": ("Usage", "", ["modal", "usage"]),
    "themes": ("Themes", "", ["modal", "themes"]),
    "keys": ("Keys", "", ["modal", "keys"]),
    "find": ("Find in terminals", "", ["find"]),
    "join": ("Join this tab into another", "", ["join"]),
    "mute": ("Mute notifications for an hour", "", ["notify", "mute", "1h"]),
    "unmute": ("Unmute notifications", "", ["notify", "unmute"]),
    "save": ("Save this session", "", ["sessions", "save"]),
    "newsession": ("New session", "", ["sessions", "start"]),
    "back": ("Back to the last pane", "", ["focus", "back"]),
    "forward": ("Forward again", "", ["focus", "forward"]),
    "reopenpane": ("Reopen the last closed pane", "", ["focus", "reopen"]),
    "newfloat": ("New floating pane", "", ["float", "new"]),
    "minfloats": ("Hide or show floating panes", "", ["float", "minimize"]),
    "quickterm": ("Quick terminal", "", ["quick"]),
    "headers": ("Pane headers: always, with several panes, or never", "", ["headers", "cycle"]),
    "trail": ("Cursor trail on or off", "", ["settings", "toggle", "trail"]),
    "forwards": ("Port forwards (Rex)", "", ["modal", "forwards"]),
    "rex-running": ("Still running", "Rex", ["modal", "running"]),
    "rex-workspace": ("Open a persistent workspace (Rex)", "", ["rex", "workspace"]),
    "rex-new-tab": ("New persistent tab (Rex)", "", ["rex", "new-tab"]),
    "rex-split": ("New persistent pane (Rex)", "", ["rex", "split"]),
    "rex-undo-close": ("Undo a closed pane (Rex)", "", ["rex", "undo-close"]),
    "rex-restore": ("Restore workspaces (Rex)", "", ["rex", "restore"]),
    "rex-detach": ("Detach this pane, keep it running (Rex)", "", ["rex", "detach"]),
    "rex-persist": ("Keep tabs running on or off", "", ["rex", "mode", "toggle"]),
    "rex-autoreattach": ("Reattach on start on or off (Rex)", "", ["settings", "toggle", "rex-autoreattach"]),
}
ALWAYS = {"newagent", "splitright", "float", "activity", "settings"}

ACTION_ICONS = {
    "newagent": "plus", "splitright": "split", "split": "split", "float": "float", "activity": "bell", "settings": "gear",
    "ideas": "list", "projects": "folder", "goto": "folder", "usage": "gauge", "themes": "swatch", "keys": "keys", "find": "search",
    "join": "split",
    "mute": "bell", "unmute": "bell", "save": "folder", "newsession": "plus",
    "back": "arrow-left", "forward": "arrow-right", "reopenpane": "arrow-left",
    "newfloat": "float", "minfloats": "float", "quickterm": "float",
    "headers": "gear", "trail": "gear", "forwards": "arrow-right",
    "rex-workspace": "folder", "rex-new-tab": "plus", "rex-split": "split",
    "rex-undo-close": "arrow-left", "rex-restore": "folder", "rex-detach": "float",
    "rex-persist": "gear", "rex-autoreattach": "gear",
}


def _match_action_id(action: str) -> str:
    """Which palette action a kitty `map` action string runs, or ""."""
    tokens = action.split()
    if not tokens:
        return ""
    if "mux-agent-new" in action:
        return "newagent"
    if tokens[0] == "launch" and "--location=vsplit" in tokens and "--cwd=current" in tokens and not any("mux" in t for t in tokens):
        return "splitright"
    if tokens == ["launch", "--location=split", "--cwd=current"]:
        return "split"
    if "float-kit.py" in action:
        if "toggle" in tokens:
            return "float"
        if "minimize" in tokens:
            return "minfloats"
    if "modal-kit.py" in action:
        for page in ("projects", "activity", "usage", "keys", "settings", "themes", "goto", "forwards"):
            if page in tokens:
                return page
    if "find-kit.py" in action:
        return "find"
    if "join-kit.py" in action:
        return "join"
    if "focus-kit.py" in action:
        for sub, aid in (("back", "back"), ("forward", "forward"), ("reopen", "reopenpane")):
            if sub in tokens:
                return aid
    if "mux-save.sh" in action:
        return "save"
    if tokens[-2:] == ["sessions", "start"] and ("kittymux" in action or "kirx" in action):
        return "newsession"
    if ("kittymux" in action or "kirx" in action) and "quick" in tokens:
        return "quickterm"
    return ""


def action_keys(cfg_dir: str | None = None, *, fallback_tpl: str | None = None) -> dict[str, str]:
    """The chord that runs each palette action, from the config kitty reads (yours and ours, in its order). A directory without a kitty.conf gives
    its `kittymux-keys.conf`, or else `fallback_tpl`. Actions without a chord are absent; so is every one when the config is too big to read."""
    conf = os.path.join(cfg_dir, "kitty.conf") if cfg_dir else ""
    if conf and os.path.isfile(conf):
        maps = kittymux_keymap.effective_maps(cfg_dir) or []
    else:
        ours = os.path.join(cfg_dir, "kittymux-keys.conf") if cfg_dir else ""
        source = ours if os.path.isfile(ours) else fallback_tpl
        maps = kittymux_keymap.maps_in(source) if source else []
    out: dict[str, str] = {}
    for key, act in maps:
        aid = _match_action_id(act)
        if aid and aid not in out:
            out[aid] = key
    return out


def page_of(action: dict) -> str:
    """The palette page an action opens, or ""."""
    if action.get("op") == "usage":
        return "usage"
    argv = ACTIONS[action["id"]][2] if action.get("op") == "run" and action.get("id") in ACTIONS else ()
    return argv[1] if argv and argv[0] == "modal" else ""


_ID = re.compile(r"[0-9a-fA-F-]{1,64}")
_KEY = re.compile(r"[a-z][a-z0-9-]{0,23}:[A-Za-z0-9][A-Za-z0-9._-]{0,127}")        # a journal key: agent:session-id or agent:w<pid>.<window>
_AGENT = re.compile(r"[a-z][a-z0-9-]{0,23}")
_WHERE = ("tab", "vsplit", "hsplit")


def wide(text: str) -> int:
    """How many cells `text` takes in a monospaced font."""
    return sum(0 if unicodedata.combining(ch) else 2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def fold(text: str, columns: int) -> list[str]:
    """`text` in lines of at most `columns` cells, broken after a space where there is one. Every character stays, spaces too."""
    out, line, used = [], "", 0
    for char in text:
        if char != " " and used + wide(char) > max(2, columns):       # a space may hang over the edge, where it does not show
            cut = line.rfind(" ") + 1 or len(line)
            out.append(line[:cut])
            line = line[cut:]
            used = wide(line)
        line += char
        used += wide(char)
    return out + [line]


def span(scroll: int, shown: int, count: int) -> str:
    return f"Lines {scroll + 1} to {scroll + shown} of {count}"


def _text(value, limit: int = TITLE_MAX) -> str:
    return kittymux_place.clean(str(value if value is not None else ""))[:limit]


def _item(group: str, title: str, detail: str = "", mark: tuple = ("·", "muted"), agent: str = "", right: str = "", action: dict | None = None) -> dict:
    return {"group": group, "title": _text(title), "detail": _text(detail, 100), "mark": mark, "agent": _text(agent, 24).lower(), "right": _text(right, 40),
            "action": action or {}}


def from_tabs(tabs) -> list:
    """tabs: [{os, id, title, cwd, panes, state, current}] (what the kitten reads from `kitty @ ls`). What needs you comes first and
    the tab you are in last, so Enter on an empty search goes somewhere."""
    out = []
    known = [t for t in tabs if isinstance(t, dict) and isinstance(t.get("id"), int) and not isinstance(t.get("id"), bool)] if isinstance(tabs, list) else []
    for t in sorted(known, key=lambda t: 2 if t.get("current") else 0 if t.get("state") in kittymux_agents.NEEDS_YOU else 1):
        state = t.get("state") if t.get("state") in ("waiting", "limited", "error", "working", "done") else ""
        tone = {"waiting": "warm", "limited": "warm", "error": "hot", "working": "calm", "done": "ok"}.get(state, "muted")
        glyph = kittymux_agents.state_glyph(state) if state else "▸"
        n = t.get("panes") if isinstance(t.get("panes"), int) and not isinstance(t.get("panes"), bool) else 1
        cwd = _text(t.get("cwd"), 80)
        project = _text(t.get("project") or (cwd.rstrip("/").rsplit("/", 1)[-1] if cwd else ""), 40)
        it = _item("Tabs", t.get("title") or "tab", project, (glyph or "▸", tone), t.get("agent") or "", f"{n} panes" if n > 1 else "",
                   {"op": "focus-tab", "tab": t["id"]})
        raw_marks = t.get("marks")
        marks = tuple(str(m or "") for m in raw_marks) if isinstance(raw_marks, (list, tuple)) and raw_marks else ()
        out.append(dict(it, shell=True, marks=marks, project=project, state=state, words=t.get("path", ""),
                        windows=tuple(str(w) for w in t.get("windows") or ()), pid=str(t.get("pid") or "")))    # a tab without an agent shows a shell's tile, so titles line up
    return out


def from_rows(rows) -> list:
    """`kittymux pick --json` rows. Running agents are skipped: they already are tabs, with their state."""
    out = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict) or not isinstance(r.get("action"), dict):
            continue
        a, kind = r["action"], r.get("kind")
        raw = kittymux_place.clean_line(str(r.get("text") if r.get("text") is not None else ""))
        body = raw[3:] if len(raw) > 3 and raw[1:3] == "  " else raw                     # the row's own leading glyph is replaced by our mark
        agent = _text(r.get("agent"), 24).lower()
        if kind == "event":
            urgent = r.get("tone") == "urgent"
            head, _dash, said = body.partition(" — ")                                  # "codex Fix the tests — Run them?"
            head = head[len(agent) + 1:] if agent and head.lower().startswith(agent + " ") else head
            it = _item("Needs you" if urgent else "Inbox", head or agent, said, (kittymux_agents.state_glyph("waiting"), "warm") if urgent else (kittymux_agents.state_glyph("done"), "ok"), agent, "", dict(a))
            it["extra"] = not urgent                     # what finished has its own page
            out.append(it)
        elif kind == "closed":
            name = (re.split(r" {2,}", body) + [""])[1]             # "codex  Fix the tests   ~/code/api   closed 3h ago · 4 runs"
            ago = re.search(r"closed (.+? ago)", body)
            it = _item("Reopen", name or kittymux_agents.product_label(agent), ago[1] if ago else "", ("↺", "muted"), agent, "", dict(a))
            it["extra"] = True                           # wait for a query so default view stays Needs you / Tabs / Actions
            out.append(it)
        elif kind == "new":
            where = {"vsplit": ", split right", "hsplit": ", split below"}.get(a.get("where"), "")
            used = re.search(r"(\d+)% used", body)
            it = _item("New agent", kittymux_agents.product_label(agent) + where, f"{used[1]}% used" if used and int(used[1]) >= 80 else "", ("+", "accent"), agent, "", dict(a))
            it["words"] = f"new {agent}"
            it["extra"] = True                           # `+ New agent...` is in Actions; per-CLI rows appear when you type
            out.append(it)
    return out


_SESSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,63}")


def from_sessions(sessions, key_map=None) -> list:
    """[{name, current, tabs}] (from `kitty @ ls`): the sessions this kitty has open, the current one marked, then New session."""
    out = []
    for s in sessions if isinstance(sessions, list) else []:
        name = _text(s.get("name") if isinstance(s, dict) else "", 64)
        if not name or not _SESSION.fullmatch(name):
            continue
        n = s.get("tabs") if isinstance(s.get("tabs"), int) and not isinstance(s.get("tabs"), bool) else 0
        current = bool(s.get("current"))
        out.append(_item("Sessions", name, "current" if current else "", ("●" if current else "○", "accent" if current else "muted"),
                         "", f"{n} tabs" if n > 1 else "", {"op": "session", "name": name}))
    new = _item("Sessions" if out else "Actions", "New session", "", ("+", "accent"), "", (key_map or {}).get("newsession", ""),
                {"op": "run", "id": "newsession"})
    out.append(dict(new, extra=not out))             # a group of its own only when there are sessions to list
    return out


def from_rex(hosts: tuple[R.Host, ...]) -> list:
    if not hosts:
        return []
    R = _rex()
    out = []
    number = 0
    for host in hosts:
        section = f"Rex · {R.machine(host.id, host.label)}"
        if host.lag:
            section += f" · far away, {host.lag:.1f} s"
        if host.offline and not host.far:
            section += " · Offline"
        for session in host.sessions:
            if session.windows == 0:
                action = {"op": "rex-workspace", "host": "local", "id": session.id, "empty": True} if host.id == "local" else {}
                out.append(dict(_item("Sessions", session.label, "empty", action=action), section=section, extra=True))
                continue
            if host.offline:
                out.append(dict(_item("Sessions", session.label, session.counts), section=section))
                continue
            number += 1
            tone = {"waiting": "warm", "error": "hot", "working": "calm", "done": "ok"}.get(session.state, "muted")
            glyph = kittymux_agents.state_glyph(session.state) if session.state else "○"
            item = _item("Sessions", session.label, session.counts, (glyph, tone),
                         right=str(number) if number <= 9 else "",
                         action={"op": "rex-session", "host": host.id, "id": session.id})
            item["section"] = section
            out.append(item)
        if host.far:                                     # nobody has signed in to it, or it was let go
            why = host.far.removeprefix(host.label + " ").removeprefix("is ").rstrip(".")            # the heading names it, and the row is short
            out.append(dict(_item("Sessions", "Connect", why[:1].upper() + why[1:], action={"op": "rex-connect", "host": host.id}), section=section))
        elif not host.sessions:
            item = _item("Sessions", "Add it to Rex as ssh://HOST") if host.why else _item("Sessions", "No sessions")
            item["section"] = section
            out.append(item)
    return out


def running_items(rows: list) -> list:
    # The right column disappears first in the text card. Keep state beside the program.
    items = []
    for row in rows:
        folder = row["folder"].rstrip("/").rsplit("/", 1)[-1] or "/"
        item = _item("Rex", f"{middle(row['name'], 14)} · {middle(row['program'], 12)}",
                     f"{row['state']} · {row['age']}", right=middle(folder, 12),
                     action={"op": "rex-block", "session_id": row["session_id"],
                             "window_id": row["window_id"], "block_id": row["block_id"]})
        item["words"] = " ".join((row["name"], row["program"], row["folder"]))
        item["help"] = middle(_text(row["folder"]), 30)
        items.append(item)
    return items


def rex_details(title: str, view: dict | None, message: str = "", *, host: str) -> list:
    if message:
        return [_item("Sessions", message)]
    if not view:
        return [_item("Sessions", "Session unavailable")]
    R = _rex()
    sid = view.get("session_id") if R.valid_session_id(view.get("session_id")) else ""
    act = {"op": "rex-workspace", "host": host, "id": sid} if sid else {}
    out = []
    for window in R.windows(view):
        label, blocks = window
        out.append(_item("Sessions", label, f"{blocks} block{'s' if blocks != 1 else ''}",
                         right="⏎ open" if sid else "", action=act))
    if not out:
        out = [_item("Sessions", "No windows", action=act)]
    for item in out:
        item["group"] = _text(view.get("label") or title)
    return out


def shortcut_item(items: list, query: str, key: str) -> dict | None:
    if query or len(key) != 1 or key not in "123456789":
        return None
    return next((it for it in items if it["right"] == key and it["action"].get("op") == "rex-session"), None)


def sessions_from_ls(data, own_window: int) -> list:
    """The session names in `kitty @ ls` output, with how many tabs each has and which one holds `own_window`."""
    found, current = {}, ""
    for ow in data if isinstance(data, list) else []:
        for tab in ow.get("tabs", []) if isinstance(ow, dict) else []:
            names = {str(w.get("session_name") or "") for w in tab.get("windows", []) if isinstance(w, dict)} - {""}
            for n in names:
                found[n] = found.get(n, 0) + 1
            for w in tab.get("windows", []):
                if isinstance(w, dict) and w.get("id") == own_window:
                    current = str(w.get("session_name") or "")      # the session of the window you are in, not a guess from its tab
    return [{"name": n, "tabs": c, "current": n == current} for n, c in sorted(found.items())]


def from_floats(floats) -> list:
    """[{os, window, title, cwd, minimized}] (kittymux_float.floats_from_ls): every floating pane, to bring back and focus."""
    out = []
    for f in floats if isinstance(floats, list) else []:
        if not isinstance(f, dict) or not isinstance(f.get("window"), int) or isinstance(f.get("window"), bool) or f["window"] <= 0:
            continue
        cwd = _text(f.get("cwd"), 200).rstrip("/").rsplit("/", 1)[-1]
        out.append(_item("Floating", f.get("title") or "floating pane", cwd, ("⧉", "muted" if f.get("minimized") else "accent"), "",
                         "minimized" if f.get("minimized") else "", {"op": "float-show", "window": f["window"]}))
    return out


def actions(key_map: dict[str, str] | None = None) -> list:
    keys = key_map if key_map is not None else {}
    out = []
    ordered = [(k, title, {"op": "kitty", "id": k}) for k, title in KITTY_ACTIONS.items()]
    ordered += [(k, title, {"op": "run", "id": k}) for k, (title, _hint, _argv) in ACTIONS.items() if k != "newsession"]
    for key, title, act in ordered:
        it = _item("Actions", title, "", ("▸", "muted"), "", keys.get(key, ""), act)
        it["extra"] = key not in ALWAYS
        it["sub"] = bool(page_of(act))
        it["words"] = ALSO.get(key, "")
        it["icon"] = ACTION_ICONS.get(key, "gear")
        out.append(it)
    return out


def _tab_of(event: dict, tab_items: list) -> dict | None:
    """The tab an event came from: the one holding its pane, in its kitty. Only tabs that do not say which panes they hold are matched by title,
    and only when one of them has it: another tab's project and logo are worse than none."""
    pid, pane = (str(event["action"].get(k) or "") for k in ("pid", "w"))
    known = [it for it in tab_items if it.get("windows")]
    if pane and known:
        return next((it for it in known if pane in it["windows"] and (not pid or not it.get("pid") or it["pid"] == pid)), None)
    same = [it for it in tab_items if it["title"] == event["title"]]
    return same[0] if len(same) == 1 else None


def build(tabs, rows, sessions=None, rex_hosts=(), floats=None, key_map: dict[str, str] | None = None, *, attached=False, ports=(), away=None) -> list:
    tab_items = from_tabs(tabs)
    row_items = from_rows(rows)
    away_items = list(away.items) if hasattr(away, "items") and not isinstance(away, dict) else list(away or ())
    away_keys = set(getattr(away, "covered", ()))
    for it in away_items:
        a = it.get("action") or {}
        if a.get("op") == "jump" and a.get("pid") is not None and a.get("w") is not None:
            away_keys.add((int(a["pid"]), str(a["w"])))
    if away_keys:
        row_items = [it for it in row_items if not (
            it["group"] in ("Needs you", "Inbox")
            and it["action"].get("op") == "jump"
            and (int(it["action"].get("pid") or 0), str(it["action"].get("w") or "")) in away_keys
        )]
    asking, answerable = set(), set()                   # tabs already listed above; those listed because they need you
    for it in away_items:
        if it["action"].get("op") == "jump":
            tab = _tab_of(it, tab_items)
            if tab is not None:
                asking.add(tab["action"]["tab"])
                if it.get("away_state") in kittymux_agents.NEEDS_YOU:
                    answerable.add(tab["action"]["tab"])
                it["title"] = tab["title"]
                it["project"] = it.get("project") or tab.get("project", "")
                it["marks"] = it.get("marks") or tab.get("marks", ())
    for pid, pane in away_keys:
        for tab in tab_items:
            if pane in tab.get("windows", ()) and (not tab.get("pid") or tab["pid"] == str(pid)):
                asking.add(tab["action"]["tab"])
    for it in row_items:
        if it["group"] == "Needs you":
            tab = _tab_of(it, tab_items)
            if tab is not None:
                asking.add(tab["action"]["tab"])
                answerable.add(tab["action"]["tab"])
                it["title"] = tab["title"]
                it["project"] = it.get("project") or tab.get("project", "")
                it["marks"] = it.get("marks") or tab.get("marks", ())
    for it in tab_items:
        waits = it.get("state") in kittymux_agents.NEEDS_YOU and it["action"]["tab"] not in answerable      # another of its panes asks
        if it["action"]["tab"] in asking and not waits:
            it["extra"] = True                       # it is already the first thing you see
        elif it.get("state") in kittymux_agents.NEEDS_YOU:
            it["group"] = "Needs you"                # a waiting/limited tab without an inbox event still sits under Needs you
    items = away_items + row_items + tab_items + from_floats(floats) + (from_sessions(sessions, key_map) if sessions is not None else [])
    items += list(ports) + from_rex(rex_hosts) + actions(key_map=key_map)
    if attached:
        # The kitten confirms this in kitty. It cannot be invoked via "act".
        items.append(dict(_item("Actions", "End shell", "Stop it everywhere", action={"op": "rex-end"}), extra=True))
    if any(host.id == "local" for host in rex_hosts):
        items.append(dict(_item("Sessions", ""), extra=True, rex_create=True))
    order = {g: i for i, g in enumerate(GROUPS)}
    return sorted(items, key=lambda it: order[it["group"]])             # sorted() is stable: each group keeps its own order


def pane_logo(window):
    """Prefer the running program over the shell it started from."""
    agent, tool = kittymux_agents.identify(window)
    if agent:
        return kittymux_logos.key_for_agent(agent)
    if window.get("program"):  # verified local Rex terminal, not its Python viewer
        return kittymux_logos.logo_for_cmdlines([window["program"]])
    if tool:
        return kittymux_logos.key_for_tool(tool)
    commands = [p["cmdline"] for p in window.get("foreground_processes") or [] if p.get("cmdline")]
    return kittymux_logos.logo_for_cmdlines(commands or [window.get("cmdline") or []])


def active_pane(tab, wins):
    by_id = {w.get("id"): w for w in wins}
    return next((by_id[i] for i in tab.get("active_window_history") or [] if i in by_id), wins[0])


def tab_logos(wins, active):
    others = [(kittymux_agents.identify(w)[0], pane_logo(w)) for w in wins if w is not active]
    return (pane_logo(active), *kittymux_logos.stack(others))          # in the sidebar's order


def tabs_from_ls(data, panes: dict, own_window: int, now: float, stale_after: float = 15.0, pid: int = 0) -> list:
    """The `tabs` for `from_tabs`, from `kitty @ ls` output: every tab with a pane, its title with the agent prefix stripped, its folder, its pane count and its
    rolled-up state. The palette's own overlay is not a pane. `panes`: kittymux_agents.load_panes(...)."""
    out = []
    titles = kittymux_features.enabled("titles")
    for os_window in data if isinstance(data, list) else []:
        if not isinstance(os_window, dict) or os_window.get("wm_class") == "kittymux-float":
            continue                                     # a floating pane is listed under Floating, not as a tab
        for tab in os_window.get("tabs") or []:
            if not isinstance(tab, dict):
                continue
            wins = [w for w in tab.get("windows") or [] if isinstance(w, dict) and "palette-kit" not in str(w.get("cmdline")) and "kittens.runner" not in str(w.get("cmdline"))]
            if not wins or not isinstance(tab.get("id"), int):
                continue
            aw = active_pane(tab, wins)
            try:
                name, _tool = kittymux_agents.identify(aw)
                state, _why = kittymux_agents.tab_verdict(panes or {}, [w.get("id") for w in wins], aw.get("id"), name is not None, now, stale_after)
                marks = list(tab_logos(wins, aw))
            except Exception:
                name, state, marks = "", "", [""]
            raw = str(tab.get("title") or "")
            hidden = {str(w.get("title") or "") for w in tab.get("windows") or [] if isinstance(w, dict) and w not in wins}
            if not raw or raw in hidden:          # kitty names a tab after its active window: with the palette up, that is the palette
                raw = str(aw.get("title") or raw)
            cwd = str(aw.get("cwd") or "")
            commands = [p["cmdline"] for p in aw.get("foreground_processes") or () if isinstance(p, dict) and p.get("cmdline")]
            if not commands and aw.get("cmdline"):
                commands = [aw["cmdline"]]
            facts = kittymux_place.facts(cwd, kittymux_git.info(cwd)) if cwd else None
            title, project, path = kittymux_bartext.tab_name(raw, cwd, commands, name, facts, titles, wide)
            out.append({"os": os_window.get("id"), "id": tab["id"], "title": title or "tab", "cwd": cwd, "project": project,
                        "path": path, "panes": len(wins), "state": state, "agent": name or "",
                        "marks": marks, "windows": [w.get("id") for w in wins], "pid": pid,
                        "current": bool(tab.get("is_focused") or any(isinstance(w, dict) and w.get("id") == own_window for w in tab.get("windows") or []))})
    return out


# ── matching ──────────────────────────────────────────────────────────────────
def _haystack(it: dict) -> str:
    return " ".join((it["title"], it.get("words", ""), it["detail"], it["agent"], it["group"], it.get("section", ""),
                     "" if it["action"].get("op") == "rex-session" else it["right"])).lower()


def score(query: str, it: dict):
    """None when some word of the query is nowhere in the item; else a number, lower = better: a word that starts the title or any word beats
    one buried in the middle, and the title beats the details."""
    words = query.lower().split()
    if not words:
        return 0
    hay, title = _haystack(it), it["title"].lower()
    total = 0
    for w in words:
        i = hay.find(w)
        if i < 0:
            return None
        if title.startswith(w):
            total += 0
        elif f" {w}" in f" {title}":
            total += 1
        elif w in title:
            total += 2
        else:
            total += 3
    return total


def filter_items(items: list, query: str) -> list:
    """No query: the grouped list without its `extra` rows (the long tail of new agents and their split variants). A query: one flat list over EVERYTHING, best match first
    (ties keep the grouped order)."""
    q = (query or "").strip()
    if not q:
        return [it for it in items if not it.get("extra")]
    scored = [(s, i, it) for i, it in enumerate(items) if not it.get("rex_create") and (s := score(q, it)) is not None]
    if scored:
        return [it for _s, _i, it in sorted(scored, key=lambda x: (x[0], x[1]))]
    if _SESSION.fullmatch(q) and any(it.get("rex_create") for it in items):
        return [_item("Sessions", f"New session {q}", "Rex", ("+", "accent"), action={"op": "rex-create", "name": q})]
    return []


class Cursor:
    """The query and the picked row, with the keys' semantics (the kitten maps keys to these)."""

    def __init__(self):
        self.query, self.index, self.count, self.limit = "", 0, 0, 200

    def type(self, text: str) -> None:
        self.query += "".join(ch for ch in text if ch.isprintable())[:self.limit]
        self.query = self.query[:self.limit]
        self.index = 0

    def backspace(self) -> None:
        self.query = self.query[:-1]
        self.index = 0

    def clear(self) -> None:
        self.query, self.index = "", 0

    def move(self, delta: int) -> None:
        self.index = max(0, min(self.index + delta, max(0, self.count - 1)))


# ── the one door in: what `kittymux act` accepts ──────────────────────────────
def validate_action(obj, known_agents=(), *, in_kitty=False) -> dict | None:
    """A copy of `obj` shaped as one of the palette's actions, or None. `known_agents`: the agent names `spawn` may start."""
    if not isinstance(obj, dict):
        return None
    op = obj.get("op")
    num = lambda v: isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 2 ** 40          # noqa: E731
    if in_kitty and op in ("kept-on", "kept-off"):
        return {"op": op}
    if in_kitty and op == "kept-end":
        pid, start, block = obj.get("pid"), obj.get("start"), obj.get("block")
        return {"op": op, "pid": pid, "start": start, "block": block} if type(pid) is int and type(start) is int and pid > 1 and type(block) is str else None
    if in_kitty and op in ("port", "port-stop", "port-local"):
        n, wid = obj.get("port"), obj.get("window")
        if type(n) is not int or not 1 <= n <= 65535:
            return None
        if op == "port-local":
            return {"op": op, "port": n}
        if num(wid) and wid > 0:
            return {"op": op, "window": wid, "port": n}
        return None
    if op == "setup" and set(obj) == {"op", "name"}:
        import kittymux_setups
        return dict(obj) if kittymux_setups.valid_name(obj["name"]) else None
    if op == "save-setup" and set(obj) == {"op"}:
        return dict(obj)
    if (op == "fork" and set(obj) == {"op", "tree", "stamp"} and type(obj["tree"]) is bool
            and isinstance(obj["stamp"], str) and re.fullmatch("[a-f0-9]{64}", obj["stamp"])):
        return dict(obj)
    if op == "custom":
        import kittymux_custom
        if kittymux_custom.valid_name(obj.get("name")) and num(obj.get("tab")):
            if set(obj) == {"op", "name", "tab"} or (set(obj) == {"op", "name", "tab", "window"}
                    and obj["tab"] and num(obj["window"]) and obj["window"]):
                return dict(obj)
        return None
    if op == "project":
        import kittymux_projectcard
        return kittymux_projectcard.validate(obj)
    if op in ("rex-session", "rex-block", "rex-workspace", "rex-connect", "rex-forward-close"):
        R = _rex()
    if op == "rex-session" and R.valid_session_id(obj.get("id")) and R.valid_host_id(obj.get("host")):
        return {"op": op, "id": obj["id"], "host": obj["host"]}
    if op == "rex-block" and R.valid_target(obj.get("session_id"), obj.get("window_id"), obj.get("block_id"), allow_unplaced=True):
        return {k: obj[k] for k in ("op", "session_id", "window_id", "block_id")}
    if op == "rex-workspace" and R.valid_session_id(obj.get("id")) and R.valid_host_id(obj.get("host")):
        action = {"op": op, "host": obj["host"], "id": obj["id"]}
        if obj.get("empty") is True:
            if obj["host"] != "local":             # it would start a shell in a folder of this computer
                return None
            action["empty"] = True
        return action
    if op == "rex-create" and isinstance(obj.get("name"), str) and _SESSION.fullmatch(obj["name"]):
        return {"op": op, "name": obj["name"]}
    if op == "focus-tab" and num(obj.get("tab")):
        return {"op": op, "tab": obj["tab"]}
    if op == "session" and isinstance(obj.get("name"), str) and _SESSION.fullmatch(obj["name"]):
        return {"op": op, "name": obj["name"]}
    if op == "jump" and num(obj.get("pid")) and str(obj.get("w", "")).isdigit():
        out = {"op": op, "pid": obj["pid"], "w": str(obj["w"])}
        if isinstance(obj.get("ack"), str) and _ID.fullmatch(obj["ack"]):
            out["ack"] = obj["ack"]
        return out
    if op == "rex-event" and isinstance(obj.get("id"), str) and _ID.fullmatch(obj["id"]):
        return {"op": op, "id": obj["id"]}
    if op == "rex-connect" and R.valid_host_id(obj.get("host")) and obj["host"] != "local":
        return {"op": op, "host": obj["host"]}
    if op == "reopen" and isinstance(obj.get("key"), str) and _KEY.fullmatch(obj["key"]) and ".." not in obj["key"]:
        return {"op": op, "key": obj["key"]}
    if op == "spawn" and isinstance(obj.get("agent"), str) and _AGENT.fullmatch(obj["agent"]) and obj.get("where") in _WHERE:
        if known_agents and obj["agent"] not in known_agents:
            return None
        return {"op": op, "agent": obj["agent"], "where": obj["where"]}
    if op == "float-show" and num(obj.get("window")) and obj["window"] > 0:
        return {"op": op, "window": obj["window"]}
    if op == "theme-set" and isinstance(obj.get("name"), str):
        clean = _text(obj["name"], 80)
        if clean and clean == obj["name"].strip():
            return {"op": op, "name": clean}
    if op == "undo-close" and num(obj.get("id")) and obj["id"] > 0:
        return {"op": op, "id": obj["id"]}
    if op == "left-end" and num(obj.get("pid")) and obj["pid"] > 1 and num(obj.get("start")):
        return {"op": op, "pid": obj["pid"], "start": obj["start"]}
    if op == "theme-reset":
        return {"op": op}
    if op == "goto-cd" and isinstance(obj.get("path"), str):
        p = obj["path"].strip()
        if p.startswith("/") and len(p) <= 512 and "\x00" not in p and "\n" not in p and "\r" not in p:
            return {"op": op, "path": p}
    if op == "rex-forward-close" and R.valid_host_id(obj.get("host")) and R.valid_session_id(obj.get("session")):
        bid = obj.get("block")
        if isinstance(bid, str) and 1 <= len(bid) <= 96 and all(c.isalnum() or c in ":_-" for c in bid):
            return {"op": op, "host": obj["host"], "session": obj["session"], "block": bid}
    if op == "kitty" and isinstance(obj.get("id"), str) and obj["id"] in KITTY_ACTIONS:
        return {"op": op, "id": obj["id"]}
    if op == "run" and isinstance(obj.get("id"), str) and obj["id"] in ACTIONS:
        return {"op": op, "id": obj["id"]}
    if op == "usage":
        return {"op": op}
    return None


# ── the view ──────────────────────────────────────────────────────────────────
def list_lines(items: list, query: str, gap: bool = False) -> int:
    """How many list lines `view` would lay out for everything that matches: the card is sized to this."""
    shown = filter_items(items, query)
    if (query or "").strip():
        return len(shown)
    groups = len({it["group"] for it in shown})
    sections = sum(bool(it.get("section")) and (i == 0 or it.get("section") != shown[i - 1].get("section"))
                   for i, it in enumerate(shown))
    return len(shown) + groups + sections + sum(bool(it.get("aside")) for it in shown) + (max(0, groups - 1) if gap else 0)


class PaletteView(NamedTuple):
    lines: list            # the list region, one Line per row, each exactly `cols` wide
    hits: list             # [(y, index into the filtered items)] for the item rows
    scroll: int
    count: int


DETAIL_MAX = 22                   # a folder after a tab's name: `t3-f159fd72-983b1ea757bb0654` reads `t3-f159fd72-…757bb0654`


def middle(text: str, limit: int) -> str:
    """`text` cut in the middle to `limit` characters: a folder keeps how it starts and how it ends."""
    text = text or ""
    if limit < 5 or len(text) <= limit:
        return text
    head = (limit - 1) // 2 + 1
    return text[:head] + "…" + text[len(text) - (limit - 1 - head):]


_MODS = {"ctrl": "⌃", "alt": "⌥", "opt": "⌥", "shift": "⇧", "super": "⌘", "cmd": "⌘"}
_MOD_LABELS = {"ctrl": "Ctrl", "alt": "Alt", "opt": "Alt", "shift": "Shift", "super": "Super", "cmd": "Super"}
_KEY_LABELS = {"enter": "Enter", "return": "Enter", "space": "Space", "up": "↑", "down": "↓", "left": "←", "right": "→",
               "tab": "Tab", "escape": "Esc", "backspace": "Bksp", "comma": ",", "period": ".", "slash": "/",
               "minus": "-", "equal": "=", "semicolon": ";", "backslash": "\\", "bracketleft": "[", "bracketright": "]",
               "grave_accent": "`", "page_up": "PgUp", "page_down": "PgDn", "home": "Home", "end": "End"}


def chord_label(hint: str) -> str:
    """`ctrl+alt+shift+g` -> `Ctrl Alt Shift G`; non-chords returned unchanged."""
    raw = (hint or "").strip()
    if not raw:
        return ""
    steps = raw.split(">")
    if len(steps) > 1 and all(steps):                      # one after the other
        return ", ".join(chord_label(step) for step in steps)
    rest, mods = raw.lower(), []
    while "+" in rest[1:] and rest.split("+", 1)[0] in _MOD_LABELS:
        mod, rest = rest.split("+", 1)
        mods.append(_MOD_LABELS[mod])
    if not mods or not rest:
        return hint
    if rest in _KEY_LABELS:
        key = _KEY_LABELS[rest]
    elif re.fullmatch(r"f\d+|[a-z]", rest):
        key = rest.upper()
    else:
        key = rest
    return " ".join(mods + [key])


def chord_glyphs(hint: str) -> str:
    """`ctrl+alt+shift+j` as Rex prints a shortcut, `⌃⌥⇧J`: a hint that is not a chord is returned unchanged."""
    rest, mods = (hint or "").strip(), ""
    while "+" in rest[1:] and rest.split("+", 1)[0] in _MODS:
        mod, rest = rest.split("+", 1)
        mods += _MODS[mod]
    if not mods or not rest:
        return hint
    named = {"enter": "↩", "return": "↩", "space": "␣", "up": "↑", "down": "↓", "left": "←", "right": "→", "tab": "⇥",
             "escape": "⎋", "backspace": "⌫", "comma": ",", "period": ".", "slash": "/", "minus": "-", "equal": "="}
    if rest not in named and re.fullmatch(r"f\d+|[a-z](?:(?: ?/ ?|, | )[a-z])*", rest):          # `c / v`, `p, n`: every letter alike
        rest = rest.upper()
    return mods + named.get(rest, rest)


def match_spans(text: str, query: str) -> list:
    """[(piece, matched)] covering `text`: where the query's words occur in it (any case), the way Rex lights what you typed."""
    words = [w for w in (query or "").lower().split() if w]
    if not words or not text:
        return [(text or "", False)]
    low, hit = text.lower(), [False] * len(text)
    for w in words:
        i = low.find(w)
        while i >= 0:
            for k in range(i, min(len(text), i + len(w))):
                hit[k] = True
            i = low.find(w, i + len(w))
    out, start = [], 0
    for k in range(1, len(text) + 1):
        if k == len(text) or hit[k] != hit[start]:
            out.append((text[start:k], hit[start]))
            start = k
    return out


def _mark(kit: U.Kit, it: dict, bg: int) -> list:
    """An agent's own mark in one ink; a tab's state when it asks for you or failed. An action is only its words."""
    U = _ui()
    glyph, tone = it["mark"]
    agent = kittymux_agents.AGENTS.get(it["agent"])
    state = [U.S(glyph + "  ", kit.ink(kit.tone(tone), bg), bg)] if (it.get("project_state") or it.get("away_state")) and glyph else []
    if agent is not None and agent.glyph:
        return [U.S(agent.glyph + "  ", kit.ink(kit.p.muted, bg), bg)] + state
    if state:
        return state
    if it["group"] in ("Needs you", "Tabs", "Sessions") and tone in ("warm", "hot"):
        return [U.S(glyph + "  ", kit.ink(kit.tone(tone), bg), bg)]
    return []


METER = 10
AWAY_DETAIL_MAX = 48
LOAD_SLOT = 14


def _row(kit: U.Kit, it: dict, selected: bool, cols: int, query: str = "", over=False) -> list:
    """One row in text cells: the mark, the title (what you typed in full ink, the rest quiet), its detail, and at the right the
    meter, the switch or the shortcut. The picked row is a lighter surface."""
    U = _ui()
    p = kit.p
    bg = T.blend(p.text, p.bar, 0.14 if selected else 0.07) if selected or over else p.bar
    left = [U.S("  ", None, bg)] + _mark(kit, it, bg)
    for piece, hit in match_spans(it["title"], query):
        left.append(U.S(piece, kit.ink(p.faint if it.get("disabled") else p.text if hit or not query else p.muted, bg), bg, bold=hit))
    project = it.get("project") if it["group"] in ("Needs you", "Tabs") else ""
    if it["detail"] and it["detail"] != project:
        limit = AWAY_DETAIL_MAX if it.get("away_state") else DETAIL_MAX
        left.append(U.S("  " + middle(it["detail"], limit), kit.ink(p.faint, bg, 3.0), bg))
    right = [U.S("●", int(h[1:], 16), bg) for h in list(it.get("swatches") or ())[:4] if isinstance(h, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", h)]
    if it.get("meter") is not None:
        n = max(0, min(METER, round(it["meter"] * METER / 100)))
        tone = {"hot": p.alert, "warm": p.accent}.get(it.get("tone"), p.text)
        right += [U.S("━" * n, tone, bg), U.S("━" * (METER - n) + " ", T.blend(p.text, bg, 0.2), bg)]
    if it.get("toggle") is not None:
        right.append(U.S("on" if it["toggle"] else "off", kit.ink(p.text if it["toggle"] else p.faint, bg, 3.0), bg))
    elif it.get("away_state") and it["right"]:
        right.append(U.S(it["right"], kit.ink(kit.tone(it["mark"][1]), bg), bg))
    elif project:
        right.append(U.S(project, kit.ink(p.muted, bg, 3.0), bg))
    elif it["right"] and not (query and it.get("section")):
        fmt = chord_label if it.get("icon") else chord_glyphs
        right.append(U.S(fmt(it["right"]), kit.ink(p.muted if it.get("icon") else p.faint, bg, 3.0), bg))
    if it.get("sub") and not it.get("icon"):
        right.append(U.S(" ›", kit.ink(p.faint, bg, 3.0), bg))
    tail = right + [U.S("  ", None, bg)]
    rw = U.line_cells(tail, kit.cells)
    if it.get("load") and U.line_cells(left, kit.cells) + max(kit.cells(it["load"]), LOAD_SLOT) + rw + 4 <= cols:      # else the row's own words need the room
        tail = [U.S(it["load"] + ("   " if right else ""), kit.ink(p.faint, bg, 3.0), bg)] + tail
    # A tab's project, an away status and an action's key stay; elsewhere the right column goes first (a running pane's state is on the left).
    if (project or it.get("icon") or it.get("away_state")) and right and cols - rw >= 16 and U.line_cells(left, kit.cells) + rw + 1 > cols:
        left = kit.fit_line(left, cols - rw - 2, bg)
    return kit.spread(left, tail, cols, bg)


def rows_of(items: list, query: str, gap: bool = False) -> list:
    """What the list shows, top to bottom: ("header", text) | ("gap", "") | ("item", index into the filtered items). A query is
    one ranked list without headers."""
    shown = filter_items(items, query)
    if (query or "").strip():
        return [("item", i) for i in range(len(shown))]
    flat, last, section = [], None, None
    for i, it in enumerate(shown):
        if it["group"] != last:
            if gap and last is not None:
                flat.append(("gap", ""))              # text cells: a blank line between groups
            if it["group"]:
                flat.append(("header", it["group"]))
            last = it["group"]
        if it.get("section") and it["section"] != section:
            flat.append(("header", it["section"]))
        section = it.get("section")
        flat.append(("item", i))
        if it.get("aside"):
            flat.append(("note", it["aside"]))
    return flat


def view(items: list, query: str, index: int, scroll: int, cols: int, rows: int, kit: U.Kit, gap: bool = False, hot=None) -> PaletteView:
    """The list region for `rows` lines. With no query the groups get their headers; with one it is a flat ranked list. Never raises."""
    U = _ui()
    p = kit.p
    cols, rows = max(8, int(cols)), max(1, int(rows))
    shown = filter_items(items, query)
    index = max(0, min(int(index), max(0, len(shown) - 1)))
    flat = rows_of(items, query, gap)
    pos = next((n for n, (kind, v) in enumerate(flat) if kind == "item" and v == index), 0)
    scroll = max(0, min(int(scroll), max(0, len(flat) - rows)))
    if pos < scroll:
        scroll = pos
    elif pos >= scroll + rows:
        scroll = pos - rows + 1
    if pos == scroll + 0 and scroll > 0 and flat[scroll - 1][0] == "header":
        scroll -= 1                                      # keep a group's header with its first picked row
    if scroll > 0 and flat[scroll][0] == "gap":
        scroll += 1 if pos > scroll else 0               # never open the view on a blank line
    lines, hits = [], []
    for y, (kind, v) in enumerate(flat[scroll:scroll + rows]):
        if kind == "gap":
            lines.append(kit.blank(cols, p.bar))
        elif kind in ("header", "note"):
            lines.append(kit.fit_line([U.S(f"  {v}", kit.ink(p.faint, p.bar, 3.0), p.bar)], cols, p.bar))      # Rex: a quiet label
        else:
            lines.append(_row(kit, shown[v], v == index, cols, query, over=v == hot))
            hits.append((y, v))
    while len(lines) < rows:
        lines.append(kit.blank(cols, p.bar))
    return PaletteView(lines, hits, scroll, len(shown))
