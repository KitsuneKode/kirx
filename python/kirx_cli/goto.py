import json
import os
import subprocess
import sys

import kittymux_goto
import kittymux_remote
import kittymux_rex

from .modal import modal_cmd
from .sockets import _no_socket, _own_kitty_socket, _run


def goto_cmd(argv: list[str]) -> int:
    """`kirx goto [--list [DIR] [--json] | --cd DIR | --tab DIR | --rex TARGET [-S SERVER] [PATH]]` — Go to Directory."""
    if not argv:
        return modal_cmd(["goto"])
    if argv[0] == "--list":
        want_json = "--json" in argv[1:]
        pos = [a for a in argv[1:] if a != "--json"]
        if len(pos) > 1:
            print("usage: kirx goto --list [DIR] [--json]", file=sys.stderr)
            return 2
        listing = kittymux_goto.list_local(pos[0] if pos else "")
        if want_json:
            print(json.dumps({"path": listing.path, "home": listing.home, "status": listing.status, "dirs": list(listing.dirs)}))
        else:
            for d in listing.dirs:
                print(d)
        return 0 if listing.status == "ok" else 1
    if argv[0] in ("--cd", "--tab"):
        if len(argv) != 2:
            print(f"usage: kirx goto {argv[0]} DIR", file=sys.stderr)
            return 2
        target_dir = os.path.abspath(os.path.expanduser(argv[1]))
        if not os.path.isdir(target_dir):
            print(f"kirx goto: not a directory: {argv[1]}", file=sys.stderr)
            return 1
        sock = _own_kitty_socket()
        if sock is None:
            return _no_socket("goto")
        if argv[0] == "--tab":
            rc, _ = _run(["kitty", "@", "--to", sock, "launch", "--type=tab", f"--cwd={target_dir}"], 6)
            return 0 if rc == 0 else 1
        win = os.environ.get("KITTY_WINDOW_ID", "")
        match = ["--match", f"id:{win}"] if win.isascii() and win.isdecimal() else []
        cmd_text = kittymux_goto.cd_command(target_dir)
        rc = subprocess.run(["kitty", "@", "--to", sock, "send-text", *match, "--stdin"],
                            input=cmd_text, text=True, check=False).returncode
        return 0 if rc == 0 else 1
    if argv[0] == "--rex":
        import kittymux_rexattach
        server, rest = None, []
        i = 1
        while i < len(argv):
            if argv[i] == "-S" and i + 1 < len(argv):
                server = argv[i + 1]
                i += 2
            else:
                rest.append(argv[i])
                i += 1
        want_json = "--json" in rest
        pos = [a for a in rest if a != "--json"]
        if not (1 <= len(pos) <= 2):
            print("usage: kirx goto --rex TARGET [-S SERVER] [PATH] [--json]", file=sys.stderr)
            return 2
        ep_str = server or (kittymux_rex.Client.discover().endpoint if kittymux_rex.Client.discover() else None)
        if not ep_str:
            print("kirx goto --rex: no running Rex server found (pass -S SERVER)", file=sys.stderr)
            return 1
        try:
            res = kittymux_remote.remote_list_dir(kittymux_rexattach.Endpoint.parse(ep_str), pos[0], pos[1] if len(pos) == 2 else "")
        except (OSError, ValueError, kittymux_rexattach.ProtocolError) as err:
            print(f"kirx goto --rex: {err}", file=sys.stderr)
            return 1
        listing = kittymux_goto.from_rex_result(res)
        if want_json:
            print(json.dumps({"path": listing.path, "home": listing.home, "status": listing.status, "dirs": list(listing.dirs)}))
        else:
            for d in listing.dirs:
                print(d)
        return 0 if listing.status == "ok" else 1
    print("usage: kirx goto [--list [DIR] [--json] | --cd DIR | --tab DIR | --rex TARGET [-S SERVER] [PATH]]", file=sys.stderr)
    return 2
