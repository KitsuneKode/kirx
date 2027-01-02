import sys
import time

import kittymux_left
import kittymux_switches

from .common import BAD, OK, c


def left_cmd(argv: list[str]) -> int:
    """`kirx left [list] | end PID|all`: programs that run on after their pane was closed."""
    sdir = kittymux_switches.state_dir()
    rows = kittymux_left.load(sdir)
    if argv in ([], ["list"]):
        if not rows:
            print("Nothing was left running by a closed pane.")
        for r in rows:
            minutes = int(max(0, time.time() - r.get("t", 0)) // 60)
            why = "kirX could not end it" if r.get("refused") else "detached"
            print(f"  {r['pid']:<8} {r['name']:<20} {c('2', (r.get('where') or '') + f'  {minutes} min  {why}')}")
        if rows:
            print(c("2", "\n  end one for good: kirx left end PID   (or: all)"))
        return 0
    if len(argv) == 2 and argv[0] == "end" and (argv[1] == "all" or argv[1].isdecimal()):
        pick = [r for r in rows if argv[1] == "all" or str(r["pid"]) == argv[1]]
        if not pick and argv[1] != "all":
            print(f"{BAD} {argv[1]} is not in the list. See: kirx left", file=sys.stderr)
            return 1
        bad = [r for r in pick if not kittymux_left.finish(sdir, r["pid"], r["start"])]
        for r in pick:
            print(f"{BAD} {r['name']} is still running" if r in bad else f"{OK} {r['name']} ended")
        return 1 if bad else 0
    print("usage: kirx left [list] | end PID|all", file=sys.stderr)
    return 2
