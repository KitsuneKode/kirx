import json
import os
import sys
import time

import kittymux_agents
import kittymux_inbox
import kittymux_layout
import kittymux_rexattach
import kittymux_rexclient
import kittymux_rexhost

from . import CLI_PATH
from .rex_context import PaneUnknown, _rex_pane_ctx
from .sockets import _no_socket, _own_kitty_socket


def run(argv: list[str]) -> int:
    server, label, where, run_cwd, sid = None, "", "tab", "", ""
    cmd_argv: list[str] = []
    i = 1
    while i < len(argv):
        tok = argv[i]
        if tok == "--":
            cmd_argv = argv[i + 1:]
            break
        elif tok == "-S" and i + 1 < len(argv):
            server = argv[i + 1]; i += 2
        elif tok == "--label" and i + 1 < len(argv):
            label = argv[i + 1]; i += 2
        elif tok == "--cwd" and i + 1 < len(argv):
            run_cwd = os.path.abspath(os.path.expanduser(argv[i + 1])); i += 2
        elif tok in ("--session", "--session-id") and i + 1 < len(argv):
            sid = argv[i + 1]; i += 2
        elif tok in ("--tab", "--vsplit", "--hsplit", "--split"):
            where = "vsplit" if tok == "--split" else tok[2:]; i += 1
        elif tok.startswith("-"):
            print("usage: kirx rex run [--tab|--vsplit|--hsplit] [--label NAME] [--cwd DIR] [--session ID] [-S SERVER] -- CMD [ARGS...]", file=sys.stderr)
            return 2
        else:
            cmd_argv = argv[i:]
            break
    if not cmd_argv:
        print("usage: kirx rex run [--tab|--vsplit|--hsplit] [--label NAME] [--cwd DIR] [--session ID] [-S SERVER] -- CMD [ARGS...]", file=sys.stderr)
        return 2
    sock = _own_kitty_socket()
    if not sock:
        return _no_socket("rex run")
    try:
        ctx = _rex_pane_ctx(sock)
    except PaneUnknown as err:
        print(f"kirx rex run: {err}", file=sys.stderr)
        return 1
    server = server or ctx["server"] or None
    ctx = kittymux_rexhost.pane_context(ctx, server, sid)
    sid = sid or ctx["session_id"]
    agent = kittymux_agents.agent_in(cmd_argv[:1]) or ""
    theme = kittymux_rexclient.active_theme_args(kittymux_layout.state_dir()) or None
    try:
        ctrl, srv = kittymux_rexclient.connect_client(server)
        try:
            use_cwd = run_cwd or (kittymux_rexclient.query_block_pwd(ctrl, ctx["session_id"], ctx["block_id"]) if ctx["session_id"] and ctx["block_id"] else "") or kittymux_rexhost.folder(srv)
            if not sid:
                sessions_list = ctrl.call("session.list", {}).get("sessions") or []
                if sessions_list:
                    sid = sessions_list[0]["session_id"]
                else:
                    sid, view = kittymux_rexclient.resolve_or_create_session(
                        ctrl, create=True, label=label, cwd=use_cwd, command=cmd_argv, theme=theme, interactive=True)
                    res = kittymux_rexclient.open_workspace_in_kitty(sock, CLI_PATH, srv, view, agent=agent)
                    if res["failed"]:
                        print(f"kirx rex run: {len(res['failed'])} pane launch(es) failed", file=sys.stderr)
                        return 1
                    print(res["opened"][0] if res["opened"] else sid)
                    return 0
            title = label or os.path.basename(cmd_argv[0]) or "Rex"
            if where == "tab":
                nwid, nbid = kittymux_rexclient.create_window(
                    ctrl, sid, label=title, cwd=use_cwd, command=cmd_argv, theme=theme, interactive=True)
                loc, anchor = "tab", None
            else:
                direction = "vertical" if where == "hsplit" else "horizontal"
                nbid = kittymux_rexclient.create_split(
                    ctrl, sid, ctx["block_id"] or None, direction=direction, cwd=use_cwd,
                    command=cmd_argv, theme=theme, interactive=True)
                nwid = ctx["window_id"] or ""
                loc = "hsplit" if where == "hsplit" else "vsplit"
                anchor = int(os.environ["KITTY_WINDOW_ID"]) if os.environ.get("KITTY_WINDOW_ID", "").isdecimal() else None
        finally:
            ctrl.ws.close(graceful=True)
        kid = kittymux_rexclient.launch_attached_pane(
            sock, CLI_PATH, srv, sid, nwid, nbid,
            location=loc, tab_title=title, pane_title=title, anchor_kitty_id=anchor, agent=agent)
        if kid is None:
            kittymux_rexclient.best_effort_close_block(srv, sid, nbid, sock=sock)
            return 1
        print(kid)
        return 0
    except (OSError, ValueError, kittymux_rexattach.ProtocolError) as err:
        print(f"kirx rex run: {err}", file=sys.stderr)
        return 1


def workspace(argv: list[str], *, start_empty: bool) -> int:
    notice = os.environ.pop("KIRX_REX_NOTICE", "")       # for this command only, never its children
    server, label, create, want_json, pos = None, "", False, False, []
    i = 1
    while i < len(argv):
        if argv[i] == "-S" and i + 1 < len(argv):
            server = argv[i + 1]; i += 2
        elif argv[i] == "--label" and i + 1 < len(argv):
            label = argv[i + 1]; i += 2
        elif argv[i] == "--new":
            create = True; i += 1
        elif argv[i] == "--json":
            want_json = True; i += 1
        elif argv[i].startswith("-"):
            print("usage: kirx rex workspace [SESSION] [--new] [--label NAME] [-S SERVER] [--json]", file=sys.stderr)
            return 2
        else:
            pos.append(argv[i]); i += 1
    if len(pos) > 1:
        print("usage: kirx rex workspace [SESSION] [--new] [--label NAME] [-S SERVER] [--json]", file=sys.stderr)
        return 2
    sock = _own_kitty_socket()
    if not sock:
        return _no_socket("rex workspace")
    theme = kittymux_rexclient.active_theme_args(kittymux_layout.state_dir()) or None
    try:
        ctrl, srv = kittymux_rexclient.connect_client(server)
        try:
            _sid, view = kittymux_rexclient.resolve_or_create_session(
                ctrl, pos[0] if pos else None, create=create, label=label, cwd=kittymux_rexhost.folder(srv), theme=theme)
            # Only the palette's explicit empty-session choice may start a shell.
            # Recheck the attached view in case another client got there first.
            if start_empty and pos == [_sid] and view.get("session_id") == _sid and view.get("windows", []) == []:
                kittymux_rexclient.create_window(ctrl, _sid, cwd=kittymux_rexhost.folder(srv), theme=theme)
                view = ctrl.call("session.attach", {"session_id": _sid})["view"]
        finally:
            ctrl.ws.close(graceful=True)
        res = kittymux_rexclient.open_workspace_in_kitty(sock, CLI_PATH, srv, view)
    except (OSError, ValueError, kittymux_rexattach.ProtocolError) as err:
        print(f"kirx rex workspace: {err}", file=sys.stderr)
        return 1
    if want_json:
        print(json.dumps(res))
    else:
        print(f"workspace {res['label']} ({res['session_id']}): opened {len(res['opened'])}, reused {len(res['reused'])}, failed {len(res['failed'])}")
    if notice and not res["failed"] and (res["opened"] or res["reused"]):
        kittymux_inbox.ack(kittymux_layout.state_dir(), time.time(), ids=[notice])
    return int(bool(res["failed"]))
