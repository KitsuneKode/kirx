"""The palette's pages that are not commands: usage, inbox, one request, settings, keys. Pure: data in, palette items out
(kittymux_palette's shape). Beside a title and a right-hand text an item may carry `meter` (0-100, with `tone`), `toggle` (on or
off) and `help` (one line shown at the foot while the row is picked)."""
from __future__ import annotations

import time

import kittymux_agents
import kittymux_answer
import kittymux_meters as M
import kittymux_palette as P
import kittymux_place
import kittymux_switches as SW

PERIOD = {"5h": "5 hours", "day": "Today", "today": "Today", "wk": "Week", "week": "Week", "mo": "Month", "cap": "Limit"}
STALE_S = 3600.0
TITLES = {"activity": "Activity", "inbox": "Inbox", "request": "Request", "usage": "Usage", "settings": "Settings", "keys": "Keys",
          "themes": "Themes", "goto": "Go to folder", "forwards": "Port forwards"}
EMPTY = {"activity": "No agent is running.", "inbox": "Nothing needs you.", "usage": "No usage data yet.", "forwards": "No port is forwarded.",
         "request": "This request is gone."}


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
        for m in M.meters(prov, None, None):
            label = PERIOD.get(str(m.get("label") or "").lower(), str(m.get("label") or "").capitalize())
            if m["kind"] == "quota":
                back = f"back in {span(m['rem_s'])}" if m.get("rem_s") is not None else ""
                add(label or "Limit", old or back, f"{round(m['pct'])}%", meter=m["pct"], tone="muted" if m.get("clock") else ("hot" if m["pct"] >= 100 else "warm" if m["pct"] >= 80 else "calm"))
            elif m["kind"] == "counter":
                add(label or "Used", " · ".join(m.get("chips") or []), _amount(m))
            elif m["kind"] == "spend" and m.get("text"):
                add("Spent", m["text"])
            elif m["kind"] == "state" and m.get("tone") in ("warm", "hot"):
                add(m.get("text") or label)
        if not any(it["group"] == group for it in out):
            add("Nothing used yet", old)
    return out


def _event(ev: dict, now: float) -> dict:
    agent = str(ev.get("agent") or "")
    urgent = ev.get("severity") == "needs-you"
    body = kittymux_place.clean(str(ev.get("body") or ev.get("title") or ""))
    who = kittymux_agents.product_label(agent) if agent in kittymux_agents.AGENTS else (agent.title() or "Agent")
    act = {}
    if isinstance(ev.get("pid"), int) and str(ev.get("window", "")).isdigit():
        act = {"op": "jump", "pid": ev["pid"], "w": str(ev["window"]), "ack": str(ev.get("id") or "")}
    it = P._item("Needs you" if urgent else "Finished", body or who, str(ev.get("tab") or ""), ("!", "warm") if urgent else ("✓", "calm"), agent,
                 span(now - ev["ts"]) if M.num(ev.get("ts")) else "", act)
    it.update(brand=True, event=ev, help="Tab reads the whole request" if kittymux_answer.can_allow_deny(ev) else "")
    return it


def inbox(events, now: float | None = None) -> list:
    """What you have not seen yet, what needs you first, newest first."""
    now = time.time() if now is None else now
    unread = [e for e in events or [] if isinstance(e, dict) and e.get("status") == "unread"]
    unread.sort(key=lambda e: (e.get("severity") != "needs-you", -(M.num(e.get("ts")) or 0)))
    return [_event(e, now) for e in unread]


def request(ev: dict, width: int = 64) -> list:
    """One agent's whole request, then what you can do about it. Opening its pane is first: an answer is never one key away."""
    who = _event(ev, 0)
    out = [dict(P._item("Asks", ""), title=(kittymux_answer.CONTINUED if more else "") + line, mono=True)      # as drawn: not one space changes
           for more, line in kittymux_answer.request_lines(str(ev.get("body") or ""), width)]
    out.append(P._item("Answer", "Open its pane", "", action=who["action"]))
    if kittymux_answer.can_allow_deny(ev):
        out.append(P._item("Answer", "Allow", "", action={"op": "answer", "how": "allow"}))
        out.append(P._item("Answer", "Deny", "", action={"op": "answer", "how": "deny"}))
    return out


def settings(sdir: str | None = None, env=None, asking: str = "") -> list:
    """Every switch as one row. `asking`: the id of a risky one just picked, which says what it does before a second Enter turns it on."""
    out = []
    for group, switches in SW.by_group():
        for sw in switches:
            on, where, what = SW.resolve(sw.id, sdir, env)
            it = P._item(group, sw.label, f"set by {what}" if where == "env" else "", action={"op": "toggle", "id": sw.id})
            it.update(toggle=on, help=(f"{sw.consequence} Enter again turns it on." if asking == sw.id else sw.help))
            out.append(it)
    return out


def keys(sections) -> list:
    """`sections`: [(heading, [(chord, what it does)])] (kittymux_keysheet)."""
    return [P._item(P._text(head, 40), desc, "", right=chord) for head, rows in sections for chord, desc in rows]
