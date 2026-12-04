"""tabs.json → panel rows (pure).

The docked panel is outside the kitties it lists: every row keeps the kitty pid
and the window id together, because window and tab numbers repeat between two
kitty processes. This module only shapes data; it never reads a file itself and
never talks to kitty.
"""
from __future__ import annotations

import json

import kittymux_agents
import kittymux_deck as deck
import kittymux_palette
import kittymux_target
import kittymux_titles

PANEL_CLASS = "kittymux-panel"
_STATES = {"working", "waiting", "done", "idle", "limited", "error"}
_KINDS = {"pane", "dock", "overlay"}


def _pid(value):
    return int(value) if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _wid(value):
    try:
        out = int(value)
    except (TypeError, ValueError):
        return None
    return out if out > 0 and not isinstance(value, bool) else None


def excluded_window(window: dict, own_pid: int = 0) -> bool:
    """True for the docked panel's own kitty: it is chrome, never a row."""
    if not isinstance(window, dict):
        return True
    pid = _pid(window.get("kitty_pid"))
    raw_class = window.get("wm_class") or ""
    wm_class = str(raw_class)
    is_panel = wm_class == PANEL_CLASS or (isinstance(raw_class, (tuple, list)) and PANEL_CLASS in raw_class)
    return is_panel or (pid is not None and own_pid and pid == int(own_pid))


def live_windows(doc: dict, own_pid: int = 0, alive=None) -> list:
    """The document's live, non-panel OS windows. `alive(pid)` is injectable."""
    out = []
    for window in (doc or {}).get("windows") or []:
        if not isinstance(window, dict):
            continue
        pid = _pid(window.get("kitty_pid"))
        if pid is None or excluded_window(window, own_pid):
            continue
        try:
            if alive is not None and not alive(pid):
                continue
        except Exception:
            continue
        out.append(window)
    return out


def _members(tab: dict, pid: int) -> tuple:
    out = []
    for member in tab.get("members") or []:
        if not isinstance(member, dict):
            continue
        wid = _wid(member.get("window_id"))
        if wid is None:
            continue
        kind = member.get("kind") if member.get("kind") in _KINDS else "pane"
        kid = str(member.get("kid") or "")
        if not kittymux_target.KID.fullmatch(kid):
            kid = ""
        ident = str(member.get("id") or "")
        if not kittymux_target.ADDR.fullmatch(ident):
            ident = kittymux_target.address(pid, wid)
        agent = str(member.get("agent") or "").strip().lower()
        state = str(member.get("state") or "")
        out.append({"window_id": wid, "active": bool(member.get("active")), "kind": kind,
                    "kid": kid, "title": str(member.get("title") or "")[:160], "id": ident,
                    "agent": agent if agent in kittymux_agents.AGENTS else "",
                    "state": state if state in _STATES else "", "muted": bool(member.get("muted"))})
    return tuple(out)


def _target(pid: int, tab: dict, members: tuple):
    """(validated jump action, target window id), or (None, 0)."""
    panes = [m for m in members if m["kind"] == "pane"]
    action = kittymux_palette.validate_action(tab.get("action"))
    if action and action.get("pid") == pid:
        wid = _wid(action.get("w"))
        # a row from an older kitty (tabs.json v1: no `members`) keeps its own validated jump: an upgrade must not hide it
        if wid is not None and (not members or any(m["window_id"] == wid for m in panes)):
            return action, wid
    chosen = next((m for m in panes if m["active"]), panes[0] if panes else None)
    if chosen is None:
        return None, 0
    return {"op": "jump", "pid": pid, "w": str(chosen["window_id"])}, chosen["window_id"]


def row_from_tab(window: dict, tab: dict, tidy: bool = True):
    """One tabs.json tab as a RowData, or None when it cannot name a live jump target."""
    if not isinstance(window, dict) or not isinstance(tab, dict):
        return None
    pid = _pid(window.get("kitty_pid"))
    tid = _wid(tab.get("tab_id"))
    if pid is None or tid is None:
        return None
    members = _members(tab, pid)
    action, target = _target(pid, tab, members)
    if action is None:
        return None
    agent = str(tab.get("agent") or "").strip().lower()
    spec = kittymux_agents.AGENTS.get(agent)
    state = str(tab.get("state") or "")
    if state not in _STATES:
        state = ""
    project = str(tab.get("project") or "")
    raw = str(tab.get("title") or "")
    try:
        shown = kittymux_titles.tidy(raw, agent, project).text if tidy else raw
    except Exception:
        shown = raw
    pane_members = tuple(m for m in members if m["kind"] == "pane")
    pane_rows = tuple(deck.PaneData(win_id=m["window_id"], glyph=(kittymux_agents.AGENTS[m["agent"]].glyph if m["agent"] in kittymux_agents.AGENTS else ""),
                                    agent=m["agent"], state=m["state"], title=m["title"], active=bool(m["active"]), muted=bool(m["muted"]))
                      for m in pane_members)
    active_member = next((m for m in pane_members if m["window_id"] == target), None)
    progress = tab.get("progress")
    fraction = float(progress) if isinstance(progress, (int, float)) and not isinstance(progress, bool) and 0 <= progress <= 1 else None
    osc = ("set", round(fraction * 100)) if fraction is not None else None
    osw = _wid(window.get("os_window_id")) or 0
    unique_tab = pid * 2 ** 32 + (osw & 0xFFFF) * 2 ** 16 + (tid & 0xFFFF)   # kitty ids repeat across kitties; row keys must not
    question = tab.get("question") if isinstance(tab.get("question"), str) else ""
    rex_sessions = tuple(dict.fromkeys(
        str(s) for s in (tab.get("rex_sessions") or ()) if isinstance(s, str) and s
    ))
    rex_backed = bool(tab.get("rex_backed") or rex_sessions)
    return deck.RowData(
        tab_id=unique_tab, win_id=target, session=str(window.get("session") or ""), title=shown or raw, raw_title=raw,
        glyph=spec.glyph if spec else "", agent=agent, branch=str(tab.get("branch") or ""), cwd=str(tab.get("cwd") or ""),
        panes=len(pane_members) or int(tab.get("panes") or 1), status=state, current=bool(window.get("focused") and tab.get("active")),
        pane_rows=pane_rows, win_ids=tuple(m["window_id"] for m in pane_members), progress=osc,
        muted=bool(tab.get("muted")), kitty_pid=pid, source_tab_id=tid, os_window_id=osw,
        project=project, question=question, msg=question,
        limit_reset=tab.get("limit_reset") if isinstance(tab.get("limit_reset"), (int, float)) and not isinstance(tab.get("limit_reset"), bool) else None,
        needs_you=bool(tab.get("needs_you")), action=action, id=str(tab.get("id") or (active_member or {}).get("id") or ""),
        kid=str(tab.get("kid") or (active_member or {}).get("kid") or ""), members=members,
        agent_window=_wid(tab.get("agent_window")), progress_fraction=fraction,
        rex_backed=rex_backed, rex_session=rex_sessions[0] if rex_sessions else "", rex_sessions=rex_sessions)


def rows_from_document(doc: dict, own_pid: int = 0, alive=None, tidy: bool = True):
    """(rows, current_session): every live kitty's tabs, in each OS window's tab order."""
    rows = []
    current_session = ""
    for window in live_windows(doc, own_pid, alive):
        for tab in window.get("tabs") or []:
            row = row_from_tab(window, tab, tidy=tidy)
            if row is None:
                continue
            rows.append(row)
            if row.current:
                current_session = row.session
    return rows, current_session


def jump_argv(kittymux_bin: str, row, window_id=None) -> list:
    """`kittymux act JSON` for a row (or one of its panes), as an argv list."""
    pid = _pid(getattr(row, "kitty_pid", 0))
    wid = _wid(window_id) or _wid(getattr(row, "win_id", 0))
    if pid is None or wid is None:
        return []
    payload = kittymux_palette.validate_action({"op": "jump", "pid": pid, "w": str(wid)})
    if payload is None:
        return []
    return [str(kittymux_bin), "act", json.dumps(payload, separators=(",", ":"))]


def mute_argvs(kittymux_bin: str, row, muted: bool) -> list:
    """One `mute_argv` per agent pane of the row's tab: muting a tab quiets every agent in it, as the panel always did
    (a second agent in the same tab kept notifying, and the summary's badge came back on the next refresh)."""
    pid = _pid(getattr(row, "kitty_pid", 0))
    wids = [m["window_id"] for m in (getattr(row, "members", ()) or ()) if m.get("kind") == "pane" and m.get("agent")]
    if pid is None or not wids:
        one = mute_argv(kittymux_bin, row, muted)
        return [one] if one else []
    verb = "mute" if muted else "unmute"
    return [[str(kittymux_bin), verb, "--pid", str(pid), "--window", str(w)] for w in dict.fromkeys(wids)]


def mute_argv(kittymux_bin: str, row, muted: bool) -> list:
    """`kittymux mute|unmute --pid P --window W` for the row's own kitty."""
    pid = _pid(getattr(row, "kitty_pid", 0))
    wid = _wid(getattr(row, "agent_window", None)) or _wid(getattr(row, "win_id", 0))
    if pid is None or wid is None:
        return []
    return [str(kittymux_bin), "mute" if muted else "unmute", "--pid", str(pid), "--window", str(wid)]
