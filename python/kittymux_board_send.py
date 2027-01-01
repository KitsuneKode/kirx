"""Put ideas in an agent's prompt, inside the owning kitty. Nothing here presses Enter.

Never add a callback to an agent's pane (`actions_on_focus_change`, `actions_on_close`, `actions_on_removal`).
kitty takes such a window for its own UI and leaves it out of every saved session."""
from __future__ import annotations

import json
import os
from pathlib import Path
import time
from typing import NamedTuple

import kittymux_git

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
    agent: str

    def label(self):
        return AGENTS[self.agent][0]


def target(window, root):
    try:
        proc = Path("/proc", str(os.tcgetpgrp(window.child.child_fd)))
        agent = program(os.fsdecode((proc / "cmdline").read_bytes()).split("\0"))
        if agent and project(os.readlink(proc / "cwd")) == root:
            return Target(window.id, agent)
    except OSError:
        pass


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
                # The board's TUI loop already decodes kitty command responses.
                board.write_to_child(b"\033P@kitty-cmd" + json.dumps({"colors": True}).encode() + b"\033\\")
            return result
        return changed

    board.refresh = listen(board.refresh)
    board.apply_options = listen(board.apply_options)


def state(window):
    """The scanner's verdict from a look taken now. An older one may miss a question, so it counts as unknown."""
    import kittymux_scan
    now = time.monotonic()
    kittymux_scan.poke(window)
    verdict = kittymux_scan._RT.verdicts.get(str(window.id)) or {}
    return verdict.get("state", "") if verdict.get("ts_scan", 0) >= now else ""


def put(boss, root, dest, text="", board=None):
    """Paste `text` and go to the pane. Without `text`, only go there. Returns one word for the panel."""
    window = boss.window_id_map.get(dest.window)
    if not window or target(window, root) != dest:
        return "gone"
    answer = "went"
    if text:
        now = state(window)
        if now in ("waiting", "limited"):
            return now
        # Something laid over the pane, or an agent that does not take pastes yet, would read the words as keys.
        covered = window.tabref().windows.group_for_window(window).active_window_id != window.id
        answer = "put" if now and not covered and window.screen.in_bracketed_paste_mode else "look"
        # The same press again, before you left the board and came back, only takes you there.
        press = dest, text, getattr(board, "last_focused_at", None)
        if answer == "put" and press[2] is not None and getattr(board, "_ideas_press", None) == press:
            answer = "already"
        if answer == "put":
            if board:
                board._ideas_press = press
            window.scroll_end()
            window.paste_text(text)
    boss.set_active_window(window, switch_os_window_if_needed=True)
    return answer
