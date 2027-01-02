"""Words for an agent, and a no to its menu, typed from outside its pane: when that is safe, and the one way each is done. Pure; python/reply-kit.py runs `place` and
`cancel` inside kitty.

kirX never sends them. It puts them in the agent's own empty prompt and takes you there, and you press Enter. A screen read is a moment old by the
time a key arrives, and for an idle agent a permission menu can open in that moment (a background task asks): an Enter would then answer it. Words
inside a bracketed paste cannot: no Enter, Escape or arrow is among them, and a lone key that a menu could take as its answer is refused.

`reply_id` binds the words to what you saw: this pane, this agent process, and the end of this conversation. Anything new on screen makes another id.
A menu takes one key from outside, Escape (`cancel`), once, and only while it is the very menu you saw. Escape never approves: if the menu was answered in the moment
between, it stops the work that started or clears a draft. There is no Allow here: only a permission hook can take one (kittymux_requests).

Whether the agent's own prompt is there, and nothing that could be a menu, is `kittymux_state.composer`'s to say, for every part of kirX that puts words
somewhere. An agent whose prompt it does not know gets a jump, never a guess."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets

import kittymux_inbox
import kittymux_kept
import kittymux_rexlink
import kittymux_state

TEXT_MAX = 2000
TASK_MAX = 8000
START, END = "\x1b[200~", "\x1b[201~"
# agent -> (the mark its prompt line starts with, the words it shows there while the prompt is empty). Only agents that `composer` knows.
PROMPTS = {
    "claude": ("❯", r'Try ".*"'),
    "codex": ("›", r"Ask Codex to do anything"),
    "agy": (">", r""),
}
NAMES = {"claude": "Claude", "codex": "Codex", "devin": "Devin", "cursor-agent": "Cursor", "agy": "Antigravity"}
CANCELS = ("claude", "codex")                     # whose permission menus were captured live and say themselves that Escape cancels (docs/compatibility.md)
_BOX = "│┃|▌ \t"
# The last line of their menus, whole. Claude Code: a footer, or its last option in older versions. Codex: a footer.
_ESCAPES = re.compile(r"[│┃|▌ ]*(?:(?:press enter to confirm or )?esc to cancel(?: · [^\n]*)?|\d\. No, and tell Claude what to do differently \(esc\))[│┃| ]*", re.I)
_SGR = re.compile(r"\x1b\[([0-9;:]*)m|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;:?]*[A-Za-z]|\x1b[()].")


def name(agent: str) -> str:
    return NAMES.get(agent, str(agent or "the agent").capitalize())


def undim(text: str) -> str:
    """Kitty's ANSI text without escapes and without dim characters: an example or a suggestion in an empty prompt is dim, what you typed is not."""
    out, dim, at = [], False, 0
    for m in _SGR.finditer(text):
        if not dim:
            out.append(text[at:m.start()])
        elif "\n" in text[at:m.start()]:
            out.append("\n" * text.count("\n", at, m.start()))
        at = m.end()
        if m.group(1) is not None:
            codes = re.split("[;:]", m.group(1)) if m.group(1) else ["0"]
            i = 0
            while i < len(codes):
                if codes[i] in ("38", "48", "58"):                      # a colour: its numbers are not styles
                    i += 3 if codes[i + 1:i + 2] == ["5"] else 5
                    continue
                dim = True if codes[i] == "2" else False if codes[i] in ("", "0", "22") else dim
                i += 1
    if not dim:
        out.append(text[at:])
    return "".join(out)


def at_prompt(agent: str, text: str, cols: int = 80) -> str:
    """The end of the conversation above the agent's normal prompt, or '' when the agent is not waiting there: it works, a menu or a question is open, or
    this prompt is not one we know."""
    if agent not in PROMPTS or kittymux_state.classify_screen(text or "")[0] or not kittymux_state.composer(agent, text, cols):
        return ""
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    at = next(i for i in range(len(lines) - 1, -1, -1) if lines[i].startswith(PROMPTS[agent][0]))
    return "\n".join(["prompt", *lines[max(0, at - 12):at]])


def is_empty(agent: str, text: str, ansi: str) -> bool:
    """Whether nothing is typed in that prompt yet: your draft is never mixed with other words. Only dim words are not yours. The first letter of an example may
    stand under the cursor, which is not dim, so one letter counts as nothing when the whole line is an example. Without the colours nobody can tell."""
    def rest(screen):
        lines = [line.rstrip() for line in screen.splitlines() if line.strip()]
        at = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].strip(_BOX).startswith(PROMPTS[agent][0])), -1)
        return lines[at].strip(_BOX)[1:].strip(_BOX + "\xa0") if at >= 0 else None
    yours = rest(undim(ansi))
    return yours == "" or yours is not None and len(yours) == 1 and re.fullmatch(PROMPTS[agent][1] or r"(?!)", rest(text)) is not None


def not_there(agent: str) -> str:
    return f"{name(agent)} is not at its normal prompt" if agent in PROMPTS else f"kirX does not know {name(agent)}'s prompt"


def reply_id(key: str, agent: str, process: str, tail: str) -> str:
    return hashlib.sha256(json.dumps([key, agent, process, tail]).encode()).hexdigest()[:16] if tail else ""


def _process(window) -> str:
    """The agent's process, by its pid and the moment it started: a pid alone can come back. A Rex pane whose line is down shows an old screen, and what is
    typed there is thrown away: no process."""
    if (getattr(window, "user_vars", None) or {}).get(kittymux_rexlink.VAR, "") not in ("", kittymux_rexlink.LINKED):
        raise OSError("not connected")
    pgrp = kittymux_kept.front(window.child)
    with open(f"/proc/{pgrp}/stat", encoding="utf-8", errors="replace") as f:
        return f"{pgrp}.{f.read().rpartition(')')[2].split()[19]}"


def offered(window, agent: str, text: str) -> str:
    """The id a reply to this pane must name now, '' when none is possible."""
    try:
        tail = at_prompt(agent, text, window.screen.columns)
        return reply_id(f"w{os.getpid()}.{window.id}", agent, _process(window), tail) if tail else ""
    except (OSError, ValueError, IndexError, AttributeError, TypeError):      # the program ended, or kitty is closing the pane
        return ""


def _menu(window, agent: str) -> tuple:
    """(the one-time id of the menu on this screen, its request's fingerprint as its inbox event carries it), or ('', ''). Only a menu whose own last line says that
    Escape cancels; the words of its command do not count.
    The id belongs to one showing of one menu: this process, the menu's own rows, and what was said above it. Only the words there count: a clock or a counter that
    runs on above an open menu is not another menu. It is made up here and kept on the window, so the next menu has another one even when it reads the same, and
    a used one never comes back (`cancel`)."""
    now, fp = None, ""
    try:
        text = _read(window, False) if agent in CANCELS else ""
        request = kittymux_state.request_text(text)
        rows = [row for row in request.split("\n") if row.strip()]
        if len(rows) > 1 and _ESCAPES.fullmatch(rows[-1]) and any(kittymux_state._OPTION_RE.match(row.strip(_BOX)) for row in rows):
            said = re.findall(r"[^\W\d_]{3,}", text[:text.rindex(request)])
            now = json.dumps([agent, _process(window), getattr(getattr(window.screen, "historybuf", None), "count", 0), said, request])
            now = hashlib.sha256(now.encode()).hexdigest()           # nothing a screen said stays in memory
            fp = kittymux_inbox.prompt_fp(request)
    except (OSError, ValueError, IndexError, AttributeError, TypeError):      # the program ended, or kitty is closing the pane
        pass
    was = getattr(window, "kirx_menu", (None, ""))
    if was[0] != now:
        window.kirx_menu = was = (now, secrets.token_hex(8) if now else "")
    return was[1], fp if was[1] else ""


def ids(window, agent: str, text: str, state: str) -> dict:
    """What an outside surface must name to act on this pane now (agents.json): a reply at its prompt, or a no to its menu."""
    menu, fp = _menu(window, agent if state == "waiting" else "")
    return {"reply_id": offered(window, agent, text) if state in ("idle", "done", "waiting") else "", "menu_id": menu, "menu_fp": fp}


def clean(text, limit: int = TEXT_MAX) -> str | None:
    """The words as they are typed, or None. One paragraph for a reply; a task (`limit` TASK_MAX) keeps its lines."""
    if not isinstance(text, str):
        return None
    words = text.strip().replace("\r\n", "\n")
    lines = words.split("\n")
    if not 2 <= len(words) <= limit or words.isdigit() or (limit == TEXT_MAX and len(lines) > 1) or not all(line.replace("\t", "").isprintable() for line in lines):
        return None
    return words


BAD_TEXT = f"write 2 to {TEXT_MAX} characters on one line (a single key or number could answer a menu)"


def _read(window, ansi: bool) -> str:
    parts: list = []
    window.screen.as_text_non_visual(parts.append, ansi, False)
    return "".join(parts)


def place(window, agent: str, want: str, text: str, limit: int = TEXT_MAX) -> str:
    """In kitty, in one go: check that this is the pane and the conversation `want` names (None for a fresh agent that has had no task), that its prompt is
    open and empty, then paste. '' when the words are in the prompt, else why not. Never an Enter."""
    words = clean(text, limit)
    if words is None:
        return BAD_TEXT
    plain = _read(window, False)
    now = offered(window, agent, plain)
    if not now:
        return not_there(agent)
    if want is not None and now != want:
        return "the conversation moved on since you saw it"
    if not window.screen.in_bracketed_paste_mode:
        return f"{name(agent)}'s prompt does not take a paste safely"
    if not is_empty(agent, plain, _read(window, True)):
        return f"there is already text in {name(agent)}'s prompt"
    window.write_to_child((START + words + END).encode("utf-8"))
    return ""


def cancel(window, agent: str, want: str) -> str:
    """In kitty, in one go: check that the menu on screen is the very one `want` names, then press Escape, once for that menu whoever asks.
    '' when that was done, else why not."""
    now = _menu(window, agent)[0]
    if not now or now != want:
        return "another request is on screen now" if now else "that request is no longer on screen, or was cancelled already"
    window.kirx_menu = (window.kirx_menu[0], "")
    window.write_to_child(b"\x1b")
    return ""
