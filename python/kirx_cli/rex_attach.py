import os
import sys

import kittymux_rexattach
import kittymux_rexclient

from . import HOME_DIR
from .sockets import _own_kitty_socket, _run


def attach_or_open(argv: list[str]) -> int:
    args = kittymux_rexattach.parse_args(argv)
    if args.action == "attach":
        try:
            kittymux_rexattach.attach(args.endpoint, args.target)
        except (OSError, kittymux_rexattach.ProtocolError) as err:
            print(f"kirx rex attach: {err}", file=sys.stderr)
            return 1
        return 0

    sock = _own_kitty_socket()
    pane = os.environ.get("KITTY_WINDOW_ID", "")
    if not sock or not pane.isascii() or not pane.isdecimal():
        print("kirx rex open: run it from a Kitty pane with allow_remote_control socket-only "
              "and listen_on unix:${XDG_RUNTIME_DIR}/mykitty", file=sys.stderr)
        return 1
    scope = ["--type=window", "--location=vsplit"] if args.split else ["--type=tab", "--tab-title=Rex"]
    extra_vars = ["--var", f"{kittymux_rexclient.VAR_SERVER}={args.server}"]
    attach_target = args.target
    try:
        rsid, rwid, rbid = kittymux_rexclient.resolve_target_ids(args.endpoint, args.target)
        extra_vars += [
            "--var", f"{kittymux_rexclient.VAR_SESSION}={rsid}",
            "--var", f"{kittymux_rexclient.VAR_WINDOW}={rwid}",
            "--var", f"{kittymux_rexclient.VAR_BLOCK}={rbid}",
        ]
        attach_target = rbid
    except (OSError, ValueError, kittymux_rexattach.ProtocolError) as err:
        print(f"kirx rex open: {err}", file=sys.stderr)
        return 1
    rc, window_id = _run(["kitty", "@", "--to", sock, "launch", *scope, "--match", f"window_id:{pane}",
                          "--source-window", f"id:{pane}", "--title=Rex",
                          *extra_vars,
                          "--", os.path.join(HOME_DIR, "bin", "kirx"), "rex", "attach", "-S", args.server, "--", attach_target], 6)
    if rc:
        print("kirx rex open: could not launch in the current kitty pane", file=sys.stderr)
    elif window_id:
        kittymux_rexclient.remember_pane(args.server, rsid, rwid, rbid)
        print(window_id.strip())
    return rc
