import json
import sys

import kittymux_switches
import kittymux_tabsnap
import kittymux_target


def target_cmd(argv: list[str]) -> int:
    """`kirx target QUERY` — the one pane that name belongs to. Exit 3 names every match and changes nothing."""
    usage = "usage: kirx target QUERY"
    if argv in (["-h"], ["--help"], ["help"]) or not argv:
        print(usage)
        return 0 if argv else 2
    if len(argv) != 1:
        print(usage, file=sys.stderr)
        return 2
    path = kittymux_tabsnap.path_for(kittymux_switches.state_dir())
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.loads(fh.read())
    except (OSError, ValueError):
        doc = {}
    try:
        row = kittymux_target.resolve(kittymux_target.members_of(doc, kittymux_target.pid_alive), argv[0])
    except kittymux_target.Ambiguous as e:
        print(f"ambiguous: {len(e.candidates)} panes", file=sys.stderr)
        for cand in e.candidates:
            print(f"  {cand['kid'] or cand['id']}  {cand['title']}", file=sys.stderr)
        return 3
    except kittymux_target.Missing:
        print(f"no pane named {argv[0]!r}", file=sys.stderr)
        return 1
    print(json.dumps(row))
    return 0
