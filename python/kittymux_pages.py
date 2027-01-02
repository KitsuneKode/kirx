"""The palette's pages that are not commands: usage, inbox, one request, settings, keys. Pure: data in, palette items out
(kittymux_palette's shape). Beside a title and a right-hand text an item may carry `meter` (0-100, with `tone`), `toggle` (on or
off) and `help` (one line shown at the foot while the row is picked)."""
from __future__ import annotations

import time
from typing import NamedTuple

import kittymux_agents
import kittymux_answer
import kittymux_inbox
import kittymux_kept as K
import kittymux_meters as M
import kittymux_palette as P
import kittymux_place
import kittymux_switches as SW
from kittymux_modal import ALIAS  # noqa: F401 (the card reads it here)

PERIOD = {"5h": "5 hours", "day": "Today", "today": "Today", "wk": "Week", "week": "Week", "mo": "Month", "cap": "Limit"}
STALE_S = 3600.0


class Page(NamedTuple):
    title: str                 # beside the search field; "" on the palette itself
    hint: str                  # the empty field's words
    keys: str = "Enter opens it"      # at the foot, right
    empty: str = "Nothing here."


PAGES = {
    "palette": Page("", "Search tabs, agents and actions", ""),
    "activity": Page("Activity", "Search", "Enter goes there", "No agent is running."),
    "request": Page("Request", "", "", "This request is gone."),
    "usage": Page("Usage", "Search", "", "No usage data yet."),
    "settings": Page("Settings", "Search", "Enter switches it"),
    "keys": Page("Keys", "Search", ""),
    "themes": Page("Themes", "Search", "Tab dark, light · Enter uses it"),
    "projects": Page("Projects", "Search", ""),
    "project": Page("", "", ""),
    "folders": Page("Open a folder", "Search", "→ opens · ← goes up · Enter starts"),
    "goto": Page("Go to folder", "Search", "→ opens · ← goes up · Enter goes there"),
    "running": Page("Still running", "Search", "Enter opens it    Delete ends it", "Nothing runs without a window."),
    "forwards": Page("Port forwards", "Type a port", "Enter Open    Delete Stop    Esc Close", "No ports are forwarded."),
    "tab": Page("", "Search", "", "This tab is gone."),
    "session": Page("Rex session", "Search", "Enter opens it"),
}


def span(seconds) -> str:
    """4d 19h / 3h 50m / 9m / now."""
    s = M.num(seconds)
    if s is None:
        return ""
    m = int(s // 60)
    d, h, mm = m // 1440, m % 1440 // 60, m % 60
    if d:
        return f"{d}d {h}h" if h else f"{d}d"
    if h:
        return f"{h}h {mm}m" if mm else f"{h}h"
    return f"{mm}m" if mm else "now"


def _amount(meter: dict) -> str:
    v = M.num(meter.get("value"))
    if v is None:
        return ""
    n = M._short(v) if v >= 1000 else str(int(v))
    return f"{n} {'tokens' if meter.get('unit') == 'tok' else meter.get('unit') or ''}".strip()


def usage(data, now: float | None = None) -> list:
    """One group per provider, one row per limit: how much is used, and when it comes back."""
    now = time.time() if now is None else now
    out = []
    for prov in (data.get("providers") if isinstance(data, dict) else None) or []:
        if not isinstance(prov, dict):
            continue
        s = M.summary(prov)
        name = s["name"]
        group = kittymux_agents.product_label(name) if name in kittymux_agents.AGENTS else name.title()
        add = lambda title, detail="", right="", **extra: out.append(dict(P._item(group, title, detail, ("·", "muted"), "", right), **extra))
        if s["status"] == "missing":
            continue
        if s["status"] in ("error", "empty", "pending"):
            add({"error": "Could not be read", "empty": "Nothing used yet", "pending": "Reading…"}[s["status"]],
                kittymux_place.clean(str(prov.get("err") or ""))[:60] if s["status"] == "error" else "")
            continue
        sample = M.num(prov.get("sample_ts"))
        old = f"as of {span(now - sample)} ago" if sample and now - sample >= STALE_S else ""
        for m in M.meters(prov):
            label = PERIOD.get(str(m.get("label") or "").lower(), str(m.get("label") or "").capitalize())
            if m["kind"] == "quota":
                back = f"back in {span(m['rem_s'])}" if m.get("rem_s") is not None else ""
                add(label or "Limit", old or back, f"{round(m['pct'])}%", meter=m["pct"], tone="muted" if m.get("clock") else ("hot" if m["pct"] >= 100 else "warm" if m["pct"] >= 80 else "calm"))
            elif m["kind"] == "counter":
                add(label or "Used", " · ".join(m.get("chips") or []), _amount(m))
            elif m["kind"] == "spend" and m.get("text"):
                add("Spent", m["text"])
            elif m["kind"] == "state" and m.get("tone") in ("warm", "hot"):
                text = str(m.get("text") or "")
                add(label, text) if text.startswith("hit ") else add(text or label)      # "hit 6d ago" is about the limit, not a title
        if not any(it["group"] == group for it in out):
            add("Nothing used yet", old)
    return out


def request(ev: dict, width: int = 56, room: int = 99) -> list:
    """One agent's whole request, then what you can do about it. Opening its pane is first: an answer is never one key away, and
    none is offered when the request does not fit `room` rows, so you never allow what you could not see."""
    lines = kittymux_answer.request_lines(str(ev.get("body") or ev.get("title") or ""), width, P.wide)
    out = [dict(P._item("", ""), title=(kittymux_answer.CONTINUED if more else "") + line, mono=True) for more, line in lines]      # as drawn: not one space changes
    go = kittymux_inbox.action(ev)
    out.append(P._item("Answer", "Go to its pane", "", action=go))
    if kittymux_answer.can_allow_deny(ev) and len(out) + 2 <= room:
        out.append(P._item("Answer", "Allow", "", action={"op": "answer", "how": "allow"}))
        out.append(P._item("Answer", "Deny", "", action={"op": "answer", "how": "deny"}))
    else:
        out[-1]["help"] = kittymux_answer.jump_only_reason(ev)
    return out


def settings(sdir: str | None = None, env=None, asking: str = "") -> list:
    """Every switch as one row. `asking`: the id of a risky one just picked, which says what it does before a second Enter turns it on."""
    out = []
    for group, switches in SW.by_group():
        for sw in switches:
            on, where, what = SW.resolve(sw.id, sdir, env)
            missing = K.lacking(env) if sw.id == "rex-persist" and on else ""
            it = P._item(group, sw.label, f"set by {what}" if where == "env" else missing[:1].upper() + missing[1:], action={"op": "toggle", "id": sw.id})
            it.update(**({"right": SW.label(sw.id, SW.choice(sw.id, sdir, env)[0])} if sw.choices else {"toggle": on}), help=(f"{sw.consequence} Enter again turns it on." if asking == sw.id else sw.help))
            out.append(it)
    return out


def keys(sections) -> list:
    """`sections`: [(heading, [(chord, what it does)])] (kittymux_keysheet)."""
    return [P._item(P._text(head, 40), desc[:1].upper() + desc[1:], "", right=chord) for head, rows in sections for chord, desc in rows]


def menu_items(title, tab_id, sections):
    """Dividers belong to the first item of a section, so the keyboard never lands on one."""
    import kittymux_tabactions
    keys = kittymux_tabactions.shortcuts()
    result = []
    for section in sections:
        first = True
        for item in section:
            if not item:
                continue
            label, action = item
            row = P._item(title, label, "", right=keys.get(action, ""), action={"op": "tab", "do": action, "tab": tab_id})
            row.update(divider=bool(result) and first, danger=action in ("close", "others", "all", "close-pane"))
            result.append(row)
            first = False
    return result


def tab(got: dict) -> list:
    """The slow and fast tab menus share the same choices and keys."""
    if not got:
        return []
    return sidebar_menu(got)


def sidebar_menu(got: dict, *, pane=False) -> list:
    """One place for tab and pane groups. Restore and user actions belong before the close group."""
    if pane:
        floating = got["floating"]
        groups = [
            [("Split right", "split"), ("Split down", "down"),
             got["float"] and ("Return to layout" if floating else "Float", "float"),
             got["zoom"] and ("Maximise", "zoom"), floating and ("Minimise", "minimise")],
            [got["folder"] and ("Copy folder path", "copy")],
        ]
        closing = [("Close pane", "close-pane")]
    else:
        groups = [
            [("Rename…", "rename"), ("Split right", "split"), ("Split down", "down"),
             got.get("detach") and ("Open in its own window", "detach")],
            [got.get("unread") and ("Mark as read", "read"), ("Unmute" if got["muted"] else "Mute", "mute"),
             got.get("folder") and ("Copy folder path", "copy")],
        ]
        closing = [got.get("others") and ("Close other tabs", "others"), ("Close", "close")]
    return menu_items(got["title"], got["id"], [*groups, closing])
