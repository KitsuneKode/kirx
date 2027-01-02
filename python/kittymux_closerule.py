"""Which panes a close should ask about, and why. The setting "Ask before closing" has three answers:
- auto: an agent that is working, waiting or limited; a program in the foreground (an editor, ssh, a dev server, a shell with a command to
  run); an agent that finished or failed, or a command that ended in a hidden tab, and you have not looked since. Never a shell that is only waiting for you, and never an idle
  agent you have seen: its conversation is kept.
- always: every pane and tab.
- never: nothing (the switch turned off, as before there were three): kitty's own setting decides.

`check` reads /proc once per pane and the scanner's records. Called on a close, never while drawing."""
from __future__ import annotations

import sys

ORDER = ("waiting", "limited", "working", "running", "failed", "finished", "ended", "nothing")
HELD = {"__hold_till_enter__", "__show_error__"}            # the program is over: kitty keeps its last words on screen


def mode() -> str:
    import kittymux_switches
    return kittymux_switches.choice("closeguard")[0]


def kittys_word(count: int = 0) -> bool:
    """Should kitty's own rule still be asked? Only when somebody set one: a number of panes, or background programs as well."""
    from kitty.fast_data_types import get_options
    limit = get_options().confirm_os_window_close
    limit, background = limit if isinstance(limit, tuple) else (limit, False)
    return limit > 0 and count >= limit or bool(limit and background)


def _hidden(window) -> bool:
    tab = window.tabref()
    tm = tab.tab_manager_ref() if tab is not None else None
    return tm is not None and tm.active_tab is not tab


def _ended(window, panes: dict) -> str:
    """The command that ended in this hidden tab after you last had it on screen, or ""."""
    entry = panes.get(str(window.id)) or {}
    seen = max((float((panes.get(str(w.id)) or {}).get("ts_focus") or 0) for w in window.tabref()), default=0)
    if not seen or entry.get("running") or float(entry.get("ts_cmd") or 0) <= seen:
        return ""
    import shlex
    from kittymux_ask import program
    try:
        argv = shlex.split(str(entry.get("cmd") or ""))
    except ValueError:
        argv = str(entry.get("cmd") or "").split()
    return program(argv) if argv else ""


def card(window) -> bool:
    """A pager or a card of ours over a pane, or Ideas beside one: closing it takes nothing away."""
    return getattr(window, "overlay_parent", None) is not None or ideas(window)


def ideas(window) -> bool:
    """The Ideas panel. It saves as you go, and a line still being typed when it ends."""
    if not (getattr(window, "user_vars", None) or {}).get("kittymux_ideas_project"):
        return False
    from kittymux_board import is_board
    from kittymux_cards import foreground
    return is_board(foreground(window.child)[0])


def check(windows, setting: str | None = None) -> tuple[dict, list]:
    """({window id (str): (state, its name)}, ids to ask about, the most urgent first) for the panes a close would take."""
    setting = setting or mode()
    if setting == "never":
        return {}, []
    import kittymux_agents
    import kittymux_ask
    import kittymux_closeguard as guard
    import kittymux_scan
    from kittymux_cards import foreground
    panes = [w for w in windows if not _rex(w)]
    verdicts = guard.window_states(panes, closing=True)
    records, unread = kittymux_scan._panes(), getattr(sys.modules.get("_kittymux_scan_rt"), "unread", None) or ()
    out = {}
    for w in panes:
        key = str(w.id)
        state, agent = verdicts.get(key) or ("", "")
        name = kittymux_agents.product_label(agent) if agent else ""
        if state not in guard.BUSY and card(w):
            continue
        if state not in guard.BUSY:
            command = [] if agent or w.at_prompt else foreground(w.child)[0]
            if agent:
                seen = key not in unread or getattr(w, "is_focused", False)
                state = "" if seen else "failed" if state == "error" else "finished"
            elif w.at_prompt:
                name = _ended(w, records) if _hidden(w) else ""
                state = "ended" if name else ""
            elif command:
                name = kittymux_ask.program(command, getattr(w, "user_vars", None))
                state = "running" if name not in HELD and not kittymux_ask.idle_shell(command, name) else ""
            else:
                state = ""
        if state:
            out[key] = (state, name)
    if setting == "always" and not out:
        out = {str(w.id): ("nothing", "") for w in windows if getattr(w, "overlay_parent", None) is None}
    ids = [w.id for w in windows if str(w.id) in out]
    return out, sorted(ids, key=lambda i: ORDER.index(out[str(i)][0]))


def _rex(window) -> bool:
    uv = getattr(window, "user_vars", None) or {}
    return bool(uv.get("kittymux_rex_session") and uv.get("kittymux_rex_block"))
