"""Companion panes. Scope every operation to the caller before resolving a name."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

import kittymux_agents as agents
import kittymux_mcp as mcp
import kittymux_files as files
import kittymux_prompts as prompts
import kittymux_state as state
import kittymux_target as targets

VERBS = ("open", "read", "send", "wait", "close")
RUNNER = Path(__file__).resolve().parents[1] / "bin/mux-run"


def parse(verb, argv):
    parser = argparse.ArgumentParser(prog="kirx " + verb, allow_abbrev=False)
    parser.set_defaults(verb=verb)
    parser.add_argument("--json", action="store_true")
    if verb in ("grant", "revoke"):
        parser.add_argument("target", nargs="?", default=os.getenv("KITTY_WINDOW_ID"))
        return parser.parse_args(argv)
    if verb == "open":
        parser.add_argument("--target", default=os.getenv("KITTY_WINDOW_ID"))
        place = parser.add_mutually_exclusive_group()
        place.add_argument("--split", action="store_true")
        place.add_argument("--tab", action="store_true")
        options, command = argv, []
        if "--" in argv:
            idx = argv.index("--")
            options, command = argv[:idx], argv[idx + 1:]
        args = parser.parse_args(options)
        if not command:
            parser.error("supply -- COMMAND [ARGS...]")
        args.command = command
        return args
    parser.add_argument("target")
    if verb == "send":
        parser.add_argument("text")
        parser.add_argument("--enter", action="store_true")
    if verb == "wait":
        condition = parser.add_mutually_exclusive_group(required=True)
        condition.add_argument("--exit", action="store_true")
        condition.add_argument("--state", choices=mcp.STATES, action="append")
        parser.add_argument("--timeout", type=int, default=10)
    args = parser.parse_args(argv)
    if verb == "wait" and not 0 <= args.timeout <= 30:
        parser.error("timeout must be 0 to 30 seconds")
    if verb == "send" and not args.text.isprintable():
        parser.error("send accepts one line of printable text")
    return args


def control(sock, *args, data=None):
    result = subprocess.run(["kitty", "@", "--to", sock, *args], input=data or b"",
                            capture_output=True, timeout=4)
    if result.returncode:
        raise mcp.Unavailable("Kitty command failed. Check the pane before retrying.")
    return result.stdout.decode("utf-8")


def check_send(root, key, window):
    variables = window.get("user_vars", {})
    commands = [p.get("cmdline", []) for p in window.get("foreground_processes", [])]
    if (not commands or not all(commands) or "kirx_exit" in variables or variables.get("kittymux_agent") or variables.get("kittymux_status")
            or any(agents.agent_in(cmd, variables) for cmd in commands)
            or any(row["key"] == key for row in mcp.agents(root))):
        raise mcp.Unavailable("Send is for plain programs only. Leave agent prompts to the person.")
    screen = mcp.pane_text(key)
    if (state.classify_screen(screen)[0] == "waiting"
            or any(prompts.classify(cmd, screen, {"sudo", "loginprompt", "pkgprompt"}) for cmd in commands)):
        raise mcp.Unavailable("A prompt needs a person.")


def resolve(root, pid, windows, query):
    # A fresh launch can precede tabs.json by one scanner tick. Only include
    # our tagged launches in addition to the published non-dock panes.
    doc = mcp.document(root / "tabs.json")
    rows = [row for row in targets.members_of(doc, lambda p: p == pid) if row["window_id"] in windows]
    published = {r["window_id"] for r in rows}
    for wid, (tab, window) in windows.items():
        variables = window.get("user_vars", {})
        if wid not in published and variables.get("kirx_opener"):
            rows.append(dict(window_id=wid, tab_id=tab, id=targets.address(pid, wid),
                             kid=variables.get("kittymux_id"), title=window.get("title")))
    try:
        row = targets.resolve(rows, query)
    except targets.Missing:
        raise mcp.Unavailable("No matching pane in this kitty.") from None
    tab, window = windows[row["window_id"]]
    kid = window.get("user_vars", {}).get("kittymux_id")
    if row.get("kid") and row["kid"] != kid:
        raise mcp.Unavailable("Pane identity changed. Check tabs again.")
    return {"id": row["id"], "kid": kid, "window_id": row["window_id"], "tab_id": tab}, window


def grant_path(root, pid, wid):
    return root / "pane-access" / f"w{int(pid)}.{int(wid)}.json"


def identity(window):
    from kittymux_resume import proc_start
    pid = window.get("pid")
    started = proc_start(pid) if type(pid) is int and pid > 0 else None
    if not started:
        raise mcp.Unavailable("Cannot verify the original pane process.")
    return [pid, started]


def access(root, pid, wid, window, verb):
    from kirx_cli.answer import _confirm
    from kittymux_requests import nobody
    path = grant_path(root, pid, wid)
    if verb in ("grant", "revoke"):
        if why := nobody():
            raise mcp.Unavailable(why)
        if verb == "revoke":
            path.unlink(missing_ok=True)
            return
        owner = identity(window)
        what = (f"Let pane {wid} in kitty {pid} start local commands as you and send input to or close its own background panes? "
                f"Run kirx revoke {wid} to withdraw access.")
        if not _confirm(f"w{pid}.{wid}", "grant", "", {"agent": "kirx", "what": what}):
            raise mcp.Unavailable("Pane access was not granted.")
        files.write_json(path, {"owner": owner, "grant": targets.new_kid()})
        return
    record = files.read_json(path, {}, limit=512)
    if not record.get("grant") or record.get("owner") != identity(window):
        raise mcp.Unavailable(f"Ask the person to run kirx grant {wid} from a terminal in this kitty.")
    return record["grant"]


def owned(window, opener, grant):
    # A terminal can set user variables. Its original launch command must agree as well.
    command = window.get("cmdline", [])
    return (window.get("user_vars", {}).get("kirx_opener") == opener and
            any(command[i:i + 3] == [str(RUNNER), opener, grant] for i in range(3)))


def execute(args, sock):
    pid, caller = os.getenv("KITTY_PID", ""), os.getenv("KITTY_WINDOW_ID", "")
    if not (pid.isdecimal() and caller.isdecimal() and sock and sock.endswith("/mykitty-" + pid)):
        raise mcp.Unavailable("Run inside kirX with allow_remote_control socket-only and listen_on unix:${XDG_RUNTIME_DIR}/mykitty.")
    confined = os.getenv("KITTYMUX_SOCKET_DIRS")
    if confined is not None and os.path.dirname(sock[5:]) not in confined.split(":"):
        raise mcp.Unavailable("Caller socket is outside the configured directories.")
    root = Path(mcp.layout.state_dir())
    data = json.loads(control(sock, "ls"))
    windows = {w["id"]: (t["id"], w) for o in data for t in o["tabs"] for w in t["windows"]}
    if int(caller) not in windows:
        raise mcp.Unavailable("Caller pane is gone.")
    opener = targets.address(pid, caller)
    row, window = resolve(root, int(pid), windows, args.target)
    wid = row["window_id"]
    key = f"w{pid}.{wid}"
    match = f"id:{wid}"
    if args.verb in ("grant", "revoke"):
        access(root, pid, wid, window, args.verb)
        return row
    if args.verb in ("open", "send", "close"):
        grant = access(root, pid, caller, windows[int(caller)][1], args.verb)
        if not (args.verb == "open" and wid == int(caller)) and not owned(window, opener, grant):
            raise mcp.Unavailable("Only companions opened by this pane under its current grant can be controlled.")
    if args.verb == "open":
        kid = targets.new_kid()
        placement = ["--type=window", "--location=vsplit"] if args.split else ["--type=tab"]
        placement.append("--keep-focus")
        new = control(sock, "launch", "--match", f"window_id:{wid}", "--source-window", match,
                      "--next-to", match, "--cwd=current", *placement, "--var", "kittymux_id=" + kid,
                      "--var", "kirx_opener=" + opener, "--", str(RUNNER), opener, grant, *args.command)
        return dict(id=targets.address(pid, new), kid=kid, window_id=int(new), key=f"w{pid}.{int(new)}")
    if args.verb in ("send", "close"):
        if window.get("is_active") and any(t.get("is_active") and t["id"] == row["tab_id"]
                                           for o in data for t in o["tabs"]):
            raise mcp.Unavailable("Cannot control a pane where a person may be typing.")
        match += " and not state:focused"
        if args.verb == "close":
            control(sock, "close-window", "--match", match)
        else:
            check_send(root, key, window)
            if access(root, pid, caller, windows[int(caller)][1], "send") != grant:
                raise mcp.Unavailable("Pane access changed.")
            control(sock, "send-text", "--match", match, "--stdin",
                    data=(args.text + ("\r" if args.enter else "")).encode())
    elif args.verb == "read":
        row.update(mcp.screen(key))
    elif args.exit:
        row.update(mcp.wait_exit(root, key, timeout=args.timeout))
    else:
        row.update(mcp.wait_state(root, key, args.state, timeout=args.timeout))
    return row


def command(verb, argv, sock):
    try:
        args = parse(verb, argv)
        result = execute(args, sock)
    except SystemExit as exc:
        if exc.code and "--json" in argv:
            print(json.dumps({"error": "invalid arguments"}))
        return exc.code
    except targets.Ambiguous as exc:
        result = {"error": "ambiguous target", "matches": [r["id"] for r in exc.candidates]}
    except mcp.Unavailable as exc:
        result = {"error": str(exc)}
    except (OSError, ValueError, subprocess.SubprocessError):
        result = {"error": "Kitty response unavailable. Check before retrying."}
    if args.json or "timed_out" in result:
        print(json.dumps(result))
    elif "error" in result:
        print(result["error"], *result.get("matches", []), file=sys.stderr)
    else:
        print(result.get("text", result["id"]))
    if "error" in result:
        return 3 if "matches" in result else 1
    return 1 if result.get("timed_out") else 0
