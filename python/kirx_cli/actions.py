import json
import os
import subprocess
import sys
import time

import kittymux_inbox
import kittymux_layout
import kittymux_palette
import kittymux_pick
import kittymux_remote
import kittymux_rex
import kittymux_rexclient
import kittymux_rexssh

from . import CLI_PATH, HOME_DIR
from .modal import _modal_launch, _tab_windows_for, modal_cmd
from .sockets import _focus_wm, _focused_socket, _handles, _ls, _no_socket, _own_kitty_socket, _run, _socket_pid


def _rex_act(action: dict) -> int:
    # A Rex action from a palette must stay in the pane that opened it.
    sock = _own_kitty_socket()
    window = os.environ.get("KITTY_WINDOW_ID", "")
    if not sock or not window.isdecimal() or not _tab_windows_for(sock, int(window)):
        return 1
    host, sid = action.get("host", "local"), action.get("id")
    if action["op"] == "rex-create":
        client = kittymux_rex.Client.discover()
        client = client.for_host("local") if client else None
        result = client.json("new", "--json", "--cwd", os.getcwd(), action["name"]) if client else None
        sid = (result or {}).get("session_id")
        if not kittymux_rex.valid_session_id(sid):
            host, sid = "unavailable", ""
    return _modal_launch(sock, "palette", int(window), ("--rex-detail", host, sid))


def _rex_workspace(action: dict) -> int:
    """Open a session on the machine its row named, or say why not. A palette action has no terminal to print to."""
    import kittymux_rexhost
    from .rex import rex_cmd
    try:
        server = kittymux_rexhost.address(action["host"])
        if kittymux_rexssh.is_address(server):
            return open_far(server, action["id"])
        if rex_cmd(["workspace", action["id"], "-S", server], start_empty=action.get("empty", False)) == 0:
            return 0
        message = "Could not open every pane of this session. Check that it still runs on that machine."
    except kittymux_rexhost.Unavailable as err:
        message = str(err)
    return kittymux_rexclient.launch_failed(_own_kitty_socket(), os.environ.get("KITTY_WINDOW_ID", ""), message)


def open_far(server: str, session: str = "", *, notice: str = "") -> int:
    """Open a session on a machine behind ssh, in this kitty or the focused one."""
    sock = _own_kitty_socket() or _focused_socket()
    if not sock:
        return _no_socket("rex workspace")
    command = [os.path.join(HOME_DIR, "bin", "kirx"), "rex", "workspace", *([session] if session else []), "-S", server]
    if notice:
        command = ["env", "KIRX_REX_NOTICE=" + notice, *command]
    if not kittymux_rexssh.linked(server):
        # A tab, at once: it says that it is connecting, and ssh may ask the person there. It closes when it has opened the session,
        # and stays to be read when it could not.
        ask = ["sh", "-c", '"$@" || { printf "Press Enter to close. "; read -r _; }', "sh", *command]
        return _run(["kitty", "@", "--to", sock, "launch", "--type=tab", "--tab-title", kittymux_rexssh.name(server), "--", *ask], 6)[0]
    if subprocess.run(command, env=dict(os.environ, KITTY_LISTEN_ON=sock), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, pass_fds=_handles(sock)).returncode == 0:
        return 0
    return kittymux_rexclient.launch_failed(sock, os.environ.get("KITTY_WINDOW_ID", ""), f"Could not open every pane from {kittymux_rexssh.name(server)}.")


def act_cmd(argv: list[str]) -> int:
    """`kirx act JSON` — do ONE command-palette action. The palette's kitten calls it after it closes; it is not meant to be typed. The action is validated again (a tab id,
    an agent that is installed, one of a few fixed ids): anything else is refused and nothing runs."""
    if len(argv) != 1:
        print("usage: kirx act JSON   (what the command palette runs; see `kirx palette`)", file=sys.stderr)
        return 2
    try:
        obj = json.loads(argv[0])
    except ValueError:
        print("kirx act: not JSON", file=sys.stderr)
        return 2
    a = kittymux_palette.validate_action(obj, known_agents=tuple(kittymux_pick.installed_agents()))
    if a is None:
        print("kirx act: not an action the palette can run", file=sys.stderr)
        return 2
    op = a["op"]
    if op in ("setup", "save-setup", "fork"):
        from .projects import project_cmd
        return project_cmd([], a)
    if op == "custom":
        from .custom import run
        return run(a["name"], "tab-menu" if a["tab"] else "palette", a["tab"], wid=a.get("window"))
    if op == "project":
        import kittymux_projectcard
        sock = _own_kitty_socket()
        data = _ls(sock, fresh=True) if sock else None
        if not data:
            return _no_socket("projects")
        try:
            if kittymux_projectcard.act(a, sock, data, int(os.environ.get("KITTY_WINDOW_ID", "0")),
                                        kittymux_layout.state_dir(), _socket_pid(sock), CLI_PATH):
                return 0
        except (OSError, ValueError, KeyError):
            pass
        print("kirx projects: check the folder and open Projects again", file=sys.stderr)
        return 1
    if op in ("rex-session", "rex-create"):
        return _rex_act(a)
    if op == "rex-block":
        sock = _own_kitty_socket()
        data = _ls(sock, fresh=True) if sock else None
        if not data:
            return _no_socket("rex running")
        pane = os.environ.get("KITTY_WINDOW_ID", "")
        server = kittymux_rexclient.running_server(data, pane)
        sid, wid, bid = a["session_id"], a["window_id"], a["block_id"]
        existing = kittymux_rexclient._local_kitty_rex_map(data, server, sid).get(bid)
        if existing:
            return kittymux_rexclient._kitty_rc(sock, "focus-window", "--match", f"id:{existing}")[0]
        import kittymux_rexattach as RA
        try:
            if kittymux_rexclient.resolve_target_ids(RA.Endpoint.parse(server), bid) == (sid, wid, bid):
                if kittymux_rexclient.launch_attached_pane(sock, CLI_PATH, server, sid, wid, bid):
                    return 0
        except (OSError, ValueError, RA.ProtocolError):
            pass
        return kittymux_rexclient.launch_failed(sock, pane)
    if op == "rex-workspace":
        return _rex_workspace(a)
    if op == "rex-connect":
        return _rex_workspace({"host": a["host"], "id": ""})
    if op == "rex-event":
        from .inbox import inbox
        return inbox(["jump", a["id"]])
    if op == "jump":
        from .inbox import inbox_jump
        rc = inbox_jump({"pid": a["pid"], "w": a["w"]})
        if rc == 0 and a.get("ack"):
            kittymux_inbox.ack(kittymux_layout.state_dir(), time.time(), ids=[a["ack"]])
        return rc
    sock = _own_kitty_socket() or _focused_socket()
    if op == "focus-tab":
        if not sock:
            print("kirx act: no kitty to act on", file=sys.stderr)
            return 1
        rc, _ = _run(["kitty", "@", "--to", sock, "focus-tab", "--match", f"id:{a['tab']}"], 4)
        if rc == 0:
            _focus_wm(_socket_pid(sock), sock)
        return 0 if rc == 0 else 1
    if op == "run":
        cmd, *args = kittymux_palette.ACTIONS[a["id"]][2]
        if cmd == "modal":
            return modal_cmd(args)                     # keep kitty as this process's parent for socket resolution
        # the command is a grandchild of kitty: it cannot find its kitty by its parent's pid, so it is told (focus, float and sessions need it)
        env = dict(os.environ, KITTY_LISTEN_ON=sock) if sock else None
        return subprocess.run([os.path.join(HOME_DIR, "bin", "kittymux"), cmd, *args], check=False, env=env).returncode
    if op == "float-show":                               # bring one floating pane back and focus it
        if not sock:
            print("kirx act: no kitty to act on", file=sys.stderr)
            return 1
        kit = os.path.join(HOME_DIR, "python", "float-kit.py")
        return 0 if _run(["kitty", "@", "--to", sock, "kitten", kit, "show", str(a["window"])], 6)[0] == 0 else 1
    if op == "theme-set":                                # apply and persist a theme from the Theme Picker card
        from .theme import theme_cmd
        return theme_cmd(["set", a["name"]])
    if op == "theme-reset":                              # restore kitty.conf colours from the Theme Picker card
        from .theme import theme_cmd
        return theme_cmd(["reset"])
    if op == "goto-cd":                                  # cd the origin pane from the Go to Directory card
        from .goto import goto_cmd
        return goto_cmd(["--cd", a["path"]])
    if op == "undo-close":                               # a tab or pane that was just closed and still runs
        from .undo import undo_cmd
        return undo_cmd([str(a["id"])])
    if op == "left-end":                                 # a program a closed pane left running
        import kittymux_left
        import kittymux_switches
        return 0 if kittymux_left.finish(kittymux_switches.state_dir(), a["pid"], a["start"]) else 1
    if op == "rex-forward-close":                        # close an active Rex port forward from the Port Forwards card
        import kittymux_rexattach
        client = kittymux_rex.Client.discover()
        client = client.for_host(a["host"]) if client else None
        if not client:
            print("kirx act: Rex server not available", file=sys.stderr)
            return 1
        try:
            import kittymux_ports
            kittymux_remote.close_forward(kittymux_ports.local_endpoint(client), a["session"], a["block"])
        except (OSError, ValueError, kittymux_rexattach.ProtocolError) as err:
            print(f"kirx act: {err}", file=sys.stderr)
            return 1
        return 0
    if op == "session":                                  # switch this kitty to a session it already has open (kitty's goto_session)
        if not sock:
            print("kirx act: no kitty to act on", file=sys.stderr)
            return 1
        return 0 if _run(["kitty", "@", "--to", sock, "action", "goto_session", a["name"]], 6)[0] == 0 else 1
    from .pick import _do_row
    return _do_row({"action": a}, "open", sock)               # reopen | spawn | usage: the same code `pick` runs
