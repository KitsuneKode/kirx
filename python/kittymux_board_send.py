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
import kittymux_kept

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
    process: str = ""       # its pid and start time: another agent in the same pane is not the one you chose

    def label(self):
        return AGENTS[self.agent][0]


def target(window, root):
    if getattr(window, "_kirx_closed", False):
        return None             # you closed it: it only runs on out of sight until the undo time is over (kittymux_undo)
    try:
        pid = kittymux_kept.front(window.child)
        proc = Path("/proc", str(pid))
        started = (proc / "stat").read_text(errors="replace").rpartition(")")[2].split()[19]
        agent = program(os.fsdecode((proc / "cmdline").read_bytes()).split("\0"))
        if agent and project(os.readlink(proc / "cwd")) == root:
            return Target(window.id, agent, f"{pid}.{started}")
    except (OSError, IndexError):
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


def put(boss, root, dest, text):
    """Paste `text` and stay. Returns one word for the panel."""
    import kittymux_scan
    import kittymux_state
    window = boss.window_id_map.get(dest.window)
    if not window:
        return "gone"
    now = state(window)
    # Something laid over the pane, or a screen without the agent's own prompt, would read the words as keys.
    ready = (now and window.tabref().windows.group_for_window(window).active_window_id == window.id and window.screen.in_bracketed_paste_mode
             and kittymux_state.composer(dest.agent, kittymux_scan._screen_text(window), window.screen.columns))
    # Last, with nothing between it and the paste but this function.
    if target(window, root) != dest:
        return "gone"
    if now in ("waiting", "limited"):
        return now
    if not ready:
        return "look"
    window.scroll_end()
    window.paste_text(text)
    return "put"


def go(boss, root, dest):
    window = boss.window_id_map.get(dest.window)
    if not window or target(window, root) != dest:
        return "gone"
    boss.set_active_window(window, switch_os_window_if_needed=True)
    return "went"
