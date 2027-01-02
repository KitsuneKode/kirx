import os
import sys
import time

import kittymux_ask
import kittymux_kept
import kittymux_left
import kittymux_switches
from kittymux_place import clean

from .common import BAD, OK, c
from .sockets import _ls, _sockets


def left_cmd(argv: list[str]) -> int:
    """`kirx left [list] | end PID|all`: what runs on without a window: kept in Rex, or left behind by a closed pane. `--seen` is what the
    card's question named (kittymux_kept.now)."""
    sdir = kittymux_switches.state_dir()
    rows = kittymux_left.load(sdir)
    kept = kittymux_kept.alone(theirs=kittymux_kept.again(_in_rex()))
    seen = argv.pop() if argv[2:3] == ["--seen"] and len(argv) == 4 else ""
    if seen:
        argv.pop()
    if argv in ([], ["list"]):
        if not rows and not kept:
            print("Nothing runs without a window.")
        for v in kept:
            name = kittymux_ask.program(kittymux_kept.command(v))
            print(f"  {v['pid']:<8} {name:<20} {c('2', _home(kittymux_kept.cwd(v)) + f'  {kittymux_left.age(v)}  kept')}")
        for r in rows:
            minutes = int(max(0, time.time() - r.get("t", 0)) // 60)
            why = "kirX could not end it" if r.get("refused") else "detached"
            print(f"  {r['pid']:<8} {clean(r['name']):<20} {c('2', clean(r.get('where') or '') + f'  {minutes} min  {why}')}")
        if kept:
            print(c("2", "\n  open what is kept: start kitty, or kirx modal running"))
        if rows or kept:
            print(c("2", ("" if kept else "\n") + "  end one for good: kirx left end PID" + ("   (all: everything that is detached)" if rows else "")))
        return 0
    if len(argv) == 2 and argv[0] == "end" and (argv[1] == "all" or argv[1].isdecimal()):
        pick = [(clean(r["name"]), lambda r=r: kittymux_left.finish(sdir, r["pid"], r["start"])) for r in rows if argv[1] in ("all", str(r["pid"]))]
        pick += [(kittymux_ask.program(kittymux_kept.command(v)), lambda v=v: _end(v, seen)) for v in kept if argv[1] == str(v["pid"])]       # never by "all"
        if not pick and argv[1].isdecimal():
            print(f"{BAD} {argv[1]} is not in the list. See: kirx left", file=sys.stderr)
            return 1
        bad = 0
        for name, finish in pick:
            gone = finish()
            if gone is None:
                print(f"{name} was not ended")
                if seen:
                    return kittymux_kept.CHANGED
                continue
            bad += not gone
            print(f"{OK} {name} ended" if gone else f"{BAD} {name} is still running")
        return 1 if bad else 0
    print("usage: kirx left [list] | end PID|all", file=sys.stderr)
    return 2


def _in_rex() -> list:
    """What this computer's Rex runs without a window in any kitty."""
    import kittymux_rexclient as RC
    if kittymux_kept.lacking():
        return []
    try:
        return RC.running(kittymux_kept.server(), [w for sock in _sockets() for w in _ls(sock) or []])
    except (OSError, ValueError, KeyError, RC.RA.ProtocolError):
        return []


def _end(view: dict, seen: str) -> bool | None:
    """End it. A person is asked first, by what runs there now, and again when that changed meanwhile. None: it was not ended."""
    while True:
        agreed = seen
        if not seen and sys.stdin.isatty():
            agreed = kittymux_kept.now(view)
            name, jobs = kittymux_kept.said(agreed)
            question = f"End {name} in {_home(kittymux_kept.cwd(view))}{' and, in the background, ' + kittymux_kept.among(jobs) if jobs else ''}? It will be lost. [y/N] "
            try:
                if input(question).strip().lower() not in ("y", "yes"):
                    return None
            except EOFError:
                return None
        gone = kittymux_kept.finish(view, agreed)
        if gone is not None or seen:
            return gone


def _home(path: str) -> str:
    home = os.path.expanduser("~")
    return clean("~" + path[len(home):] if path == home or path.startswith(home + "/") else path)
