import json
import os
import sys
import time

import kittymux_cliargs
import kittymux_layout

from .common import c
from .sockets import _focused_socket, _no_socket, _run, _socket_pid, _sockets


def describe_event(ev: dict) -> str:
    """One decision-log event as a human sentence (kittymux_scan._record writes them)."""
    if ev.get("kind") == "state":
        arrow = f"{ev.get('frm') or '·'} → {ev.get('to') or '·'}"
        return f"{arrow:<20} {ev.get('why', '')}"
    if ev.get("kind") == "closed":
        n, tab = ev.get("together", 1), ev.get("same_tab", 1)
        how = "with " + str(n - 1) + " other agent window" + ("s" if n > 2 else "") + (f" ({tab - 1} in the same tab)" if tab > 1 else "") + ": a tab or window was closed, the agent did not quit" if n > 1 else "alone: the agent quit or its window was closed"
        return f"{'window gone':<20} was {ev.get('last_state') or 'idle'} {ev.get('seen_ago', 0)} s earlier, {how}"
    if ev.get("kind") == "attention":
        return f"{'window-manager bell':<20} {ev.get('outcome', '')}"
    if ev.get("kind") == "agent-notification":
        return f"{'it announced ' + str(ev.get('what', '')):<20} {ev.get('outcome', '')}"
    if ev.get("kind") == "notify":
        worked = f" (worked {ev['worked']} s)" if ev.get("worked") is not None else ""
        return f"{'notify ' + str(ev.get('state', '')):<20} {ev.get('outcome', '')}{worked}"
    return json.dumps(ev, sort_keys=True)


def read_events(path: str, last: int = 25, wid: str | None = None) -> list[dict]:
    """The newest `last` decisions in a decisions-<pid>.jsonl (optionally one window's). Bad lines are skipped; a missing file is empty."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return []
    out = []
    for line in lines[-2000:]:
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if isinstance(ev, dict) and (wid is None or str(ev.get("w")) == wid):
            out.append(ev)
    return out[-max(1, last):]


def explain(argv: list[str]) -> int:
    """`explain [--window ID] [--last N] [--all] [--json]`: the current state of every agent pane with the reason, then the recent decisions."""
    wid, last, every, as_json = None, 25, False, False
    it = iter(argv)
    for a in it:
        if a == "--window":
            wid = kittymux_cliargs.take(it, a)
        elif a == "--last":
            try:
                last = int(kittymux_cliargs.take(it, a))
            except ValueError:
                print("kirx explain: --last needs a number", file=sys.stderr)
                return 2
        elif a == "--all":
            every = True
        elif a == "--json":
            as_json = True
        else:
            print("usage: kirx explain [--window ID] [--last N] [--all] [--json]", file=sys.stderr)
            return 2
    if wid is not None and not wid.isdigit():
        print("kirx explain: --window needs a window id (kitty @ ls)", file=sys.stderr)
        return 2
    socks = _sockets() if every else ([s] if (s := _focused_socket()) else [])
    if not socks:
        return _no_socket("explain")
    state_dir = kittymux_layout.state_dir()
    report = []
    for sock in socks:
        pid = _socket_pid(sock)
        if pid is None:
            continue
        titles = {}
        rc, out = _run(["kitty", "@", "--to", sock, "ls"], 4)
        try:
            for osw in json.loads(out) if rc == 0 else []:
                for tab in osw.get("tabs", []):
                    for w in tab.get("windows", []):
                        titles[str(w["id"])] = tab.get("title", "")
        except (ValueError, KeyError, TypeError):
            pass
        try:
            with open(os.path.join(state_dir, f"scan-{pid}.json"), encoding="utf-8") as f:
                verdicts = json.load(f)
        except (OSError, ValueError):
            verdicts = {}
        # explain prints what decided each state; the activity (text from the agent's screen) is not a reason, and output may be pasted
        now = {w: {k: x for k, x in v.items() if k != "activity"} for w, v in verdicts.items()
               if isinstance(v, dict) and v.get("state") and (wid is None or w == wid)}
        report.append({"pid": pid, "now": now, "titles": titles,
                       "events": read_events(os.path.join(state_dir, f"decisions-{pid}.jsonl"), last, wid)})
    if as_json:
        print(json.dumps(report, indent=1, sort_keys=True))
        return 0
    for r in report:
        print(c("1", f"kitty {r['pid']}"))
        if not r["now"]:
            print("  no agent panes right now" + (f" in window {wid}" if wid else ""))
        for w, v in sorted(r["now"].items(), key=lambda kv: int(kv[0])):
            title = (r["titles"].get(w, "") or "")[:28]
            state_txt = c("1", "%-8s" % v.get("state", ""))
            print("  win %-5s %-12s %s %-28s %s" % (w, v.get("agent", ""), state_txt, title, c("2", v.get("why", ""))))
        print(c("2", "\n  recent decisions (oldest first):") if r["events"] else c("2", "\n  no decisions recorded yet — they appear as agents change state"))
        for ev in r["events"]:
            clock = time.strftime("%H:%M:%S", time.localtime(float(ev.get("t", 0))))
            print("  %s  win %-5s %-10s %s" % (clock, ev.get("w", "?"), ev.get("agent", ""), describe_event(ev)))
        print()
    return 0
