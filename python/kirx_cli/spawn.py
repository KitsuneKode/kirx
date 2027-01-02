import os
import shutil
import sys

import kittymux_cliargs
import kittymux_launcher
import kittymux_layout
import kittymux_kept
import kittymux_rexclient
import kittymux_rexssh
import kittymux_switches

from . import CLI_PATH, HOME_DIR
from .common import BAD, OK
from .rex_context import PaneUnknown, _rex_pane_ctx
from .sockets import _focus_cwd, _focus_wm, _focused_socket, _launch, _launch_tab_before_scratch, _no_socket, _notify, _socket_pid


def _spawn_in_rex(sock: str, ctx: dict, agent: str, exe: str, where: str, cwd: str | None, source: str | None) -> bool:
    """Spawn an agent in the Rex server of this pane, or in this computer's (persistent across Kitty restarts/crashes), and attach Kitty."""
    srv_arg = ctx["server"] or None
    if not srv_arg and not kittymux_rexclient.is_local_rex_ready():
        return False
    sdir = kittymux_layout.state_dir()
    theme = kittymux_rexclient.active_theme_args(sdir) or None
    try:
        ctrl, srv = kittymux_rexclient.connect_client(srv_arg)
        try:
            use_cwd = cwd or ""
            if not use_cwd and ctx["session_id"] and ctx["block_id"]:
                use_cwd = kittymux_rexclient.query_block_pwd(ctrl, ctx["session_id"], ctx["block_id"])
            if not use_cwd and not kittymux_rexssh.is_address(srv):      # a folder of this computer is none of that machine's
                use_cwd = _focus_cwd(sock) or os.getcwd()
            sid = ctx["session_id"]
            if not sid:
                sessions = ctrl.call("session.list", {}).get("sessions") or []
                if sessions:
                    sid = sessions[0]["session_id"]
                else:
                    sid, view = kittymux_rexclient.resolve_or_create_session(
                        ctrl, create=True, cwd=use_cwd, command=[exe], theme=theme, interactive=True)
                    res = kittymux_rexclient.open_workspace_in_kitty(sock, CLI_PATH, srv, view, agent=agent)
                    return bool(res["opened"] or res["reused"]) and not res["failed"]
            if where == "tab":
                nwid, nbid = kittymux_rexclient.create_window(
                    ctrl, sid, label=agent, cwd=use_cwd, command=[exe], theme=theme, interactive=True)
                loc, anchor = "tab", None
            else:
                direction = "vertical" if where == "hsplit" else "horizontal"
                nbid = kittymux_rexclient.create_split(
                    ctrl, sid, ctx["block_id"] or None, direction=direction, cwd=use_cwd,
                    command=[exe], theme=theme, interactive=True)
                nwid = ctx["window_id"] or ""
                loc = "hsplit" if where == "hsplit" else "vsplit"
                anchor = int(source) if source and source.isdigit() else None
        finally:
            ctrl.ws.close(graceful=True)
        kid = kittymux_rexclient.launch_attached_pane(
            sock, CLI_PATH, srv, sid, nwid, nbid,
            location=loc, tab_title=agent, pane_title=agent, anchor_kitty_id=anchor, agent=agent)
        if kid is None:
            kittymux_rexclient.best_effort_close_block(srv, sid, nbid, sock=sock)
            return False
        return True
    except Exception:
        return False


def spawn(argv: list[str]) -> int:
    """`kirx spawn AGENT[,AGENT…] [--tab|--hsplit|--vsplit] [--cwd DIR] [--rex|--no-rex]` — start agents straight into a new tab or split of the focused kitty, in the current directory."""
    where, cwd, names, wm, force_rex, no_rex = "tab", None, [], False, False, False
    it = iter(argv)
    for a in it:
        if a in ("--tab", "--hsplit", "--vsplit"):
            where = a[2:]
        elif a == "--cwd":
            cwd = os.path.abspath(os.path.expanduser(kittymux_cliargs.take(it, a)))
        elif a == "--focus-wm":
            wm = True
        elif a == "--rex":
            force_rex = True
        elif a == "--no-rex":
            no_rex = True
        elif a.startswith("-"):
            print("usage: kirx spawn AGENT[,AGENT…] [--tab|--hsplit|--vsplit] [--cwd DIR] [--rex|--no-rex]", file=sys.stderr)
            return 2
        else:
            names += [n for n in a.split(",") if n]
    if not names:
        print("usage: kirx spawn AGENT[,AGENT…] [--tab|--hsplit|--vsplit] [--cwd DIR] [--rex|--no-rex]   (agents: " + ", ".join(kittymux_launcher.SPAWN_ORDER) + ")", file=sys.stderr)
        return 2
    if cwd is not None and not os.path.isdir(cwd):
        print(f"kirx spawn: {cwd} is not a directory", file=sys.stderr)
        return 2
    sock = _focused_socket()
    if not sock:
        return _no_socket("spawn")
    source = os.environ.get("KITTY_WINDOW_ID") if os.environ.get("KITTY_WINDOW_ID", "").isdigit() else None
    sdir = kittymux_layout.state_dir()
    try:
        ctx = {"session_id": "", "window_id": "", "block_id": "", "server": ""} if no_rex else _rex_pane_ctx(sock)
    except PaneUnknown as err:
        print(f"{BAD} kirx spawn: {err}", file=sys.stderr)
        return 1
    use_rex = (not no_rex) and (force_rex or bool(ctx["session_id"]))      # any other tab is kept by kitty's own hook (kittymux_kept)
    far = kittymux_rexssh.is_address(ctx["server"])
    failed = 0
    for name in names:
        agent = kittymux_launcher.resolve_agent(name)
        exe = agent if far else shutil.which(agent or "")        # by its name there: only that machine knows where it is, or whether
        if not agent or not exe:
            msg = f"{name}: " + ("not a known agent" if not agent else "not installed (not on PATH)")
            print(f"{BAD} kirx spawn: {msg}", file=sys.stderr)
            _notify(msg)
            failed += 1
            continue
        if use_rex and _spawn_in_rex(sock, ctx, agent, exe, where, cwd, source):
            print(f"{OK} {agent} → persistent Rex {'tab' if where == 'tab' else 'split'}")
            continue
        if use_rex:
            kittymux_rexclient.launch_failed(sock, source or "")
            failed += 1
            continue
        relay = os.path.join(HOME_DIR, "bin", "mux-pty") if kittymux_switches.enabled("relay", sdir) else None
        make = lambda scratch, agent=agent, exe=exe: kittymux_launcher.launch_args(agent, exe, where, cwd, source, scratch and where == "tab", relay=relay)      # noqa: E731
        if no_rex:
            make = lambda scratch, plain=make: [*plain(scratch)[:1], f"--env={kittymux_kept.WAS}={kittymux_kept.NO}", *plain(scratch)[1:]]      # noqa: E731
        ok = _launch_tab_before_scratch(sock, make) if where == "tab" else _launch(sock, make(False))
        if ok:
            print(f"{OK} {agent} → new {'tab' if where == 'tab' else 'split'}")
        else:
            print(f"{BAD} kirx spawn: kitty did not start {agent}", file=sys.stderr)
            failed += 1
    if wm and not failed and _socket_pid(sock):
        _focus_wm(_socket_pid(sock), sock)
    return 1 if failed else 0
