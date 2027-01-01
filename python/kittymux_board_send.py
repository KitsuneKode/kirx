"""Per-pane input guards and bounded, echo-verified delivery inside the owning kitty."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import time
from typing import NamedTuple

import kittymux_git
import kittymux_state
import kittymux_timers

AGENTS = {"claude": ("Claude", "c"), "codex": ("Codex", "x")}


def project(cwd):
    path = os.path.realpath(cwd)
    info = kittymux_git.info(path)
    return info.top if info else path


def program(argv):
    """Never infer a paste destination from arbitrary arguments, titles or a stale hook."""
    names = [os.path.basename(a) for a in argv[:2]]
    if names and names[0] in ("node", "nodejs", "bun", "python3", "python"):
        names = names[1:]
    if names and names[0] in AGENTS:
        return names[0]


class Target(NamedTuple):
    window: int
    pid: int
    start: str
    agent: str

    def label(self):
        return AGENTS[self.agent][0]


def target(window, root):
    try:
        pid = os.tcgetpgrp(window.child.child_fd)
        proc = Path("/proc", str(pid))
        argv = os.fsdecode((proc / "cmdline").read_bytes()).split("\0")
        agent = program(argv)
        if agent and project(os.readlink(proc / "cwd")) == root:
            start = (proc / "stat").read_text().rsplit(")", 1)[1].split()[19]
            return Target(window.id, pid, start, agent)
    except (OSError, ValueError, IndexError):
        pass


def placeholder(agent, text, x, cell):
    # Codex 0.180.0 uses SGR faint on the whole hint, including spaces.
    # Text and cursor position alone also match Home on a draft of the same words.
    if not cell or agent != "codex" or text != "Ask Codex to do anything":
        return False
    try:
        return all(cell(col).dim for col in range(x, x + len(text)))
    except (AttributeError, IndexError, TypeError, ValueError):
        return False


def refusal(agent, rows, x, y, cell=None, expected="", width=len):
    """Require both an empty insertion point and a known composer boundary."""
    if kittymux_state.classify_screen("\n".join(rows))[0]:
        return "Agent is busy or needs you"
    glyph = {"claude": "❯", "codex": "›"}.get(agent)
    if not glyph or not 0 <= y < len(rows):
        return "Cannot verify prompt"
    # Only the first row owns the glyph. A continuation can itself begin
    # with a pasted glyph, or there can be an attachment above the cursor.
    above = next((r.strip() for r in reversed(rows[:y]) if r.strip()), "")
    if (agent == "claude" and above and not re.fullmatch("[─━]{3,}", rows[y-1].strip())
            or agent == "codex" and y and rows[y-1].strip()):
        return "Need an empty agent prompt"
    if any(re.search(r"(?i)(?:do you (?:want to proceed|trust)|\(y/n\)|allow .+\?)", r) for r in rows[max(0, y-6):y]):
        return "Agent is busy or needs you"
    line = rows[y]
    if line[:2] not in (glyph, glyph + " ", glyph + "\u00a0") or x != 2 + width(expected):
        return "Need an empty agent prompt"
    if line[2:] != expected and (expected or not placeholder(agent, line[2:], 2, cell)):
        return "Need an empty agent prompt"
    # A multiline draft can have the cursor back on its empty first line.
    below = rows[y + 1:]
    tail = [r.strip() for r in below if r.strip()]
    if agent == "claude" and below and re.fullmatch("[─━]{3,}", below[0].strip()):
        tail.pop(0)
        if len(tail) == 1 and re.fullmatch(
                r"⏵⏵ (?:auto mode|accept edits) on \(shift\+tab to cycle\)(?: · ← for agents)?", tail[0]):
            return ""
    if agent == "codex" and below and not below[0].strip() and tail:
        if tail[-1] == "← for agents · ? for shortcuts":
            tail.pop()
        if len(tail) == 1 and re.fullmatch(r"[\w.-]+ (?:default|minimal|low|medium|high|xhigh) · [~/].*", tail[0]):
            return ""
    if tail and tail != ["? for shortcuts"]:
        return "Cannot verify empty input"
    return ""


def observe(window):
    """Native typing requires focus. Remote text, keys and pastes can bypass it."""
    if hasattr(window, "_ideas_input"):
        return
    window._ideas_input = time.monotonic()  # allow for unobserved input before discovery
    window._ideas_pending = None
    window._ideas_wait = None

    def acted(w, focused=False):
        w._ideas_input = time.monotonic()
        w._ideas_wait = None

    window.actions_on_focus_change.append(acted)
    window._ideas_write = window.write_to_child

    def track(write):
        def wrapped(*args, **kwargs):
            acted(window)
            return write(*args, **kwargs)
        return wrapped

    for name in ("write_to_child", "paste_bytes", "paste_text"):
        if hasattr(window, name):
            setattr(window, name, track(getattr(window, name)))


def notify(board, **message):
    # The board's TUI loop already decodes kitty command responses.
    board.write_to_child(b"\033P@kitty-cmd" + json.dumps(message).encode() + b"\033\\")


def follow_colors(board):
    """set-colors refreshes the window. A config reload applies options instead."""
    if hasattr(board, "_ideas_colors"):
        return
    board._ideas_colors = board.current_colors

    def listen(original):
        def changed(*args, **kwargs):
            result = original(*args, **kwargs)
            colors = board.current_colors
            if colors != board._ideas_colors:
                board._ideas_colors = colors
                notify(board, colors=True)
            return result
        return changed

    board.refresh = listen(board.refresh)
    board.apply_options = listen(board.apply_options)


def unavailable(window, root, dest):
    import kittymux_closeguard
    import kittymux_psp
    import kittymux_scan
    if not window or target(window, root) != dest:
        return "Agent changed. Refresh with r"
    state, _ = kittymux_closeguard.window_states([window]).get(str(window.id), ("", ""))
    hook = kittymux_scan._panes().get(str(window.id), {})
    report = kittymux_psp.read_window(window, time.monotonic()) or {}
    if (state not in ("", "idle", "done") or report.get("state") in ("working", "blocked", "error")
            or hook.get("status") in ("working", "error", "limited")
            or (hook.get("status") == "waiting" and kittymux_state.is_request(hook.get("msg", "")))):
        return "Agent is busy or needs you"
    screen = window.screen
    if window.is_focused or not screen.in_bracketed_paste_mode or screen.scrolled_by:
        return "Cannot verify live prompt"
    return ""


def prompt(window, dest, expected=""):
    screen = window.screen
    rows = [str(screen.line(i)) for i in range(screen.lines)]
    x, y = screen.cursor.x, screen.cursor.y
    cell = getattr(screen.line(y), "cursor_from", None) if 0 <= y < len(rows) else None
    try:
        from kitty.fast_data_types import wcswidth
    except ImportError:
        wcswidth = len
    return refusal(dest.agent, rows, x, y, cell, expected, wcswidth)


@dataclass
class Pending:
    board: int
    root: str
    dest: Target
    text: str
    last_input: float
    deadline: float
    reacted: bool = False


def schedule(boss, pending):
    timer = kittymux_timers.add(__name__, "verify", .05, False)
    if timer is None:
        return False
    if not hasattr(boss, "_ideas_checks"):
        boss._ideas_checks = {}
    boss._ideas_checks[timer] = pending
    return True


def manual(dest):
    return f"Added to {dest.label()}'s prompt. Press Enter there to send."


def deliver(window, root, dest, payload, boss, board):
    if not payload:
        return "Choose an unfinished idea"
    if not window or not hasattr(window, "_ideas_input"):
        return "Agent changed. Refresh with r"
    now = time.monotonic()
    if now - window._ideas_input < 2:
        return "Agent had recent input. Wait two seconds"
    if window._ideas_pending:
        return "Waiting for " + dest.label()
    if window._ideas_wait == dest:
        if not prompt(window, dest):
            return "Waiting for " + dest.label()
        window._ideas_wait = None
    reason = unavailable(window, root, dest) or prompt(window, dest)
    if reason:
        return reason
    if target(window, root) != dest:
        return "Agent changed. Refresh with r"
    pending = Pending(board, root, dest, payload[6:-6].decode(), window._ideas_input, now + 1.5)
    if not schedule(boss, pending):
        return "Cannot verify live prompt"
    window._ideas_pending = pending
    window._ideas_write(payload)
    return "Checking " + dest.label() + "'s prompt"


def verify(timer):
    from kitty.fast_data_types import get_boss
    boss = get_boss()
    pending = boss._ideas_checks.pop(timer, None)
    if pending is not None:
        check(boss, pending)


def check(boss, pending):
    dest = pending.dest
    w = boss.window_id_map.get(dest.window)
    board = boss.window_id_map.get(pending.board)
    result = manual(dest)
    again = False
    try:
        if not board or not w or w._ideas_pending is not pending or w._ideas_input != pending.last_input:
            return
        if unavailable(w, pending.root, dest) or time.monotonic() >= pending.deadline:
            return
        if prompt(w, dest, pending.text):
            # Only the original empty composer can be a delayed echo. A
            # question, a folded paste or a different draft ends this send.
            if prompt(w, dest):
                pending.reacted = True
            else:
                again = schedule(boss, pending)
            return
        pending.reacted = True
        if (target(w, pending.root) == dest and not w.is_focused and w._ideas_input == pending.last_input
                and time.monotonic() < pending.deadline):
            w._ideas_write(b"\r")
            result = "Sent to " + dest.label()
    finally:
        if not again:
            if w and w._ideas_pending is pending:
                w._ideas_pending = None
                # With no visible reaction even the empty screen may be stale.
                # After an echo, a new send still requires an empty composer.
                if not pending.reacted and w._ideas_input == pending.last_input:
                    w._ideas_wait = dest
            if board:
                notify(board, delivery=result)
