"""`kittymux answer`: answer an agent's prompt from outside its pane (the rice notch's Allow / Deny), pure.

plan() is the whole decision: given what was asked, the agent's agents.json row and the pane's screen READ JUST NOW, it returns
the keys to type into that one pane, or None and why not. Nothing is typed unless the same prompt is still on screen; only the
agents whose prompts were captured live answer allow/deny (docs/compatibility.md); a typed answer is one plain line.
"""
from __future__ import annotations

import re

import kittymux_inbox
import kittymux_state

# allow / deny keys per agent, for the permission menus captured live (tests/test_state.py's screens)
KEYS = {
    "claude": {"allow": "1", "deny": "\x1b"},     # "❯ 1. Yes" / "3. No, and tell Claude what to do differently (esc)"
    "codex": {"allow": "\r", "deny": "\x1b"},     # "Press enter to confirm or esc to cancel"
}
TEXT_MAX = 2000
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _norm(q) -> str:
    return " ".join(str(q or "").split())


def clean_text(text: str) -> str:
    """One plain line: newlines and tabs become spaces, control characters (ESC included) are dropped."""
    return _CTRL.sub("", re.sub(r"[\r\n\t]+", " ", str(text or "")))[:TEXT_MAX].strip()


def event_key(event) -> str | None:
    """Return the agents.json key (`w<pid>.<window>`) for an inbox event, or None if missing/invalid."""
    if not isinstance(event, dict):
        return None
    pid, wid = event.get("pid"), event.get("w")
    if isinstance(pid, bool) or isinstance(wid, bool):
        return None
    ps, ws = str(pid or "").strip(), str(wid or "").strip()
    if not (ps.isdigit() and ws.isdigit() and int(ps) > 0 and int(ws) > 0):
        return None
    return f"w{int(ps)}.{int(ws)}"


def can_allow_deny(event) -> bool:
    """True only for an unread permission prompt from a live-verified agent with a valid target pane."""
    if not isinstance(event, dict):
        return False
    if event.get("status") != "unread" or event.get("kind") != "permission":
        return False
    if event.get("source") == "tool":
        return False
    agent = str(event.get("agent") or "").lower()
    return agent in KEYS and event_key(event) is not None and event_expect(event) is not None


_FP_RE = re.compile(r"[0-9a-f]{16}")


def event_expect(event) -> str | None:
    """The prompt an event was made for, as the fingerprint the scanner took when it read it off the screen (kittymux_inbox.prompt_fp),
    whoever reported the moment first (screen, hook or the agent). It goes to `kittymux answer --prompt-id`; None when the event is not
    bound to a prompt, and then it offers no Allow / Deny."""
    if not isinstance(event, dict):
        return None
    fp = event.get("prompt_fp")
    return fp if isinstance(fp, str) and _FP_RE.fullmatch(fp) else None


def plan(how: str, row: dict, screen: str, expect=None, text: str = "", prompt_id=None):
    """(keys, "") to send, or (None, why) when nothing may be typed. `prompt_id` (an Inbox answer) binds allow/deny to the prompt
    its event was made for: the live screen must show that very prompt, or nothing is typed."""
    agent = str((row or {}).get("agent") or "")
    marker, question = kittymux_state.classify_screen(screen or "")
    if prompt_id is not None and how in ("allow", "deny"):
        if not prompt_id:
            return None, "not bound to a prompt: answer it in its pane"
        if marker == "waiting" and kittymux_inbox.prompt_fp(kittymux_state.request_text(screen or "")) != prompt_id:
            return None, "the prompt changed: the request on screen is not the one this was for"
    if expect is not None and how in ("allow", "deny") and marker == "waiting" and _norm(question) != _norm(expect):
        return None, f"the prompt changed: it now asks {question!r}"
    if how in ("allow", "deny"):
        if marker != "waiting":
            return None, "that prompt is no longer on screen"
        keys = KEYS.get(agent, {}).get(how)
        if keys is None:
            return None, f"{agent or 'this agent'}'s prompt is not verified for allow/deny; answer it in its pane"
        return keys, ""
    if how == "text":
        if marker == "waiting":
            return None, "a menu is on screen: answer it with allow or deny"
        if (row or {}).get("state") != "waiting" or not (row or {}).get("question"):
            return None, "it is not waiting for an answer"
        if expect is not None and _norm(row.get("question")) != _norm(expect):
            return None, f"the question changed: it now asks {row.get('question')!r}"
        line = clean_text(text)
        if not line:
            return None, "nothing to type"
        return line + "\r", ""
    return None, f"unknown answer {how!r} (allow, deny or text)"
