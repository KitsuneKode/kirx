"""Execute validated Projects choices in the originating kitty."""
import codecs
from contextlib import contextmanager
import json
import os
import shutil
import sys
import termios
import threading
import tty
from types import SimpleNamespace

import kittymux_agents as agents
import kittymux_copies as copies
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
from .sockets import _ls, _no_socket, _own_kitty_socket, _run

_SHELLS = {"bash", "zsh", "fish", "sh", "dash", "ksh", "nu"}


def _ask(label):
    if not sys.stdin.isatty():
        raise ValueError("kirX needs an answer here. Run this command in a terminal")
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
                        raise ValueError("That is over 4,096 characters. Shorten it and try again")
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
            raise ValueError(f"{pane['cwd']} does not exist. Make that folder, or change it in {setups._path(STATE, name)}")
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
        raise ValueError(f"{agent} is not installed, or not on your PATH. Install it and try again")
    options = launcher.launch_args(agent, exe, "tab" if item else "vsplit",
                                   item.listed if item else ctx.window["cwd"], str(source), extra=args,
                                   tab_title=item.name if item else None)
    if item:
        options.insert(0, "--var=kirx_worktree=" + item.said["token"])
    rc, out = _run(["kitty", "@", "--to", sock, "launch", "--match", f"window_id:{source}",
                    "--next-to", f"id:{source}", *options], 8)
    if rc or not out.strip().isdecimal():
        raise ValueError(f"kitty did not open a pane for {agent}. " + (f"The worktree is ready, so start it yourself in {item.listed}" if item else "Try again, or start it yourself"))
    return 0


@contextmanager
def _progress(label):
    # The CLI and prompt overlay are separate processes. Never wait in kitty.
    done = threading.Event()
    report = SimpleNamespace(label=label, say=lambda text: print(text, file=sys.stderr, flush=True))

    def tick():
        elapsed = 0
        while not done.wait(1):
            elapsed += 1
            if elapsed == 1 or elapsed % 5 == 0:
                report.say(f"{report.label}… {elapsed}s")

    worker = threading.Thread(target=tick, daemon=True)
    worker.start()
    try:
        yield report
    finally:
        done.set()
        worker.join()


def _idle(argv):
    """A shell nobody gave a script or a command."""
    return bool(argv) and os.path.basename(argv[0]).lstrip("-") in _SHELLS and all(a.startswith("-") for a in argv[1:])


def _running(sock, tree, *folders):
    """{(pane, its process, program, its command line): words} for every agent and program in this checkout, or in a pane kirX opened for it."""
    data = _ls(sock, fresh=True)
    if not data:
        raise ValueError("kirX cannot ask kitty which tabs are open. Try again in a moment")
    found, token = {}, tree.said.get("token")
    for win in (ctx.window for ctx in workflows.contexts(data)):
        said, procs = win.get("user_vars") or {}, sorted(win.get("foreground_processes") or [{}], key=lambda p: p.get("pid") or 0)
        places = [os.path.realpath(p["cwd"]) + "/" for p in (win, *procs) if p.get("cwd")]
        here = token and said.get("kirx_worktree") == token or any(p.startswith(f + "/") for p in places for f in folders)
        argvs = {p.get("pid"): p.get("cmdline") or [] for p in procs}
        busy = [pid for pid, argv in argvs.items() if pid != os.getpid() and argv[-3:] != ["--to", sock, "ls"] and not _idle(argv)]     # Not this command itself.
        if here and busy:
            pid, agent = next(((pid, agent) for pid in busy if (agent := agents.agent_in(argvs[pid], said))), (busy[0], None))
            what = agents.product_label(agent) if agent else next(iter(agents.program_names(argvs[pid])), "A program")
            found[win["id"], win["pid"], pid, *argvs[pid]] = launcher.clean_text(what, 80) + f' in pane {win["id"]}'
    return found


def _stop(look, yes, asked=()):
    """What may be stopped: all that runs there, once a person said yes to it. Asks again while something new is there."""
    while (now := look()).keys() - asked:
        who = f"{', '.join(now.values())} {'is' if len(now) == 1 else 'are'} running there. "
        if yes or not sys.stdin.isatty():
            raise ValueError(who + "Close it yourself, or answer in a terminal without --yes")
        if _ask(who + "Stop it and close the pane? Type y or yes, or Esc to leave it running › ").strip().lower() not in ("y", "yes"):
            print("Left as it is")
            raise KeyboardInterrupt         # As Esc does.
        asked = now.keys()
    return now


def _put_away(sock, repo, name, yes):
    tree = trees.find(repo, name)
    folder, asked = tree.folder(), {}
    if folder != tree.trashed:
        print(trees.summary(tree), flush=True)
        asked = _stop(lambda: _running(sock, tree, folder), yes)
    tree = trees.put_away(repo, name)
    print(f"{tree.name} is in the Trash. Bring it back with: {trees._say('restore', tree.name)}", flush=True)
    for win, pid, *_ in _stop(lambda: _running(sock, tree, folder, tree.trashed), yes, asked):
        if _run(["kitty", "@", "--to", sock, "close-window", "--match", f"id:{win} and pid:{pid}"], 5)[0]:
            raise ValueError("A pane may still be open. An agent there now works in the Trash, so close it yourself")
    return 0


def _worktree(argv):
    op, *rest = argv or [""]
    yes, rest = "--yes" in rest, [a for a in rest if a != "--yes" or op == "files"]
    repo = trees.main_checkout(os.getcwd())
    if op == "files":
        if rest:
            copies.configure(STATE, repo, [] if rest == ["--none"] else rest)
        print("Selected", json.dumps(copies.selection(STATE, repo, print)))
        if not rest:
            print("Suggestions", json.dumps(copies.suggestions(repo)))
        return 0
    if op == "list" and not rest:
        for tree in trees.checkouts(repo):
            print(tree.name, "in the Trash" if tree.trashed else "unfinished" if tree.unfinished else tree.listed, sep="\t")
        return 0
    if op == "restore" and len(rest) == 1:
        print(f"{rest[0]} is back in {trees.restore(repo, rest[0])}")
        return 0
    sock = _own_kitty_socket()
    if not sock:
        return _no_socket("worktree")
    if op == "put-away" and len(rest) == 1:
        return _put_away(sock, repo, rest[0], yes)
    if op == "new" and len(rest) in (2, 3):
        branch, agent, *base = rest
        if agent not in agents.AGENTS or not shutil.which(agent):
            raise ValueError(f"{agent!r} is not an installed agent. Choose from: {', '.join(a for a in agents.AGENTS if shutil.which(a)) or 'none found, install one first'}")
        ctx = _context(sock, os.environ.get("KITTY_WINDOW_ID"))
        return _launch(sock, ctx, agent, [], _make(repo, branch, *base))
    raise ValueError("Use: kirx worktree new BRANCH AGENT [BASE], list, put-away NAME [--yes], restore NAME or files [PATH… | --none]")


def _make(repo, branch, base="HEAD"):
    with _progress("Preparing the checkout") as report:
        return trees.create(STATE, repo, branch, base, report)


def _execute(argv, choice):
    if argv[:1] == ["worktree"]:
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
        raise ValueError("Use: kirx setup NAME, or kirx setup --save NAME")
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
        repo = trees.main_checkout(cwd)
        ref = fanout._git(["symbolic-ref", "-q", "HEAD"], cwd)[1] or fanout.resolve_base(cwd, None)
        if not ref:
            raise ValueError("This repository has no commit yet. Make one and try again")
        item = _make(repo, branch, ref)
    return _launch(sock, ctx, fork.agent, fork.args, item)


def project_cmd(argv, choice=None):
    try:
        return _execute(argv, choice)
    except (OSError, ValueError, TypeError, KeyError) as e:
        print("kirx projects", launcher.clean_text(str(e), 800), file=sys.stderr)
        if choice and os.getenv("KIRX_PROJECT_ORIGIN") and sys.stdin.isatty():
            try:
                _ask("Enter to close")
            except KeyboardInterrupt:
                pass
        return 1
    except KeyboardInterrupt:
        return 1
