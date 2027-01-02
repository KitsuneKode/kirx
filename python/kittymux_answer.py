"""Request presentation and screen navigation. A screen never authorizes a keystroke."""
from __future__ import annotations

import json
import re
import subprocess

import kittymux_inbox
import kittymux_state

IN_PANE = "open its pane to answer"
TEXT_MAX = 2000


def confirm_mcp_answer(key, decision, binding, details) -> bool:
    """Require a fresh operator choice outside MCP. Keep untrusted text out of argv and markup."""
    if not all(isinstance(v, str) and v.strip() and len(v) <= TEXT_MAX for v in details.values()):
        return False
    body = f"Pane {key}   Request {binding}\n\n" + json.dumps(details, indent=2)
    cmd = ["/usr/bin/zenity", "--text-info", "--title", "kirX permission request",
           "--width", "640", "--height", "420", "--timeout", "30",
           "--checkbox", f"I choose to {decision} this request in {key}",
           "--ok-label", f"Send {decision}", "--cancel-label", "Leave unanswered"]
    try:
        result = subprocess.run(cmd, input=body.encode(), stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=32)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _norm(q) -> str:
    return " ".join(str(q or "").split())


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
    """Compatibility for older loaded cards. A screen event never authorizes a decision."""
    return False


READ_S = 3.0
_ID_RE = re.compile(r"([0-9a-f]{16}):([1-9][0-9]{0,3})")


def event_expect(event) -> str | None:
    """The request an event was made for, as `FINGERPRINT:COLUMNS`: the fingerprint the scanner took of the whole request when it read
    it off the screen (kittymux_inbox.prompt_fp), whoever reported the moment first (screen, hook or the agent), and the pane's width
    then. Legacy clients may use this for navigation only."""
    if not isinstance(event, dict) or event.get("prompt_changed") or event.get("prompt_jump"):
        return None                               # another request merged into it, or its card cannot show it as drawn
    cols = event.get("prompt_cols")
    if type(cols) is not int:
        return None
    pin = f"{event.get('prompt_fp')}:{cols}"
    return pin if _ID_RE.fullmatch(pin) else None


def jump_only_reason(event) -> str:
    """Why an expanded permission card offers Jump but not Allow / Deny, when that is not plain: another request reached the same
    pane while this one was unread (kittymux_inbox.fold keeps the first request's binding and marks the change), or its card cannot
    show the request exactly (kittymux_state.request_card: spacing, characters, length). '' otherwise."""
    if not (isinstance(event, dict) and event.get("kind") == "permission" and event.get("status") == "unread"):
        return ""
    if event.get("prompt_changed"):
        return "The request changed: open its pane to answer"
    if str(event.get("agent") or "").lower() in ("claude", "codex"):
        return _JUMP_WHY.get(event.get("prompt_jump"), "")
    return ""


CONTINUED = kittymux_state.CONTINUED
_JUMP_WHY = {"spacing": "This request has spacing the card can't show: open its pane to answer",
             "chars": "This request has characters the card can't show: open its pane to answer",
             "long": "This request is too long for the card: open its pane to answer"}


def request_lines(body, width, measure=len) -> list:
    """A bound request's card lines: [(continued, text)]. Each row of the request (kittymux_state.request_card) starts a line of its
    own; a row wider than `width` (as `measure` counts it) goes on in lines that the card marks with CONTINUED (continued=True), the
    mark never being request text. A row is cut before a space, which then begins the next line, or, when a word alone is wider than
    the line, inside the word, so a reader tells the two apart (`↪ cache` against `↪cache`) and no character is added or dropped:
    joining a row's pieces gives the row back."""
    mark = measure(CONTINUED)
    out = []
    for row in str(body or "").split("\n"):
        rest, first = row, True
        while True:
            room = max(1, width if first else width - mark)
            if measure(rest) <= room:
                out.append((not first, rest))
                break
            lo, hi = 1, len(rest)                        # the longest prefix that fits (at least one character, so it ends)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                lo, hi = (mid, hi) if measure(rest[:mid]) <= room else (lo, mid - 1)
            cut = next((i for i in range(min(lo, len(rest) - 1), 0, -1) if rest[i] == " " and rest[:i].strip(" ")), lo)
            out.append((not first, rest[:cut]))
            rest, first = rest[cut:], False
    return out


def window_columns(ls_json, wid) -> int | None:
    """The width in cells of kitty window `wid`, from `kitty @ ls` output; None when it is not there."""
    try:
        for osw in json.loads(ls_json):
            for tab in osw.get("tabs") or []:
                for w in tab.get("windows") or []:
                    if str(w.get("id")) == str(wid) and isinstance(w.get("columns"), int):
                        return w["columns"]
    except (ValueError, TypeError, AttributeError):
        return None
    return None


def plan(how: str, row: dict, screen: str, expect=None, text: str = "", prompt_id=None, cols=None):
    """Keep the legacy (keys, reason) API for older loaded clients. Never return keys."""
    marker, question = kittymux_state.classify_screen(screen or "")
    if prompt_id is not None:
        pin = _ID_RE.fullmatch(str(prompt_id))
        if pin is None:
            return None, "not bound to a prompt: answer it in its pane"
        if cols != int(pin.group(2)):
            return None, "the window was resized since this was asked"
        if kittymux_inbox.prompt_fp(kittymux_state.request_text(screen or "")) != pin.group(1):
            return None, "the prompt changed"
    if marker != "waiting":
        if how != "text" or row.get("state") != "waiting" or not row.get("question"):
            return None, "that prompt is no longer on screen"
        question = row["question"]
    if expect is not None and _norm(question) != _norm(expect):
        return None, "the prompt changed"
    return None, IN_PANE
