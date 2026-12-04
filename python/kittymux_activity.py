"""Rex's View Activity (pure): every agent in every kitty, as palette items, by priority (Needs you → Working → Done → Idle) or by session.

Input is what `kittymux activity --json` prints: the live agent windows across every kitty ({pid, w, agent, state, tab, cwd, session}) and the
unread inbox events ({id, pid, w, severity, t}). An event says how long an agent has waited, and that a finished run is still unseen. Every item
jumps to its agent (`{"op": "jump", pid, w}`, which `kittymux act` validates again) and marks its event read. Text from tabs is untrusted: it is
cleaned (kittymux_palette._item) before it is drawn."""
from __future__ import annotations

import kittymux_palette as P

PRIORITY = (("Needs you", ("waiting", "limited", "error")), ("Working", ("working",)), ("Done", ("done",)), ("Idle", ("idle", "")))
STATE_WORD = {"waiting": "waiting", "limited": "limited", "error": "error", "working": "working", "done": "done", "idle": "", "": ""}
TONE = {"waiting": "warm", "limited": "warm", "error": "hot", "working": "work", "done": "calm"}
GLYPH = {"waiting": "◆", "limited": "⊘", "error": "✕", "working": "◐", "done": "✓", "idle": "·", "": "·"}
NO_SESSION = "No session"
MODES = ("priority", "session")


def _age(seconds: float) -> str:
    s = max(0, int(seconds))
    return "now" if s < 60 else f"{s // 60}m" if s < 3600 else f"{s // 3600}h" if s < 86400 else f"{s // 86400}d"


def _num(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 2 ** 40


def _rank(state: str) -> int:
    return next((i for i, (_g, states) in enumerate(PRIORITY) if state in states), len(PRIORITY))


def items(windows, events, now: float, by: str = "priority") -> list:
    """Palette items for the activity card, in the order it lists them."""
    unread: dict = {}
    for e in events if isinstance(events, list) else []:
        if not isinstance(e, dict) or not str(e.get("pid", "")).isdigit() or not str(e.get("w", "")).isdigit():
            continue
        key = (str(e["pid"]), str(e["w"]))                    # the inbox keeps the window number as text
        if key not in unread or float(e.get("t", 0) or 0) < float(unread[key].get("t", 0) or 0):
            unread[key] = e                                   # the oldest unread event: how long it has waited
    rows = []
    for w in windows if isinstance(windows, list) else []:
        if not isinstance(w, dict) or not _num(w.get("pid")) or not _num(w.get("w")):
            continue
        state = w.get("state") if w.get("state") in STATE_WORD else ""
        ev = unread.get((str(w["pid"]), str(w["w"])))
        if ev is not None and state in ("idle", "") and ev.get("severity") != "needs-you":
            state = "done"                                    # finished while you were away, and not looked at yet
        session = P._text(w.get("session"), 64)
        word = STATE_WORD[state]
        age = _age(now - float(ev.get("t") or now)) if ev is not None and state in ("waiting", "limited", "error", "done") else ""
        action = {"op": "jump", "pid": w["pid"], "w": w["w"]}
        if ev is not None and isinstance(ev.get("id"), str):
            action["ack"] = ev["id"]
        folder = P._text(w.get("cwd"), 200).rstrip("/").rsplit("/", 1)[-1]
        group = next(g for g, states in PRIORITY if state in states) if by != "session" else (session or NO_SESSION)
        detail = " · ".join(x for x in (folder, session if by != "session" else "") if x)
        it = P._item(group, w.get("tab") or w.get("agent") or "agent", detail, (GLYPH[state], TONE.get(state, "muted")), w.get("agent") or "",
                     " ".join(x for x in (word, age) if x), action)
        it["brand"] = True                                    # the agent's own mark, like Rex's program icon
        it["right_tone"] = TONE.get(state, "")
        rows.append((_rank(state), it))
    if by == "session":
        order = sorted({it["group"] for _r, it in rows}, key=lambda g: (g == NO_SESSION, g.lower()))
        pos = {g: i for i, g in enumerate(order)}
        rows.sort(key=lambda x: (pos[x[1]["group"]], x[0], x[1]["title"].lower()))
    else:
        rows.sort(key=lambda x: (x[0], x[1]["title"].lower()))
    return [it for _r, it in rows]


def summary(its: list) -> str:
    """The card's quiet count line: '2 need you · 3 working' (only what is non-zero)."""
    need = sum(1 for it in its if it["mark"][0] in ("◆", "⊘", "✕"))
    work = sum(1 for it in its if it["mark"][0] == "◐")
    done = sum(1 for it in its if it["mark"][0] == "✓")
    bits = [f"{need} need you" if need else "", f"{work} working" if work else "", f"{done} done" if done else ""]
    return " · ".join(b for b in bits if b) or ("no agents running" if not its else "all quiet")
