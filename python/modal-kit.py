# One modal overlay per tab: remember where the user was, host the UI on the largest pane, never stack modals.
#   kitten modal-kit.py palette
#   kitten modal-kit.py usage
# A no-UI kitten: it runs inside kitty and launches the real overlay kitten.
import os
import subprocess
import sys

from kittens.tui.handler import result_handler


def main(args):
    return ""


def _paths() -> str:
    here = os.path.dirname(os.path.realpath(_paths.__code__.co_filename))
    for d in (os.environ.get("KITTY_CONFIG_DIRECTORY") or os.path.expanduser("~/.config/kitty"), here):
        if d and d not in sys.path:
            sys.path.insert(0, d)
    return here


_SCRIPTS = {
    "palette": "palette-kit.py",
    "activity": "palette-kit.py",
    "themes": "palette-kit.py",
    "goto": "palette-kit.py",
    "forwards": "palette-kit.py",
    "usage": "sidebar-kit.py",
    "settings": "sidebar-kit.py",
}


def _kind(args) -> str:
    """kitty passes handle_result `[kitten path, …user args]`. The kind is whichever of those words names one."""
    for token in reversed(list(args or [])):
        if token in _SCRIPTS:
            return token
    return "palette"


def _close(boss, window_id: int) -> None:
    window = boss.window_id_map.get(int(window_id))
    if window is not None:
        boss.mark_window_for_close(window)


def _launch_overlay(boss, host, origin_id: int, kit: str, extra: tuple[str, ...] = ()) -> None:
    sock = getattr(boss, "listening_on", "") or ""
    args = ("--origin", str(origin_id), *extra)
    if not sock:
        boss.run_kitten_with_metadata(kit, args=args, window=host)
        return
    argv = ["kitty", "@", "--to", sock, "kitten", "--match", f"id:{host.id}", kit, *args]
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


@result_handler(no_ui=True)
def handle_result(args, answer, target_window_id, boss):
    here = _paths()
    import kittymux_modal as M

    kind = _kind(args)
    detail = ()
    if kind == "palette" and "--rex-detail" in args:
        from kittymux_palette import validate_action
        host, sid = (list(args[args.index("--rex-detail") + 1:]) + ["", ""])[:2]
        selected = validate_action({"op": "rex-session", "host": host, "id": sid})
        if selected is None:
            return
        detail = ("--rex-detail", selected["host"], selected["id"])
    origin_window = boss.window_id_map.get(target_window_id) or boss.active_window
    if origin_window is None:
        return
    tab = origin_window.tabref()
    if tab is None:
        return
    windows = list(tab)
    plan = M.modal_plan(windows, origin_window.id, kind)
    for wid in plan.get("close") or []:
        _close(boss, wid)
    if plan.get("action") == "toggle":
        return
    if plan.get("action") != "open":
        return
    host = boss.window_id_map.get(plan["host"]) or origin_window
    script = _SCRIPTS[kind]
    kit = os.path.join(here, script) if not script.startswith("/") else os.path.join(here, script)
    if kind == "palette":
        _launch_overlay(boss, host, plan["origin"], kit, detail)
    elif kind == "activity":
        _launch_overlay(boss, host, plan["origin"], kit, ("--activity",))
    elif kind == "themes":
        _launch_overlay(boss, host, plan["origin"], kit, ("--themes",))
    elif kind == "goto":
        _launch_overlay(boss, host, plan["origin"], kit, ("--goto",))
    elif kind == "forwards":
        _launch_overlay(boss, host, plan["origin"], kit, ("--forwards",))
    else:
        _launch_overlay(boss, host, plan["origin"], kit, ("--settings",) if kind == "settings" else ("--usage",))