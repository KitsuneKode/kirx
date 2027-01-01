import os
import re
import sys
import time

import kittymux_inbox
import kittymux_journal
import kittymux_layout
import kittymux_quiet
import kittymux_switches

from .common import OK
from .sockets import _focused_socket, _ls, _no_socket, _own_kitty_socket, _socket_pid


_DURATION = re.compile(r"^(\d+(?:\.\d+)?)([smhd])$")


def parse_duration(text: str) -> float | None:
    m = _DURATION.match((text or "").strip().lower())
    return float(m.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)] if m else None


def mute_remaining(now: float | None = None) -> float:
    until = kittymux_quiet.mute_until(kittymux_layout.state_dir(), now)
    return max(0.0, until - (now if now is not None else time.time())) if until else 0.0


def notify_cmd(argv: list[str]) -> int:
    """`kirx notify status|mute [1h]|unmute|off|on|done off|done on` — quiet the popups and bells; everything still lands in the inbox, so nothing is lost."""
    sdir = kittymux_layout.state_dir()
    os.makedirs(sdir, mode=0o700, exist_ok=True)
    cmd = argv[0] if argv else "status"
    if cmd == "mute":
        span = parse_duration(argv[1] if len(argv) > 1 else "1h")
        if span is None or span <= 0 or span > kittymux_quiet.MAX_SPAN_S:
            print("usage: kirx notify mute [30m|1h|2d]   (up to 30 days)", file=sys.stderr)
            return 2
        until = kittymux_quiet.set_mute(sdir, span)
        print(f"{OK} popups and bells muted until {time.strftime('%H:%M', time.localtime(until))} — everything is still collected in `kirx inbox`")
        return 0
    if cmd == "unmute":
        kittymux_quiet.clear_mute(sdir)
        print(f"{OK} unmuted")
        return 0
    if cmd in ("off", "on"):
        kittymux_switches.set_switch(sdir, "notify", cmd == "on")
        print(f"{OK} notifications {cmd}")
        return 0
    if cmd == "done" and len(argv) > 1 and argv[1] in ("off", "on"):
        kittymux_switches.set_switch(sdir, "notify-done", argv[1] == "on")
        print(f"{OK} 'finished' notifications {argv[1]}")
        return 0
    if cmd == "status":
        left = mute_remaining()
        off = not kittymux_switches.enabled("notify", sdir)
        print("notifications:", "OFF" if off else (f"muted for another {kittymux_journal.human_span(left)}" if left else "on"))
        print("'finished' popups:", "on" if kittymux_switches.enabled("notify-done", sdir) else "off")
        print("bells:", "on (skipped where the compositor would steal focus)" if kittymux_switches.enabled("bell", sdir) else "off")
        unread = [e for e in kittymux_inbox.load(sdir) if e.get("status") == "unread"]
        print(f"inbox: {len(unread)} unread ({sum(1 for e in unread if e.get('severity') == 'needs-you')} need you)")
        return 0
    print("usage: kirx notify status | mute [30m|1h|2d] | unmute | off | on | done off|on", file=sys.stderr)
    return 2


def snooze(argv: list[str]) -> int:
    """`kirx snooze [1h] [--window ID] [--clear]` — no popups or bells for ONE agent window for a while (its events still reach the inbox). Stored in the private state dir
    (kittymux_quiet), never as a window variable: a program in the window could set that itself and silence its own "needs you"."""
    clear = "--clear" in argv
    wid = next((argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "--window"), os.environ.get("KITTY_WINDOW_ID", ""))
    span = parse_duration(next((a for a in argv if _DURATION.match(a)), "1h"))
    if not str(wid).isdigit():
        print("usage: kirx snooze [30m|1h|2d] [--window ID] [--clear]   (run it inside the window, or give --window)", file=sys.stderr)
        return 2
    if span is None or span <= 0 or span > kittymux_quiet.MAX_SPAN_S:
        print("kirx snooze: a duration like 30m, 1h or 2d (up to 30 days)", file=sys.stderr)
        return 2
    sock = _focused_socket()
    pid = _socket_pid(sock) if sock else None
    if not sock or pid is None:
        return _no_socket("snooze")
    if not any(str(w.get("id")) == str(wid) for o in (_ls(sock) or []) for t in o.get("tabs", []) for w in t.get("windows", [])):
        print(f"kirx snooze: kitty has no window {wid}", file=sys.stderr)
        return 1
    sdir = kittymux_layout.state_dir()
    if clear:
        kittymux_quiet.clear_snooze(sdir, pid, wid)
        print(f"{OK} snooze cleared")
        return 0
    until = kittymux_quiet.set_snooze(sdir, pid, wid, span)
    print(f"{OK} window {wid} snoozed until {time.strftime('%H:%M', time.localtime(until))}")
    return 0


def _mute_direct(argv: list[str], on: bool, verb: str) -> int | None:
    """`--pid P --window W`: mute one pane of a named kitty, as a client drawn outside kitty does (it knows both from tabs.json, and must
    never act on 'the focused kitty'). No socket: the mute is a file the scanner of that kitty reads on its next pass. None: not this form."""
    if "--pid" not in argv and "--window" not in argv:
        return None
    vals = {}
    for flag in ("--pid", "--window"):
        i = argv.index(flag) if flag in argv else -1
        v = argv[i + 1] if 0 <= i < len(argv) - 1 else ""
        if not v.isdigit() or argv.count(flag) != 1:
            print(f"usage: kirx {verb} --pid KITTY_PID --window WINDOW_ID", file=sys.stderr)
            return 2
        vals[flag] = int(v)
    if len(argv) != 4:      # exactly the two options: `--list`, a tab or a repeated flag beside them is a mistake, not a guess
        print(f"usage: kirx {verb} --pid KITTY_PID --window WINDOW_ID   (nothing else on the line)", file=sys.stderr)
        return 2
    pid = vals["--pid"]
    try:
        with open(f"/proc/{pid}/comm", encoding="utf-8") as f:
            alive = f.read().strip().startswith("kitty")
    except OSError:
        alive = False
    if not alive:
        print(f"kirx {verb}: no kitty runs as pid {pid}", file=sys.stderr)
        return 1
    changed = kittymux_quiet.set_muted(kittymux_layout.state_dir(), pid, vals["--window"], on)
    print(f"{OK} {verb}d window {vals['--window']}" if changed else f"window {vals['--window']} was {'already' if on else 'not'} muted")
    return 0


def mute_cmd(argv: list[str], on: bool) -> int:
    """`kirx mute [TAB] [--list]` / `kirx unmute [TAB]` — one agent stays listed (with a bell-slash) but sends no popup or bell and never counts as
    "needs you", until you unmute it. TAB: nothing = the tab you run it in, a number (the focused window's Nth tab), `id:N`, or words of its title.
    Stored per kitty in the private state dir (kittymux_quiet), never as a window variable. `agents.json` carries `muted` for other surfaces."""
    verb = "mute" if on else "unmute"
    if any(a in ("-h", "--help") for a in argv):
        print(f"usage: kirx {verb} [TAB]   (TAB: a number, id:N, or words of the title; none = the tab you are in)"
              f"\n       kirx {verb} --pid KITTY_PID --window WINDOW_ID" + ("\n       kirx mute --list" if on else ""))
        return 0
    direct = _mute_direct(argv, on, verb)
    if direct is not None:
        return direct
    sock = _focused_socket()
    if not sock:
        return _no_socket(verb)
    data = _ls(sock, fresh=True) or []
    pid = _socket_pid(sock)
    if pid is None:                                  # a socket not named mykitty-<pid> (a rig, a custom listen_on): the owner of its windows
        import kittymux_sockets
        pid = kittymux_sockets.target_pid(data) or None
    if pid is None:
        return _no_socket(verb)
    sdir = kittymux_layout.state_dir()
    if "--list" in argv:
        muted = kittymux_quiet.load_mutes(sdir, pid)
        rows = [(t.get("title") or "", w.get("id")) for o in data for t in o.get("tabs", []) for w in t.get("windows", []) if str(w.get("id")) in muted]
        if not rows:
            print("no agent is muted")
        for title, wid in rows:
            print(f"{wid:>6}  {kittymux_journal.redact_argv([title])[0] if title else ''}")
        return 0
    spec = " ".join(a for a in argv if not a.startswith("--"))
    here = os.environ.get("KITTY_WINDOW_ID") if sock == _own_kitty_socket() else None
    found = kittymux_quiet.tab_windows(data, spec, here)
    if found is None:
        print(f"kirx {verb}: no tab matches {spec!r}" if spec else f"usage: kirx {verb} [TAB]   (run it inside the tab, or name the tab)", file=sys.stderr)
        return 1 if spec else 2
    title, ids = found
    changed = [w for w in ids if kittymux_quiet.set_muted(sdir, pid, w, on)]
    what = title or f"window {ids[0]}"
    if on:
        print(f"{OK} muted {what}: no popups or bells, never 'needs you' (its events still reach the inbox)" if changed else f"{what} was already muted")
    else:
        print(f"{OK} unmuted {what}" if changed else f"{what} was not muted")
    return 0
