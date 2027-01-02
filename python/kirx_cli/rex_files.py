import json
import os
import shutil
import sys

import kittymux_remote
import kittymux_rex
import kittymux_rexattach
import kittymux_rexhost
import kittymux_rexssh

from .modal import modal_cmd


def forward(argv: list[str]) -> int:
    sub_argv = argv[1:]
    if not sub_argv:
        return modal_cmd(["forwards"])
    server, rest = None, []
    i = 0
    while i < len(sub_argv):
        if sub_argv[i] == "-S" and i + 1 < len(sub_argv):
            server = sub_argv[i + 1]
            i += 2
        else:
            rest.append(sub_argv[i])
            i += 1
    sub = rest[0] if rest else "ls"
    if sub == "ls":
        want_json = "--json" in rest[1:]
        if [a for a in rest[1:] if a != "--json"]:
            print("usage: kirx rex forward ls [-S SERVER] [--json]", file=sys.stderr)
            return 2
        ep_str = server or kittymux_rexhost.default_address()
        try:
            fws = kittymux_remote.discover_forwards(kittymux_rexattach.Endpoint.parse(ep_str))
        except (OSError, ValueError, kittymux_rexattach.ProtocolError) as err:
            print(f"kirx rex forward ls: {err}", file=sys.stderr)
            return 1
        if want_json:
            print(json.dumps({"forwards": [
                {"session": f.session_id, "block": f.block_id, "host": f.host, "flavor": f.flavor,
                 "local": f.local, "remote": f.remote, "connections": f.connections, "ssh_agent": f.ssh_agent}
                for f in fws
            ]}))
        else:
            for f in fws:
                arrow = "->" if f.flavor == "dial" else "<-"
                print(f"{f.block_id}  {f.local} {arrow} {f.remote}  ({f.connections} active)")
        return 0
    if sub == "new":
        session_name, specs = None, []
        j = 1
        while j < len(rest):
            if rest[j] == "--session" and j + 1 < len(rest):
                session_name = rest[j + 1]
                j += 2
            else:
                specs.append(rest[j])
                j += 1
        if len(specs) != 1:
            print("usage: kirx rex forward new PORT|LOCAL:REMOTE|R:REMOTE:LOCAL [-S SERVER] [--session NAME]", file=sys.stderr)
            return 2
        parsed = kittymux_remote.parse_forward_spec(specs[0])
        if parsed is None:
            print(f"kirx rex forward new: invalid port spec {specs[0]!r}. A forward listens on 127.0.0.1 only.", file=sys.stderr)
            return 2
        client = kittymux_rex.Client.discover()
        rex_bin = client.binary if client else shutil.which("rex")
        if not rex_bin:
            print("kirx rex forward new: rex binary not found on PATH", file=sys.stderr)
            return 1
        server = server or kittymux_rexhost.default_address()
        if kittymux_rexssh.is_address(server):
            try:
                kittymux_rexssh.open_link(server, kittymux_rexssh.at_prompt())
            except OSError as err:
                print(f"kirx rex forward new: {err}", file=sys.stderr)
                return 1
        try:
            at = kittymux_rex.cli_endpoint(server)
        except ValueError as err:
            print(f"kirx rex forward new: {err}", file=sys.stderr)
            return 1
        cmd = [rex_bin, "--autostart=false", "-S", at, "forward", "new"]
        if session_name:
            cmd += ["--session", session_name]
        flag = "-R" if parsed.flavor == "listen" else "-L"
        cmd += [flag, f"{parsed.local_host}:{parsed.local_port}:{parsed.remote_host}:{parsed.remote_port}"]
        # Become rex rather than wait for it: whatever stops this command stops the forward, and none is left behind.
        # Files opened by whoever started us, such as a lock, are not the forward's to hold for hours.
        sys.stdout.flush()
        os.closerange(3, os.sysconf("SC_OPEN_MAX"))
        if kittymux_rexssh.is_address(server):
            in_use = kittymux_rexssh.use(server)
            os.set_inheritable(in_use.fileno(), True)    # the link stays as long as the forward does
        try:
            os.execvp(cmd[0], cmd)
        except OSError as err:
            print(f"kirx rex forward new: {err}", file=sys.stderr)
            return 1
    print("usage: kirx rex forward [ls [--json] | new SPEC [--session NAME]] [-S SERVER]", file=sys.stderr)
    return 2


def drop(argv: list[str]) -> int:
    server, rest = None, []
    i = 1
    while i < len(argv):
        if argv[i] == "-S" and i + 1 < len(argv):
            server = argv[i + 1]
            i += 2
        else:
            rest.append(argv[i])
            i += 1
    if len(rest) < 2:
        print("usage: kirx rex drop SESSION_OR_BLOCK FILE [FILE…] [-S SERVER]", file=sys.stderr)
        return 2
    target, files = rest[0], rest[1:]
    ep_str = server or kittymux_rexhost.default_address()
    try:
        names = kittymux_remote.upload_files(kittymux_rexattach.Endpoint.parse(ep_str), target, files)
    except (OSError, ValueError, kittymux_rexattach.ProtocolError) as err:
        print(f"kirx rex drop: {err}", file=sys.stderr)
        return 1
    print(f"uploaded {len(names)} file(s): {', '.join(names)}")
    return 0
