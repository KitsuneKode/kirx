"""Execute validated Projects choices in the originating kitty."""
import codecs
from contextlib import contextmanager
import json
import os
import shutil
import sys
import termios
import threading
import time
import tty

import kittymux_agents as agents
import kittymux_closeguard as guard
import kittymux_fanout as fanout
import kittymux_forks as forks
import kittymux_launcher as launcher
import kittymux_modal as modal
import kittymux_projectcard as card
import kittymux_projects as plans
import kittymux_setups as setups
import kittymux_workflows as workflows
import kittymux_worktrees as trees

from . import CLI_PATH
from .common import STATE
from .sockets import _ls, _no_socket, _own_kitty_socket, _run, _socket_pid


def _ask(label):
    if not sys.stdin.isatty():
        raise ValueError("Open this in a terminal to review it")
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    value = ""
    decode = codecs.getincrementaldecoder("utf-8")()
    try:
        tty.setcbreak(fd)
        print(label, end="", flush=True)
        while True:
            key = os.read(fd, 1)
            if key in (b"", b"\x04", b"\x1b"):
                raise KeyboardInterrupt
            if key in (b"\n", b"\r"):
                return value
            if key in (b"\x7f", b"\b") and value:
                print("\b \b", end="", flush=True)
                value = value[:-1]
            else:
                char = decode.decode(key)
                if char and char.isprintable():
                    if len(value) >= 4096:
                        raise ValueError("Input too long")
                    value += char
                    print(char, end="", flush=True)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
        print()


def _context(sock, origin):
    return workflows.context(_ls(sock, fresh=True), origin)


def _save(ctx, name, overlay):
    wins = [w for w in ctx.tab["windows"] if w["id"] != overlay and not modal.is_overlay(w) and not modal.is_dock(w)]
    if not overlay:
        # A shell invoking 'setup --save' has kirx itself in the foreground.
        wins = [dict(w, foreground_processes=[]) if w["id"] == ctx.window_id else w for w in wins]
    plan = plans.capture(dict(ctx.tab, windows=wins))
    path = setups.save(STATE, name, plan)
    print(f"Saved {name} in {path}")
    return 0


def _open(sock, ctx, name):
    review = setups.read(STATE, name)
    for pane in review.plan["panes"]:
        if not os.path.isdir(pane["cwd"]):
            raise ValueError("A setup folder is missing")
    if not review.approved:
        print(f"Review {name} before opening it")
        for p in review.plan["panes"]:
            print(p["where"], json.dumps(p["cwd"]), json.dumps(p["argv"]) if p["argv"] else "Shell")
        if _ask("Type run to trust this version or Esc to cancel › ") != "run":
            return 1
        review.approve()
    return 0 if card.launch(sock, ctx.window_id, review.plan, CLI_PATH, None) else 1


def _launch(sock, ctx, agent, args, item=None):
    source = ctx.window_id
    exe = shutil.which(agent)
    if not exe:
        raise ValueError("Agent unavailable")
    options = launcher.launch_args(agent, exe, "tab" if item else "vsplit",
                                   item["path"] if item else ctx.window["cwd"], str(source), extra=args,
                                   tab_title=item["branch"] if item else None)
    if item:
        options.insert(0, "--var=kirx_worktree=" + item["token"])
    rc, out = _run(["kitty", "@", "--to", sock, "launch", "--match", f"window_id:{source}",
                    "--next-to", f"id:{source}", *options], 8)
    if rc or not out.strip().isdecimal():
        raise ValueError("Could not launch the agent" + (". The worktree is ready" if item else ""))
    return 0


def _repo(cwd):
    repo = fanout.main_repo(cwd)
    if not repo or not plans.valid_path(repo):
        raise ValueError("Open a local Git project first")
    return repo


@contextmanager
def _progress(label):
    # The CLI and prompt overlay are separate processes. Never wait in kitty.
    done = threading.Event()

    def report():
        elapsed = 0
        while not done.wait(1):
            elapsed += 1
            if elapsed == 1 or elapsed % 5 == 0:
                print(f"{label}… {elapsed}s", file=sys.stderr, flush=True)

    worker = threading.Thread(target=report, daemon=True)
    worker.start()
    try:
        yield
    finally:
        done.set()
        worker.join()


def _owner(sock, item):
    data = _ls(sock, fresh=True)
    if not data:
        raise ValueError("Cannot check the worktree tab")
    owner = None
    path = trees.location(item)
    for ctx in workflows.contexts(data):
        win = ctx.window
        cwd = os.path.realpath(win.get("cwd") or "/")
        inside = cwd == path or cwd.startswith(path + "/")
        tagged = (win.get("user_vars") or {}).get("kirx_worktree") == item["token"]
        if inside or tagged:
            if not (inside and tagged and len(ctx.tab["windows"]) == 1 and owner is None):
                raise ValueError(f"Check the panes using {path} before removing it")
            owner = ctx
    return owner


def _close(sock, item, owner):
    current = _owner(sock, item)
    if not current:
        return True
    if not owner or (owner.window_id, owner.window["pid"]) != (current.window_id, current.window["pid"]):
        raise ValueError("Worktree tab changed. Review it again")
    panes = agents.load_panes(os.path.join(STATE, f"panes-{_socket_pid(sock)}.json"))
    status = agents.resolve_status(panes.get(str(owner.window_id)), True, time.monotonic())
    hook = (current.window.get("user_vars") or {}).get("kittymux_status")
    if hook in guard.BUSY:
        status = hook
    if status in guard.BUSY:
        if _ask(f"Agent is {status}. Type close to stop it or Esc to cancel › ") != "close":
            return False
        latest = _owner(sock, item)
        if not latest or (latest.window_id, latest.window["pid"]) != (owner.window_id, owner.window["pid"]):
            raise ValueError("Worktree tab changed. Review it again")
    match = f'id:{owner.window_id} and pid:{owner.window["pid"]} and var:kirx_worktree={item["token"]}'
    if _run(["kitty", "@", "--to", sock, "close-window", "--match", match], 5)[0]:
        raise ValueError("Could not close the worktree tab")
    deadline = time.monotonic() + 3
    while _owner(sock, item):
        if time.monotonic() >= deadline:
            raise ValueError("The agent is still running. Close its tab first")
        time.sleep(.05)
    return True


def _remove(sock, repo, branch, yes, discard=False):
    item = trees.lookup(STATE, repo, branch)
    owner = _owner(sock, item)
    path = trees.location(item)
    if item.get("preparing"):
        print(trees._unfinished(branch))
    count, names = trees.ignored(item)
    if item.get("moved") and not os.path.lexists(path):
        print(f"Worktree already removed. Finish cleanup of branch {branch}")
    else:
        print(f"Remove {path} and branch {branch}")
    print(f"Ignored files beyond unchanged copies: {count}")
    for name in names:
        print("  " + name)
    if owner:
        print("Close its agent tab")
    sys.stdout.flush()
    if not yes:
        print("Repeat with --yes to remove it if clean and merged")
        return 0
    result = trees.remove(repo, item, discard=discard, close=lambda: _close(sock, item, owner))
    return 1 if result is False else 0


def _worktree(argv):
    repo = _repo(os.getcwd())
    if argv[:1] == ["files"]:
        if len(argv) == 1:
            print("Selected", json.dumps(trees.selection(STATE, repo)))
            print("Suggestions", json.dumps(trees.suggestions(repo)))
        else:
            trees.configure(STATE, repo, [] if argv[1:] == ["--none"] else argv[1:])
            print("Selected", json.dumps(trees.selection(STATE, repo)))
        return 0
    if argv[:1] == ["finish"] and len(argv) == 2:
        item = trees.lookup(STATE, repo, argv[1])
        trees.finish(STATE, repo, item)
        print("Files ready in", item["path"])
        return 0
    sock = _own_kitty_socket()
    if not sock:
        return _no_socket("worktree")
    if argv[:1] == ["remove"] and len(argv) >= 2 and argv[2:] in ([], ["--yes"], ["--yes", "--discard-ignored"]):
        return _remove(sock, repo, argv[1], bool(argv[2:]), len(argv) == 4)
    if argv[:1] == ["new"] and len(argv) in (3, 4):
        agent = argv[2]
        if agent not in agents.AGENTS or not shutil.which(agent):
            raise ValueError("Choose an installed agent")
        ctx = _context(sock, os.environ.get("KITTY_WINDOW_ID"))
        item = trees.create(STATE, repo, argv[1], agent, argv[3] if len(argv) == 4 else "HEAD")
        return _launch(sock, ctx, agent, [], item)
    raise ValueError("Use worktree new BRANCH AGENT, files [PATH…], finish BRANCH or remove BRANCH [--yes [--discard-ignored]]")


def _execute(argv, choice):
    if argv[:1] == ["worktree"]:
        with _progress("Checking worktree" if argv[1:2] == ["remove"] else "Preparing worktree"):
            return _worktree(argv[1:])
    sock = _own_kitty_socket()
    if not sock:
        return _no_socket("projects")
    own = os.getenv("KITTY_WINDOW_ID")
    parent = os.getenv("KIRX_PROJECT_ORIGIN") if choice else None
    ctx = _context(sock, parent or own)
    if not choice:
        if len(argv) == 3 and argv[1] == "--save":
            return _save(ctx, argv[2], None)
        if len(argv) == 2:
            return _open(sock, ctx, argv[1])
        raise ValueError("Use setup NAME or setup --save NAME")
    op = choice["op"]
    if not parent:
        return _run(["kitty", "@", "--to", sock, "launch", "--type=overlay", "--cwd=current",
                     "--match", f"window_id:{ctx.window_id}", "--source-window", f"id:{ctx.window_id}",
                     "--env=KIRX_PROJECT_ORIGIN=" + str(ctx.window_id), "--", CLI_PATH, "act", json.dumps(choice)], 6)[0]
    if op == "save-setup":
        return _save(ctx, _ask("Save this tab as a setup · Name › "), int(own))
    if op == "setup":
        return _open(sock, ctx, choice["name"])
    branch = _ask("Fork in a new worktree · Branch › ") if choice["tree"] else None
    ctx = _context(sock, ctx.window_id)
    fork = forks.resolve(ctx.window, STATE)
    if not fork or fork.stamp != choice["stamp"]:
        raise ValueError("Conversation changed or unavailable. Reopen the palette")
    if fork.busy:
        if branch is None:
            print("Both panes will share files.")
        if _ask("Claude is busy. The latest turn may be missing. Type fork to continue › ") != "fork":
            return 1
        current = forks.resolve(_context(sock, ctx.window_id).window, STATE)
        if not current or current.stamp != fork.stamp:
            raise ValueError("Conversation changed. Reopen the palette")
    item = None
    if branch is not None:
        cwd = ctx.window["cwd"]
        repo = _repo(cwd)
        ref = fanout._git(["symbolic-ref", "-q", "HEAD"], cwd)[1] or fanout.resolve_base(cwd, None)
        if not ref:
            raise ValueError("Cannot identify the current branch")
        with _progress("Preparing worktree"):
            item = trees.create(STATE, repo, branch, fork.agent, ref)
    return _launch(sock, ctx, fork.agent, fork.args, item)


def project_cmd(argv, choice=None):
    try:
        return _execute(argv, choice)
    except (OSError, ValueError, TypeError, KeyError) as e:
        print("kirx projects", launcher.clean_text(str(e), 240), file=sys.stderr)
        if choice and os.getenv("KIRX_PROJECT_ORIGIN") and sys.stdin.isatty():
            try:
                _ask("Enter to close")
            except KeyboardInterrupt:
                pass
        return 1
    except KeyboardInterrupt:
        return 1
