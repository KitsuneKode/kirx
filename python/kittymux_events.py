"""One feed of what changed: agent states and inbox events, each with a cursor to go on from. `kirx events` prints it, MCP returns it.

Nothing is stored for a reader. The cursor is the last state number and the last inbox event it saw, so a reader that was away gets what it
missed: the newest state of each pane (not every state in between) and each retained inbox event. When the inbox has dropped the event it
stopped at, a `gap` comes first. Every event may come again after a restart, so act on its `id` or `revision`, not on its arrival."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import select
import sys
import time

import kittymux_answer as answer
import kittymux_inbox as inbox
import kittymux_mcp as mcp

VERSION = 1
CURSOR = r"1\.[0-9]{1,18}\.[0-9]{1,15}\.[0-9a-f]{16}"
NONE = "0" * 16                  # no inbox event yet
MAX_EVENTS = 100                 # in one MCP reply
RECHECK_S = 5.0                  # a kitty that was killed says nothing: its rows go by their age
REPLACED = 0x004 | 0x008 | 0x400 | 0x800


def _mark(event) -> tuple[int, str]:
    return int(float(event.get("t0") or event.get("t") or 0) * 1000), hashlib.sha256(str(event.get("id")).encode()).hexdigest()[:16]


def _agents(root):
    """(the highest state number ever published here, the live rows by theirs)."""
    rows = []
    for row in mcp.agents(root):
        if type(row.get("revision")) is not int:             # a kitty that runs an older kirX: its rounded time has to do
            row["revision"] = int(float(row.get("since") or 0) * 1_000_000)
        rows.append(row)
    top = mcp.document(root / "agents.json").get("revision")
    return max([top if type(top) is int else 0, *(r["revision"] for r in rows)]), sorted(rows, key=lambda r: r["revision"])


def now(root) -> str:
    """The cursor after everything that is there."""
    events = inbox.load(str(root))
    at, name = _mark(events[-1]) if events else (0, NONE)
    return f"1.{_agents(root)[0]}.{at}.{name}"


def after(root, cursor):
    """(live pane keys, events since `cursor`, the cursor after all of them)."""
    if not re.fullmatch(CURSOR, cursor):
        raise ValueError("not a cursor of kirx events")
    _, revision, at, name = cursor.split(".")
    revision, at, out = int(revision), int(at), []

    def add(what, /, **fields):
        out.append({"version": VERSION, "type": what, "cursor": f"1.{revision}.{at}.{name}", **fields})

    _, rows = _agents(root)
    for row in rows:
        if row["revision"] > revision:
            revision = row["revision"]
            add("state", **{k: row[k] for k in ("key", "agent", "state", "since", "revision", "title") if k in row})
    events = inbox.load(str(root))
    marks = [_mark(e) for e in events]
    here = next((i for i in reversed(range(len(marks))) if marks[i][1] == name), None)
    fresh = events[here + 1:] if here is not None else events
    if here is None and name != NONE:
        fresh = [e for e, (t, _) in zip(events, marks) if t >= at]
        add("gap")
    for event in fresh:
        at, name = _mark(event)
        row = mcp.fields(event, "id t kind severity status agent source title")
        add("inbox", **row, key=answer.event_key(event), body=mcp.redact(str(event.get("body") or ""))[:inbox.REQUEST_MAX])
    return sorted(r["key"] for r in rows), out, f"1.{revision}.{at}.{name}"


def wait(root, cursor, keys=(), timeout=10.0, *, live=None, cancelled=None):
    """`after`, once it has an event for `keys` (any pane when empty) or the live panes are no longer `live`. At `timeout` it has neither."""
    from kittymux_board_pane import watch
    until = time.monotonic() + timeout
    while True:
        fds = [watch(path, REPLACED) for path in (root / "agents.json", inbox.snapshot_path(str(root)))]      # armed before the read: nothing falls between
        try:
            panes, events, cursor = after(root, cursor)
            events = [e for e in events if not keys or e["type"] == "gap" or e.get("key") in keys]
            if keys:
                panes = [k for k in panes if k in keys]
            left = until - time.monotonic()
            if events or live is not None and panes != live or left <= 0:
                return panes, events, cursor
            deadline = time.monotonic() + min(left, 1.0 if None in fds else RECHECK_S)
            there = [fd for fd in fds if fd is not None]
            while (rest := deadline - time.monotonic()) > 0 and not select.select(there, [], [], rest if cancelled is None else min(rest, .25))[0]:
                if cancelled is not None and cancelled.is_set():
                    raise mcp.Unavailable("Wait cancelled.")
        finally:
            for fd in fds:
                if fd is not None:
                    os.close(fd)


def tool(root, after=None, keys=(), timeout=10.0, *, cancelled=None):
    """MCP: without `after` where to begin, with it what came since."""
    if after is None:
        return {"cursor": now(root), "live": sorted(r["key"] for r in mcp.agents(root)), "events": [], "timed_out": False}
    panes, events, cursor = wait(root, after, set(keys), min(timeout, 30), cancelled=cancelled)
    if len(events) > MAX_EVENTS:
        events = events[:MAX_EVENTS]
        cursor = events[-1]["cursor"]
    return {"cursor": cursor, "live": panes, "events": events, "timed_out": not events}


def _pane(text):
    found = re.fullmatch(mcp.PANE + r"|kitty:([1-9][0-9]{0,9}):([1-9][0-9]{0,9})", text)
    if not found:
        raise argparse.ArgumentTypeError("use the key or the id that kirx open printed")
    return "w%s.%s" % tuple(part for part in found.groups() if part)


def _cursor(text):
    if not re.fullmatch(CURSOR, text):
        raise argparse.ArgumentTypeError("not a cursor of kirx events")
    return text


def command(argv) -> int:
    parser = argparse.ArgumentParser(prog="kirx events", allow_abbrev=False, description="Print what changes, one JSON object per line, until you stop it.")
    parser.add_argument("--after", type=_cursor, metavar="CURSOR", help="go on from the cursor of the last line you handled")
    parser.add_argument("--pane", type=_pane, action="append", default=[], metavar="KEY", help="only this pane (repeatable)")
    parser.add_argument("--once", action="store_true", help="stop after the first change")
    parser.add_argument("--timeout", type=float, metavar="SECONDS", help="stop after this time (with --once: exit 1)")
    try:
        args = parser.parse_args(argv)
        if args.timeout is not None and not 0 <= args.timeout <= 86400:
            parser.error("--timeout takes 0 to 86400 seconds")
    except SystemExit as exc:
        return exc.code
    root, keys = Path(mcp.layout.state_dir()), set(args.pane)
    until = None if args.timeout is None else time.monotonic() + args.timeout
    cursor, live = args.after or now(root), None
    try:
        while True:
            left = 3600.0 if until is None else max(0.0, until - time.monotonic())
            before = cursor
            panes, events, cursor = wait(root, cursor, keys, left, live=live if live is not None else [None])
            if panes != live:
                live = panes
                print(json.dumps({"version": VERSION, "type": "live", "cursor": before, "keys": panes}), flush=True)      # whoever stops here has missed nothing
            for event in events:
                print(json.dumps(event, ensure_ascii=False), flush=True)
            if args.once and events:
                return 0
            if until is not None and time.monotonic() >= until:
                return int(args.once)
    except KeyboardInterrupt:
        return 0
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except (mcp.Unavailable, ValueError, OSError) as exc:
        print(f"kirx events: {exc}", file=sys.stderr)
        return 1
