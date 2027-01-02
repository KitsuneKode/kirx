import json
import os
import shlex
import sys

import kittymux_cliargs
import kittymux_layout
import kittymux_rexattach
import kittymux_rexclient
import kittymux_switches

from . import CLI_PATH
from .common import WARN
from .rex_context import PaneUnknown, _rex_pane_ctx
from .sockets import _ls, _no_socket, _own_kitty_socket, _run


def rex_cmd(argv: list[str], *, start_empty=False) -> int:
    sub = argv[0] if argv else ""
    if sub == "running":
        return running(argv)
    if sub == "status":
        return status(argv)
    if sub == "setup":
        return setup(argv)
    if sub == "mode":
        return mode(argv)
    if sub == "restore":
        return restore(argv)
    if sub == "detach":
        return detach(argv)
    if sub == "run":
        from .rex_workspace import run
        return run(argv)
    if sub == "workspace":
        from .rex_workspace import workspace
        return workspace(argv, start_empty=start_empty)
    if sub in ("new-tab", "split", "close", "undo-close", "rename", "zoom", "sync-theme"):
        from .rex_panes import pane_action
        return pane_action(argv)
    if sub == "forward":
        from .rex_files import forward
        return forward(argv)
    if sub == "drop":
        from .rex_files import drop
        return drop(argv)
    from .rex_attach import attach_or_open
    return attach_or_open(argv)


def running(argv: list[str]) -> int:
    args = iter(argv[1:])
    server, want_json = None, False
    for arg in args:
        if arg == "-S" and server is None:
            server = kittymux_cliargs.take(args, arg)
        elif arg == "--json" and not want_json:
            want_json = True
        else:
            print("usage: kirx rex running [--json] [-S SERVER]", file=sys.stderr)
            return 2
    sock = _own_kitty_socket()
    data = _ls(sock, fresh=True) if sock else None
    if not data:
        return _no_socket("rex running")
    if server is None:
        server = kittymux_rexclient.running_server(data, os.environ.get("KITTY_WINDOW_ID", ""))
    try:
        rows = kittymux_rexclient.running(server, data)
    except (OSError, ValueError, KeyError, kittymux_rexattach.ProtocolError):
        print("Could not read the Rex server. Check kirx rex status.", file=sys.stderr)
        return 1
    if want_json:
        print(json.dumps(rows))
    elif not rows:
        print("No Rex panes are waiting to be opened here.")
    else:
        for row in rows:
            print("{name}  {folder}  {program}  {state}  {age}".format(**row))
    return 0


def status(argv: list[str]) -> int:
    want_json = "--json" in argv[1:]
    server = None
    i = 1
    while i < len(argv):
        if argv[i] == "-S" and i + 1 < len(argv):
            server = argv[i + 1]; i += 2
        elif argv[i] == "--json":
            i += 1
        else:
            print("usage: kirx rex status [-S SERVER] [--json]", file=sys.stderr)
            return 2
    st = kittymux_rexclient.local_status(server)
    if want_json:
        print(json.dumps(st))
    else:
        up = f" ({st['uptime']})" if st["uptime"] else ""
        print(f"Rex server: {st['state']}{up}")
        print(f"  binary:   {st['binary'] or 'not installed (' + st['install_url'] + ')'}")
        print(f"  socket:   {st['socket']} ({'present' if st['socket_exists'] else 'missing'})")
        print(f"  sessions: {st['sessions']}")
        print(f"  systemd:  {st['systemd_unit']} · linger: {st['linger']}")
    return 0 if st["installed"] else 1


def setup(argv: list[str]) -> int:
    start = "--start" in argv[1:]
    inst = "--install-service" in argv[1:]
    linger = "--linger" in argv[1:]
    skills = "--skills" in argv[1:]
    unknown = [a for a in argv[1:] if a not in ("--start", "--install-service", "--linger", "--skills")]
    if unknown:
        print("usage: kirx rex setup [--start] [--install-service] [--linger] [--skills]", file=sys.stderr)
        return 2
    rc, lines = kittymux_rexclient.run_setup(start=start, install_service=inst, enable_linger=linger, setup_skills=skills)
    for ln in lines:
        print(ln, file=sys.stderr if rc else sys.stdout)
    return rc


def mode(argv: list[str]) -> int:
    sdir = kittymux_layout.state_dir()
    arg = argv[1] if len(argv) > 1 else "status"
    if len(argv) > 2 or arg not in ("on", "off", "toggle", "status"):
        print("usage: kirx rex mode [on|off|toggle|status]", file=sys.stderr)
        return 2
    cur, cur_where, cur_what = kittymux_switches.resolve("rex-persist", sdir)
    if arg == "status":
        st = kittymux_rexclient.local_status()
        print(f"Keep tabs running: {'on' if cur else 'off'} (local Rex server: {st['state']})")
        if cur_where == "env":
            print(f"{WARN} {cur_what} is set in this shell's environment and wins over this setting", file=sys.stderr)
        return 0
    want = (not cur) if arg == "toggle" else (arg == "on")
    try:
        kittymux_switches.set_switch(sdir, "rex-persist", want)
    except OSError as err:
        print(f"kirx rex mode: cannot save the setting in {sdir}: {err}", file=sys.stderr)
        return 1
    now, where, what = kittymux_switches.resolve("rex-persist", sdir)
    st = kittymux_rexclient.local_status()
    print(f"Keep tabs running: {'on' if now else 'off'} (local Rex server: {st['state']})")
    if where == "env":
        print(f"{WARN} {what} is set in this shell's environment and wins over this setting", file=sys.stderr)
    return 0


def restore(argv: list[str]) -> int:
    server, all_sessions, want_json = None, False, False
    i = 1
    while i < len(argv):
        if argv[i] == "-S" and i + 1 < len(argv):
            server = argv[i + 1]; i += 2
        elif argv[i] == "--all":
            all_sessions = True; i += 1
        elif argv[i] == "--json":
            want_json = True; i += 1
        else:
            print("usage: kirx rex restore [--all] [-S SERVER] [--json]", file=sys.stderr)
            return 2
    sock = _own_kitty_socket()
    if not sock:
        return _no_socket("rex restore")
    try:
        res = kittymux_rexclient.restore_workspaces(sock, CLI_PATH, server, all_sessions=all_sessions)
    except (OSError, ValueError, kittymux_rexattach.ProtocolError) as err:
        print(f"kirx rex restore: {err}", file=sys.stderr)
        return 1
    if want_json:
        print(json.dumps(res))
    elif res.get("skipped"):
        print(f"kirx rex restore: {res['skipped']}", file=sys.stderr)
        pane = os.environ.get("KITTY_WINDOW_ID", "")
        if pane.isdecimal() and not sys.stderr.isatty() and "palette" in res["skipped"]:
            kittymux_rexclient._kitty_rc(sock, "action", "--match", f"id:{pane}",
                                        "show_error Rex " + shlex.quote(res["skipped"]))
    elif res["sessions"] == 0:
        print("no live Rex sessions to restore")
    else:
        print(f"{res['sessions']} workspace(s): opened {res['opened']}, reused {res['reused']}, failed {res['failed']}")
    return int(bool(res["failed"] or res.get("skipped")))


def detach(argv: list[str]) -> int:
    if len(argv) > 1:
        print("usage: kirx rex detach", file=sys.stderr)
        return 2
    sock = _own_kitty_socket()
    if not sock:
        return _no_socket("rex detach")
    try:
        ctx = _rex_pane_ctx(sock)
    except PaneUnknown as err:
        print(f"kirx rex detach: {err}", file=sys.stderr)
        return 1
    if not ctx["block_id"]:
        print("kirx rex detach: current pane is not attached to a Rex block", file=sys.stderr)
        return 2
    pane = os.environ.get("KITTY_WINDOW_ID", "")
    if not pane.isdecimal() or _run(["kitty", "@", "--to", sock, "close-window", "--match", f"id:{pane}"], 4)[0] != 0:
        print("kirx rex detach: could not close this Kitty pane", file=sys.stderr)
        return 1
    print(f"detached {ctx['block_id']} (still running on rex-server)")
    return 0
