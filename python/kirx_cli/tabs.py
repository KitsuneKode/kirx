import json
import sys

import kittymux_skill
import kittymux_switches

from .common import c


def tabs_cmd(argv: list[str]) -> int:
    """`kirx tabs [--json]` — print live tabs across running kitties from `$KITTYMUX_STATE/tabs.json`."""
    usage = "usage: kirx tabs [--json]"
    if argv in (["-h"], ["--help"], ["help"]):
        print(usage)
        return 0
    if any(a != "--json" for a in argv):
        print(usage, file=sys.stderr)
        return 2
    windows = kittymux_skill.load_live_tabs(kittymux_switches.state_dir())
    if "--json" in argv:
        print(json.dumps({"version": 1, "windows": windows}, indent=2))
        return 0
    if not windows:
        print("no live tabs published in tabs.json yet")
        return 0
    import kittymux_rex
    for win in windows:
        host = kittymux_rex.machine()
        pid = win.get("kitty_pid", "?")
        print(c("1", f"{host} (pid {pid})"))
        for tab in win.get("tabs") or []:
            state = tab.get("state") or "idle"
            title = tab.get("title") or "tab"
            proj = tab.get("project") or ""
            branch = tab.get("branch") or ""
            where = f"  {proj}" + (f" ({branch})" if branch else "") if proj else ""
            print(f"  [{state:<7}] {title}{where}")
    return 0
