"""Companion panes. Scope every operation to the caller before resolving a name."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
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
MAX_COMPANIONS = 12       # a confused loop must not fill the screen and the machine


class NoGrant(mcp.Unavailable):
    """This agent was never given access, or it was taken back."""


def parse(verb, argv):
    parser = argparse.ArgumentParser(prog="kirx " + verb, allow_abbrev=False)
    parser.set_defaults(verb=verb)
    parser.add_argument("--json", action="store_true")
    if verb in ("grant", "revoke"):
        parser.add_argument("target", nargs="?", default=os.getenv("KITTY_WINDOW_ID"))
        parser.add_argument("--list" if verb == "grant" else "--all", dest="every", action="store_true")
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
    return args


def control(sock, *args, data=None):
    result = subprocess.run(["kitty", "@", "--to", sock, *args], input=data or b"",
                            capture_output=True, timeout=4)
    if result.returncode:
        raise mcp.Unavailable("Kitty command failed. Check the pane before retrying.")
    return result.stdout.decode("utf-8")


def check_send(root, key, window, text):
    if not text.isprintable():
        raise mcp.Unavailable("Send takes one line of printable text.")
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


def _argv(pid):
    with open(f"/proc/{pid}/cmdline", "rb") as stream:
        return stream.read().decode(errors="replace").rstrip("\0").split("\0")


def _agent(argv):
    """The agent this command line runs. An agent named after a kirX command is only what that command was told to start."""
    cut = next((i for i, arg in enumerate(argv) if os.path.basename(arg) in ("kirx", "kittymux")), len(argv))
    return agents.agent_in(argv[:cut])


def holder(window, pid):
    """(process, start time, agent) a grant belongs to, for a process in this pane: the outermost agent above it, or the pane's own program
    when there is none. So a grant ends with its agent, and the next agent in the same shell has to ask again. A process that only carries
    the pane's number in its environment is not in the pane."""
    from kittymux_requests import _tty
    from kittymux_resume import proc_start
    root, chain = window.get("pid"), []
    try:
        if type(root) is not int or root <= 1:
            raise ValueError
        while pid != root:
            if pid <= 1:
                raise mcp.Unavailable("This command does not run in the pane it names.")
            chain.append(pid)
            pid = _tty(pid, parent=True)
        for pid in [root, *reversed(chain)]:
            if agent := _agent(_argv(pid)):
                break
        else:
            pid, agent = root, ""
        if started := proc_start(pid):
            return [pid, started], agent
    except (OSError, ValueError, IndexError):
        pass
    raise mcp.Unavailable("Cannot verify the original pane process.")


def running(window):
    """The holder a person means when they name this pane: the agent in front there, or its own program."""
    for process in window.get("foreground_processes") or []:
        if _agent(process.get("cmdline") or []):
            return holder(window, process["pid"])
    return holder(window, window.get("pid"))


def grants(root):
    """{pane key: agent} of the grants whose process still runs. The others go."""
    from kittymux_resume import proc_start
    found = {}
    for path in sorted((root / "pane-access").glob("w*.json")):
        record = files.read_json(path, {}, limit=512)
        try:
            pid, started = record["owner"]
            if re.fullmatch(mcp.PANE, path.stem) and proc_start(pid) == started and mcp.snap._alive(int(path.stem[1:].split(".")[0])):
                found[path.stem] = str(record.get("agent") or "")
                continue
        except (KeyError, TypeError, ValueError):
            pass
        path.unlink(missing_ok=True)
    return found


def request(window, wid, agent):
    """What the person reads before they say yes. A folder's name is a program's word, so it is shown and never obeyed."""
    import kittymux_reply
    cwd = "".join(c if c.isprintable() else "?" for c in str(window.get("cwd") or "an unknown folder"))[:300]
    who = kittymux_reply.name(agent) if agent else "The program"
    return (f"{who} in pane {wid} wants to start commands as you in new panes, and to type in and close the panes it opened. "
            f"This lasts until {'that agent' if agent else 'that program'} ends, or you run kirx revoke {wid}."), cwd


def grant(root, pid, wid, window, confirm):
    """Give this pane's agent a grant when `confirm(words, folder)` is a person's yes to exactly this agent."""
    owner, agent = running(window)
    if not confirm(*request(window, wid, agent)):
        raise mcp.Unavailable("Pane access was not granted.")
    if running(window) != (owner, agent):
        raise mcp.Unavailable("The pane changed while you were asked. Nothing was granted.")
    grants(root)
    files.write_json(grant_path(root, pid, wid), {"owner": owner, "agent": agent, "grant": targets.new_kid()})


def typed(words, folder):
    """A person's yes in a terminal of their own (kittymux_requests.nobody)."""
    from kirx_cli.answer import ask
    from kittymux_requests import nobody
    if why := nobody():
        raise mcp.Unavailable("Only a person can grant access, typed in a kitty pane with no agent in between."
                              if "agent" in why else "Only a person can grant access, typed in a kitty pane.")
    import shutil
    import textwrap
    wide = max(20, min(80, shutil.get_terminal_size().columns))         # whole words: this is what the yes is for
    return ask("\n".join([*textwrap.wrap(words, wide, break_on_hyphens=False), f"Folder: {folder}"]), "Grant this?")


def dialog(key, command):
    """The same question on the desktop, for an MCP client whose person switched such dialogs on."""
    def ask(words, folder):
        import secrets
        import shlex
        import kittymux_answer
        return kittymux_answer.confirm_mcp_answer(key, "grant", secrets.token_hex(8), {"asks": words, "folder": folder, "first command": shlex.join(command)})
    return ask


def access(root, pid, wid, window, caller=None):
    """The current grant of this pane for the process that asks (`caller`, this one unless a test says so)."""
    record = files.read_json(grant_path(root, pid, wid), {}, limit=512)
    if not record.get("grant") or record.get("owner") != holder(window, caller or os.getpid())[0]:
        raise NoGrant(f"No grant for this agent. Ask the person to run kirx grant {wid} in another pane of this kitty.")
    return record["grant"]


def owned(window, opener, token):
    # A terminal can set user variables. Its original launch command must agree as well.
    command = window.get("cmdline", [])
    return (window.get("user_vars", {}).get("kirx_opener") == opener and
            any(command[i:i + 3] == [str(RUNNER), opener, token] for i in range(3)))


def execute(args, sock, confirm=typed):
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
    if args.verb == "grant":
        grant(root, pid, wid, window, confirm)
        return row
    if args.verb == "revoke":              # taking access away needs no proof
        grant_path(root, pid, wid).unlink(missing_ok=True)
        return row
    if args.verb in ("open", "send", "close"):
        token = access(root, pid, caller, windows[int(caller)][1])
        if not (args.verb == "open" and wid == int(caller)) and not owned(window, opener, token):
            raise mcp.Unavailable("Only companions opened by this pane under its current grant can be controlled.")
    if args.verb == "open":
        if sum(owned(w, opener, token) for _, w in windows.values()) >= MAX_COMPANIONS:
            raise mcp.Unavailable(f"{MAX_COMPANIONS} panes are already open. Close one with kirx close first.")
        kid = targets.new_kid()
        placement = ["--type=window", "--location=vsplit"] if args.split else ["--type=tab"]
        placement.append("--keep-focus")
        new = control(sock, "launch", "--match", f"window_id:{wid}", "--source-window", match,
                      "--next-to", match, "--cwd=current", *placement, "--var", "kittymux_id=" + kid,
                      "--var", "kirx_opener=" + opener, "--", str(RUNNER), opener, token, *args.command)
        return dict(id=targets.address(pid, new), kid=kid, window_id=int(new), key=f"w{pid}.{int(new)}")
    if args.verb in ("send", "close"):
        if window.get("is_active") and any(t.get("is_active") and t["id"] == row["tab_id"]
                                           for o in data for t in o["tabs"]):
            raise mcp.Unavailable("Cannot control a pane where a person may be typing.")
        match += " and not state:focused"
        if args.verb == "close":
            control(sock, "close-window", "--match", match)
        else:
            check_send(root, key, window, args.text)
            if access(root, pid, caller, windows[int(caller)][1]) != token:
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


def _every(args):
    """`kirx grant --list` and `kirx revoke --all`: from any terminal, whichever kitty the grants belong to."""
    root = Path(mcp.layout.state_dir())
    held = grants(root)
    if args.verb == "revoke":
        for key in held:
            (root / "pane-access" / (key + ".json")).unlink(missing_ok=True)
    if args.json:
        print(json.dumps({"revoked" if args.verb == "revoke" else "grants": [{"key": k, "agent": a} for k, a in held.items()]}))
    else:
        for key, agent in held.items():
            print(("revoked " if args.verb == "revoke" else "") + f"{key}  {agent or 'a program'}")
        if not held:
            print("No pane has access.")
    return 0


def command(verb, argv, sock):
    try:
        args = parse(verb, argv)
        if getattr(args, "every", False):
            return _every(args)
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
