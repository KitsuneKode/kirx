import json
import os
import sys
import time

import kittymux_inbox
import kittymux_launcher
import kittymux_layout
import kittymux_ledger
import kittymux_wmfocus

from .common import OK, c
from .sockets import _inbox_socket, _wm_run


_GLYPH = {"needs-you": "●", "warn": "⊘", "info": "·"}


def format_event(ev: dict, now: float, width: int = 110) -> str:
    """One inbox line: `● 12:03  claude  permission   <tab>  <what it said>  [agent+screen]`."""
    clock = time.strftime("%H:%M", time.localtime(float(ev.get("t", 0))))
    mark = ({"error": "!", "done": "✓"}.get(ev.get("kind")) or _GLYPH.get(ev.get("severity", "info"), "·")) if ev.get("status") == "unread" else " "
    extra = ""
    if ev.get("kind") == "limit" and ev.get("reset_at"):
        left = max(0, int(ev["reset_at"] - now))
        extra = f" (resets in {left // 3600}h {left % 3600 // 60:02d}m)" if left else " (reset time passed)"
    if ev.get("kind") == "done" and ev.get("confidence") == "low":
        extra += " (judged from the screen)"
    said = " ".join(str(ev.get("body") or ev.get("title") or "").split())   # one line: a bound request's rows are kept as rows
    srcs = "+".join(ev.get("sources", []))
    count = f" ×{ev['count']}" if ev.get("count", 1) > 1 else ""
    line = "%s %s  %-9s %-11s %-22s %s%s%s  [%s]" % (mark, clock, ev.get("agent", "")[:9], ev.get("kind", ""), (ev.get("tab") or "")[:22], said, extra, count, srcs)
    return line[:width]


def inbox_jump(ev: dict) -> int:
    """Focus the window an event is about (kitty remote control, then the window manager), and mark that window's events read."""
    if isinstance(ev.get("rex"), dict):
        from .actions import open_far
        return open_far(ev["rex"]["server"], ev["rex"]["session"], notice=ev["id"])
    sock = _inbox_socket(ev.get("pid"))
    if sock is None or not str(ev.get("w", "")).isdigit():
        print("kirx inbox: that kitty is no longer running (or has no control socket)", file=sys.stderr)
        return 1
    # kitty focuses the window (and its tab), then the compositor gets THAT OS window: one kitty often has several, on
    # other workspaces, and `focuswindow pid:` took whichever Hyprland listed first (kittymux_wmfocus).
    if not kittymux_wmfocus.focus(sock, ev["w"], ev.get("pid"), run=_wm_run, reveal=True):
        print("kirx inbox: that window is gone, or its OS window could not be raised", file=sys.stderr)
        return 1
    kittymux_inbox.ack(kittymux_layout.state_dir(), time.time(), window=ev["w"], pid=ev.get("pid"))
    return 0


def inbox(argv: list[str]) -> int:
    sdir = kittymux_layout.state_dir()
    now = time.time()
    cmd = argv[0] if argv and not argv[0].startswith("-") else "list"
    rest = argv[1:] if argv and not argv[0].startswith("-") else argv
    if cmd in ("ack", "read"):
        ids = [a for a in rest if not a.startswith("-")]
        if "--all" in rest:
            ids = [e["id"] for e in kittymux_inbox.load(sdir) if e.get("status") == "unread"]
        if not ids:
            print("usage: kirx inbox ack ID… | --all", file=sys.stderr)
            return 2
        kittymux_inbox.ack(sdir, now, ids=ids)
        print(f"{OK} marked {len(ids)} read")
        return 0
    if cmd == "clear":
        kittymux_inbox.clear(sdir, now, everything="--all" in rest)
        print(f"{OK} cleared")
        return 0
    if cmd == "jump":
        events = [e for e in kittymux_inbox.load(sdir) if e.get("status") == "unread"]
        ids = [a for a in rest if not a.startswith("-")]
        target = next((e for e in reversed(kittymux_inbox.load(sdir)) if ids and e["id"] == ids[0]), None) if ids else None
        if target is None and not ids:                  # the most pressing unread one: needs-you first, newest first
            ranked = sorted(events, key=lambda e: (e.get("severity") != "needs-you", -float(e.get("t", 0))))
            target = ranked[0] if ranked else None
        if target is None:
            print("kirx inbox: nothing to jump to", file=sys.stderr)
            return 1
        return inbox_jump(target)
    if cmd == "ledger":
        summ = kittymux_ledger.summary(kittymux_inbox.load(sdir), now)
        if "--json" in rest:
            print(json.dumps(summ, indent=1))
        else:
            print(kittymux_ledger.format_text(summ))
        return 0
    if cmd == "waybar" or "--waybar" in argv:
        print(json.dumps(kittymux_launcher.waybar_status(kittymux_inbox.load(sdir), now), ensure_ascii=False))
        return 0
    if cmd == "watch":
        seen, last = set(e["id"] for e in kittymux_inbox.load(sdir)), 0.0
        try:
            while True:
                try:
                    mtime = os.stat(kittymux_inbox.store_path(sdir)).st_mtime
                except OSError:
                    mtime = 0.0
                if mtime != last:
                    last = mtime
                    retained = kittymux_inbox.load(sdir)
                    for e in retained:
                        if e["id"] not in seen:
                            print(json.dumps(e, sort_keys=True), flush=True)
                    seen = {e["id"] for e in retained}
                time.sleep(0.5)
        except KeyboardInterrupt:
            return 0
    if cmd != "list":
        print("usage: kirx inbox [--all] [--json] [--limit N] | ack | clear | jump | watch | ledger", file=sys.stderr)
        return 2
    show_all, as_json, limit = "--all" in rest, "--json" in rest, 30
    if "--limit" in rest:
        try:
            limit = int(rest[rest.index("--limit") + 1])
        except (ValueError, IndexError):
            print("kirx inbox: --limit needs a number", file=sys.stderr)
            return 2
    events = kittymux_inbox.load(sdir)
    if as_json:
        size = max(0, limit) if "--limit" in rest else kittymux_inbox.SNAPSHOT_EVENTS
        print(json.dumps(kittymux_inbox.snapshot(events, now, limit=size), indent=1, sort_keys=True))
        return 0
    if not show_all:
        events = [e for e in events if e.get("status") == "unread"]
    events = list(reversed(events))[:max(1, limit)]
    if not events:
        print("inbox is empty" + ("" if show_all else " (nothing unread; --all shows what you have already seen)"))
        return 0
    for e in events:
        line = format_event(e, now)
        print(c("1", line) if e.get("status") == "unread" and e.get("severity") == "needs-you" else line)
    return 0
