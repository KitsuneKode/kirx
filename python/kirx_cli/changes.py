import json
import os
import sys
import time

import kittymux_changes
import kittymux_journal
import kittymux_launcher
import kittymux_layout
import kittymux_place

from .common import c
from .sockets import _focused_socket, _ls, _no_socket, _socket_pid


def checkpoint(argv: list[str]) -> int:
    """`kirx checkpoint start|finish --pid KITTY_PID --window ID --cwd DIR` — internal: the scanner runs it detached when an agent's run starts / ends (kittymux_changes)."""
    kind = argv[0] if argv else ""
    opt = lambda name: next((argv[i + 1] for i, a in enumerate(argv[:-1]) if a == name), "")       # noqa: E731
    pid, wid, cwd = opt("--pid"), opt("--window"), opt("--cwd")
    if kind not in ("start", "finish") or not pid.isdigit() or not wid.isdigit() or not os.path.isdir(cwd):
        print("usage: kirx checkpoint start|finish --pid KITTY_PID --window ID --cwd DIR", file=sys.stderr)
        return 2
    sdir = kittymux_layout.state_dir()
    ok = kittymux_changes.start(sdir, int(pid), int(wid), cwd) if kind == "start" else kittymux_changes.finish(sdir, int(pid), int(wid), cwd) is not None
    if kind == "start":
        kittymux_changes.prune_stores(sdir)
    return 0 if ok else 1


def changes_cmd(argv: list[str]) -> int:
    """`kirx changes [--window ID] [--files] [--diff] [--json] [--all]` — what the agent in a window changed since its run started (or since HEAD when kittymux was not watching
    at the start): `7 files +142 −30` and the biggest files. Computed now, so it is right even mid-run. `--all`: the cached summary of every window in this kitty (no git)."""
    unknown = [a for a in argv if a.startswith("-") and a not in ("--files", "--json", "--all", "--window", "--diff")]
    if unknown:
        print(f"kirx changes: unknown option {unknown[0]}   usage: kirx changes [--window ID] [--files] [--diff] [--json] [--all]", file=sys.stderr)
        return 2
    if "--diff" in argv and "--all" in argv:
        print("kirx changes: --diff selects one window; omit --all", file=sys.stderr)
        return 2
    sock = _focused_socket()
    pid = _socket_pid(sock) if sock else None
    if pid is None:
        return _no_socket("changes")
    sdir = kittymux_layout.state_dir()
    wins = {str(w["id"]): (w, t.get("title", "")) for o in (_ls(sock) or []) for t in o.get("tabs", []) for w in t.get("windows", [])}
    if "--all" in argv:
        cache = kittymux_changes.load(sdir, pid)
        shown = 0
        for wid, (w, title) in wins.items():
            text = kittymux_changes.format_summary((cache.get(wid) or {}).get("summary"))
            if text:
                shown += 1
                print(f"  window {wid:<4} {kittymux_launcher.clean_text(title, 40):<40} {text}")
        if not shown:
            print("no agent run has finished in this kitty yet")
        return 0
    wid = next((argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "--window"), os.environ.get("KITTY_WINDOW_ID", ""))
    if not str(wid).isdigit() or wid not in wins:
        print("kirx changes: run it inside an agent window, or give --window ID", file=sys.stderr)
        return 2
    cwd = wins[wid][0].get("cwd", "")
    summary = kittymux_changes.finish(sdir, pid, int(wid), cwd)
    if summary is None:
        print(f"kirx changes: {kittymux_launcher.clean_text(cwd, 80) or 'this window'} is not a git repository (or git could not read it)", file=sys.stderr)
        return 1
    entry = kittymux_changes.load(sdir, pid).get(wid, {})
    since = f"since its run started {kittymux_journal.human_span(time.time() - entry['base_ts'])} ago" if entry.get("vs") == "run" and entry.get("base_ts") else "compared with HEAD (kittymux was not watching when the run started)"
    patch = kittymux_changes.patch(entry, sdir) if "--diff" in argv else None
    if "--diff" in argv and patch is None:
        print("kirx changes: checkpoint patch unavailable; refresh the checkpoint and retry", file=sys.stderr)
        return 1
    if patch is not None:
        patch["text"] = "\n".join(kittymux_place.clean_line(line) for line in patch["text"].split("\n"))
    if "--json" in argv:
        print(json.dumps({"window": int(wid), "vs": entry.get("vs"), **summary, **({"patch": patch} if patch is not None else {})}, indent=1))
        return 0
    print(f"{kittymux_changes.format_summary(summary)}   {c('2', since)}")
    if patch is not None:
        print(patch["text"], end="" if patch["text"].endswith("\n") else "\n")
        if patch["truncated"]:
            print("\n[patch truncated at 256 KiB / 2000 lines]")
        return 0
    if "--files" in argv or summary["files"] <= 12:
        for f in summary.get("files_list", [])[:40]:
            a, d = ("bin" if f["add"] is None else f"+{f['add']}"), ("" if f["del"] is None else f"−{f['del']}")
            print(f"  {a:>6} {d:>6}  {kittymux_launcher.clean_text(f['path'], 100)}")
    return 0
