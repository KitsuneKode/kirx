"""Floating panes (Rex's), without forking kitty: a floating pane is the SAME kitty window (same pty, same process, same remote control) moved
into an OS window of its own whose class is `kittymux-float`, which the window manager floats over the kitty it came from.

kitty has no floating layer (two overlapping windows draw in order but the earlier one takes the clicks: a C change), so the float is an OS
window. On Hyprland kittymux makes it float itself: a named window rule (`hl.window_rule`, registered again before every float, so a config
reload that drops it costs nothing) floats and centres it as it maps, then it is sized to a share of the kitty window it came from and put over
its middle. Elsewhere the window manager places it; a rule for the class `kittymux-float` makes it float there too.

Rex's actions:  Float pane (toggle: a float goes back to the tab it came from) · New floating pane · Minimize floating panes (toggle: hidden,
not closed: its programs keep running; the palette lists them to bring one back).

The kitty side runs in the kitten (`float-kit.py`), inside kitty. The home tab is a user variable on the window (`kittymux_float_home`), so a
hot reload loses nothing. Pure parts (placement, the Lua sent to Hyprland, what a float list looks like) are unit-tested."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time

FLOAT_CLASS = "kittymux-float"
HOME_VAR = "kittymux_float_home"         # the tab the pane came from (a window user variable: survives a hot reload)
MIN_VAR = "kittymux_float_min"           # "1" while its OS window is hidden
RULE_NAME = "kittymux-float"
SHARE = (0.62, 0.62)                     # of the kitty window it floats over: Rex's floats sit in the middle, a good part of the window
MIN_SIZE = (520, 320)                    # logical pixels
PLACE_WAIT_S = 2.0                       # how long to wait for the new OS window to map before placing it


# ── pure ──────────────────────────────────────────────────────────────────────
def placement(parent: tuple[int, int, int, int], share=SHARE, minimum=MIN_SIZE) -> tuple[int, int, int, int]:
    """(x, y, w, h) of a float centred over `parent` (x, y, w, h), a share of its size, never smaller than `minimum` nor larger than it."""
    px, py, pw, ph = (int(v) for v in parent)
    w = max(min(minimum[0], pw), min(pw, round(pw * share[0])))
    h = max(min(minimum[1], ph), min(ph, round(ph * share[1])))
    return px + (pw - w) // 2, py + (ph - h) // 2, w, h


def rule_lua(size: tuple[int, int] | None = None) -> str:
    """The Hyprland call that floats and centres a kittymux float as it maps (Hyprland 0.57's Lua dispatch)."""
    size_part = f', size = "{int(size[0])} {int(size[1])}"' if size else ""
    return ('function() hl.window_rule({ name = "%s", match = { class = "^(%s)$" }, float = true, center = true%s }) end'
            % (RULE_NAME, FLOAT_CLASS, size_part))


def place_lua(address: str, rect: tuple[int, int, int, int]) -> list[str]:
    """The two dispatches that size and move one float (an address from `hyprctl clients -j`)."""
    if not address.startswith("0x") or not all(c in "0123456789abcdefx" for c in address.lower()):
        return []
    x, y, w, h = (int(v) for v in rect)
    win = f'window = "address:{address}"'
    return [f"hl.dsp.window.resize({{ x = {w}, y = {h}, {win} }})", f"hl.dsp.window.move({{ x = {x}, y = {y}, {win} }})"]


def floats_from_ls(data) -> list:
    """The floats in `kitty @ ls` output: [{os, window, title, cwd, minimized, home}] (the palette lists them)."""
    out = []
    for ow in data if isinstance(data, list) else []:
        if not isinstance(ow, dict) or ow.get("wm_class") != FLOAT_CLASS:
            continue
        for tab in ow.get("tabs", []) or []:
            for w in tab.get("windows", []) or []:
                if not isinstance(w, dict) or not isinstance(w.get("id"), int):
                    continue
                uv = w.get("user_vars") if isinstance(w.get("user_vars"), dict) else {}
                home = str(uv.get(HOME_VAR) or "")
                out.append({"os": ow.get("id"), "window": w["id"], "title": str(w.get("title") or ""), "cwd": str(w.get("cwd") or ""),
                            "minimized": str(uv.get(MIN_VAR) or "") == "1", "home": int(home) if home.isdigit() else None})
    return out


# ── Hyprland ──────────────────────────────────────────────────────────────────
def on_hyprland(env=None) -> bool:
    env = os.environ if env is None else env
    return bool(env.get("HYPRLAND_INSTANCE_SIGNATURE"))


def _hypr(*args: str, timeout: float = 1.0) -> str:
    try:
        return subprocess.run(["hyprctl", *args], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _clients() -> list:
    try:
        data = json.loads(_hypr("clients", "-j") or "[]")
    except ValueError:
        return []
    return data if isinstance(data, list) else []


def _active_client() -> dict:
    try:
        data = json.loads(_hypr("activewindow", "-j") or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _rect(client: dict):
    try:
        (x, y), (w, h) = client["at"], client["size"]
        return int(x), int(y), int(w), int(h)
    except (KeyError, TypeError, ValueError):
        return None


def prepare(pid: int) -> dict:
    """Before an OS window is made for a float: register the rule, and note the kitty window it floats over and the floats that exist already."""
    if not on_hyprland():
        return {}
    _hypr("dispatch", rule_lua())
    parent = _active_client()
    known = [c.get("address") for c in _clients() if c.get("class") == FLOAT_CLASS]
    return {"parent": _rect(parent) if parent.get("pid") == pid and parent.get("class") != FLOAT_CLASS else None, "known": known}


def place_later(pid: int, plan: dict) -> None:
    """In a thread (kitty's loop never waits on hyprctl): find the float's new OS window and put it over the middle of the kitty window."""
    if not plan or not plan.get("parent"):
        return

    def work() -> None:
        end = time.monotonic() + PLACE_WAIT_S
        while time.monotonic() < end:
            fresh = [c for c in _clients() if c.get("class") == FLOAT_CLASS and c.get("pid") == pid and c.get("address") not in plan["known"]]
            if fresh:
                for cmd in place_lua(str(fresh[-1].get("address") or ""), placement(plan["parent"])):
                    _hypr("dispatch", cmd)
                return
            time.sleep(0.05)

    threading.Thread(target=work, daemon=True).start()


# ── kitty side (the kitten calls these, inside kitty) ─────────────────────────
def _is_float_os(boss, os_window_id) -> bool:
    tm = boss.os_window_map.get(os_window_id)
    return tm is not None and getattr(tm, "wm_class", "") == FLOAT_CLASS


def _home_tab(boss, window):
    home = str((getattr(window, "user_vars", None) or {}).get(HOME_VAR) or "")
    tab = boss.tab_for_id(int(home)) if home.isdigit() else None
    return tab if tab is not None and not _is_float_os(boss, tab.os_window_id) else None


def _main_os_window(boss):
    return next((osw for osw, tm in boss.os_window_map.items() if getattr(tm, "wm_class", "") != FLOAT_CLASS), None)


def float_window(boss, window) -> bool:
    """Float this pane, or, when it already floats, put it back in the tab it came from (a new tab when that one is gone)."""
    if window is None or window.tabref() is None:
        return False
    tab = window.tabref()
    if _is_float_os(boss, tab.os_window_id):
        home = _home_tab(boss, window)
        window.set_user_var(HOME_VAR, None)
        window.set_user_var(MIN_VAR, None)
        if home is not None:
            boss._move_window_to(window, target_tab_id=home.id)
        else:
            main = _main_os_window(boss)
            boss._move_window_to(window, target_tab_id="new", target_os_window_id=main if main is not None else "new")
        return True
    if len(tab.windows) < 2 and len(boss.os_window_map.get(tab.os_window_id, [])) < 2:
        return False                                  # the only pane of the only tab: floating it would leave an empty kitty window
    window.set_user_var(HOME_VAR, str(tab.id))
    plan = prepare(os.getpid())
    osw = boss.add_os_window(wclass=FLOAT_CLASS)
    boss._move_window_to(window, target_tab_id="new", target_os_window_id=osw)
    place_later(os.getpid(), plan)
    return True


def new_float(boss, window) -> bool:
    """A new shell, floating, in the folder of the pane you are in."""
    tab = window.tabref() if window is not None else None
    if tab is None:
        return False
    cwd = ""
    try:
        cwd = window.get_cwd_of_child() or ""
    except Exception:
        cwd = ""
    plan = prepare(os.getpid())
    args = ["launch", "--type=os-window", f"--os-window-class={FLOAT_CLASS}", f"--var={HOME_VAR}={tab.id}"]
    if cwd and os.path.isdir(cwd):
        args.append(f"--cwd={cwd}")
    boss.call_remote_control(window, tuple(args))
    place_later(os.getpid(), plan)
    return True


def float_windows(boss) -> list:
    return [(osw, w) for osw, tm in boss.os_window_map.items() if getattr(tm, "wm_class", "") == FLOAT_CLASS for tab in tm for w in tab]


def minimize_toggle(boss) -> str:
    """Hide every float (they keep running), or, when all are hidden, bring them all back. Returns what it did."""
    from kitty.fast_data_types import toggle_os_window_visibility
    floats = float_windows(boss)
    if not floats:
        return "none"
    shown = [(osw, w) for osw, w in floats if str(w.user_vars.get(MIN_VAR) or "") != "1"]
    if shown:
        for osw, w in shown:
            w.set_user_var(MIN_VAR, "1")
            toggle_os_window_visibility(osw, False)
        return "minimized"
    for osw, w in floats:
        w.set_user_var(MIN_VAR, None)
        toggle_os_window_visibility(osw, True)
    boss.set_active_window(floats[-1][1], switch_os_window_if_needed=True)
    return "restored"


def show(boss, window_id: int) -> bool:
    """Bring one float back (from the palette) and focus it."""
    from kitty.fast_data_types import toggle_os_window_visibility
    w = boss.window_id_map.get(window_id)
    tab = w.tabref() if w is not None else None
    if tab is None or not _is_float_os(boss, tab.os_window_id):
        return False
    w.set_user_var(MIN_VAR, None)
    toggle_os_window_visibility(tab.os_window_id, True)
    boss.set_active_window(w, switch_os_window_if_needed=True)
    return True
