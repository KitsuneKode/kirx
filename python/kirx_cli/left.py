import os
import sys
import time

import kittymux_ask
import kittymux_kept
import kittymux_left
import kittymux_switches

from .common import BAD, OK, c


def left_cmd(argv: list[str]) -> int:
    """`kirx left [list] | end PID|all`: what runs on without a window: kept in Rex, or left behind by a closed pane."""
    sdir = kittymux_switches.state_dir()
    if argv == ["tidy"]:                             # the scanner, once an hour
        kittymux_kept.tidy(time.monotonic())
        return 0
    rows, kept = kittymux_left.load(sdir), kittymux_kept.alone()
    if argv in ([], ["list"]):
        if not rows and not kept:
            print("Nothing runs without a window.")
        for v in kept:
            name = kittymux_ask.program(kittymux_kept.command(v))
            print(f"  {v['pid']:<8} {name:<20} {c('2', _home(kittymux_kept.cwd(v)) + ('  at its prompt' if kittymux_kept.idle(v) else '  running') + '  kept')}")
        for r in rows:
            minutes = int(max(0, time.time() - r.get("t", 0)) // 60)
            why = "kirX may not end it" if r.get("refused") else "detached"
            print(f"  {r['pid']:<8} {r['name']:<20} {c('2', (r.get('where') or '') + f'  {minutes} min  {why}')}")
        if kept:
            print(c("2", "\n  open what is kept: start kitty, or kirx modal running"))
        if rows or kept:
            print(c("2", ("" if kept else "\n") + "  end one for good: kirx left end PID   (or: all)"))
        return 0
    if len(argv) == 2 and argv[0] == "end" and (argv[1] == "all" or argv[1].isdigit()):
        pick = [(r["name"], lambda r=r: kittymux_left.finish(sdir, r["pid"], r["start"])) for r in rows if argv[1] in ("all", str(r["pid"]))]
        pick += [(kittymux_ask.program(kittymux_kept.command(v)), lambda v=v: kittymux_kept.finish(v)) for v in kept if argv[1] in ("all", str(v["pid"]))]
        if not pick and argv[1] != "all":
            print(f"{BAD} {argv[1]} is not in the list. See: kirx left", file=sys.stderr)
            return 1
        bad = 0
        for name, finish in pick:
            gone = finish()
            bad += not gone
            print(f"{OK} {name} ended" if gone else f"{BAD} {name} is still running")
        return 1 if bad else 0
    print("usage: kirx left [list] | end PID|all", file=sys.stderr)
    return 2


def _home(path: str) -> str:
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path == home or path.startswith(home + "/") else path
