"""Execute validated Projects choices in the originating kitty."""
import codecs
from contextlib import contextmanager, suppress
import json
import os
import select
import shutil
import sys
import termios
import threading
import time
import tty
from types import SimpleNamespace

import kittymux_agents as agents
import kittymux_copies as copies
import kittymux_fanout as fanout
import kittymux_forks as forks
import kittymux_kept as kept
import kittymux_launcher as launcher
import kittymux_modal as modal
import kittymux_procs as procfs
import kittymux_projectcard as card
import kittymux_projects as plans
import kittymux_rexclient as rexclient
import kittymux_setups as setups
import kittymux_workflows as workflows
import kittymux_worktrees as trees

from . import CLI_PATH, undo
from .common import STATE
from .sockets import _ls, _no_socket, _own_kitty_socket, _run

CLOSED = " you just closed"           # a tab or pane that `kirx undo` can still bring back: its programs run on, out of sight
KEPT = " without a window"            # kept in Rex, and no pane shows it (`kirx left`)
_SHELLS = {"bash", "zsh", "fish", "sh", "dash", "ksh", "nu"}


class Usage(ValueError):
    """Used wrongly: exit 2. Everything else is exit 1."""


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
    for w in wins:
        if rexclient.VAR_BLOCK in (w.get("user_vars") or {}):       # What runs here is the client that shows it.
            raise ValueError(f"Pane {w['id']} runs in Rex, and a setup holds only local panes. Save a tab without Rex panes")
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
    """{(pane, its process, program, its command line): words} for every agent and program in this checkout, or in a pane kirX opened for it.
    A pane can run several at once, and each is one entry. What undo close still keeps running counts as open."""
    data, closed = _ls(sock, fresh=True), undo.panes(sock)
    if not data or closed is None:
        raise ValueError("kirX cannot ask kitty which tabs are open. Try again in a moment")
    found, token = {}, tree.said.get("token")
    for win in (*(ctx.window for ctx in workflows.contexts(data)), *closed, *map(_unseen, kept.alone())):
        said, procs = win.get("user_vars") or {}, sorted(win.get("foreground_processes") or [{}], key=lambda p: p.get("pid") or 0)
        places = [os.path.realpath(p["cwd"]) + "/" for p in (win, *procs) if p.get("cwd")]
        here = token and said.get("kirx_worktree") == token or any(p.startswith(f + "/") for p in places for f in folders)
        argvs = {p.get("pid"): p.get("cmdline") or [] for p in procs}
        busy = [pid for pid, argv in argvs.items() if pid != os.getpid() and argv[-3:] != ["--to", sock, "ls"] and not _idle(argv)]     # Not this command itself.
        for pid in busy if here else ():
            agent = agents.agent_in(argvs[pid], said)
            what = agents.product_label(agent) if agent else next(iter(agents.program_names(argvs[pid])), "A program")
            where = f' in a {win["closed"]}{CLOSED}' if win.get("closed") else KEPT if "kept" in win else f' in pane {win["id"]}'
            found[win["id"], win["pid"], pid, *([win["seen"]] if "seen" in win else argvs[pid])] = launcher.clean_text(what, 80) + where
    return found


def _unseen(view):
    """What is kept in Rex without a pane, as kitty describes a pane: also its jobs in the background, which end with it. `seen` is all of that
    as the question names it, and only that is ended (kittymux_kept.finish)."""
    seen = kept.now(view)
    pids = [int(line.split(":", 1)[0]) for line in seen.split("\n")]
    procs = [{"pid": pid, "cmdline": procfs.command(pid) or n == 0 and kept.command(view) or [], "cwd": os.path.realpath(f"/proc/{pid}/cwd")} for n, pid in enumerate(pids)]
    return {"id": KEPT, "pid": view["pid"], "kept": view, "seen": seen, "cwd": os.path.realpath(f"/proc/{view['pid']}/cwd"), "foreground_processes": procs}


def _stop(look, yes, asked):
    """What a person said yes to: all that runs there. Asks again while something new is there."""
    while (now := look()).keys() - asked:
        who = f"{', '.join(now.values())} {'is' if len(now) == 1 else 'are'} running there. "
        hidden, unseen = (all(words.endswith(end) for words in now.values()) for end in (CLOSED, KEPT))
        if yes or not sys.stdin.isatty():
            raise ValueError(who + ("Wait until the time to undo is over" if hidden else "End it with kirx left" if unseen else "Close it yourself") + ", or answer in a terminal without --yes")
        if _ask(who + ("Stop it now? Undo cannot bring it back then." if hidden else "End it now? It will be lost." if unseen else "Stop it and close the pane?") + " Type y or yes, or Esc to leave it running › ").strip().lower() not in ("y", "yes"):
            print("Left as it is")
            raise KeyboardInterrupt         # As Esc does.
        asked = now
    return {**now, **asked}


def _ended(programs, wait=5):
    """Whether all of these have ended, after `wait` seconds at most. Each is a pidfd, which never means another program."""
    end = time.monotonic() + wait
    return all(select.select([fd], [], [], max(0, end - time.monotonic()))[0] for fd in programs)


def _put_away(sock, repo, name, yes):
    tree = trees.find(repo, name)
    folder, asked = tree.folder(), {}
    if folder != tree.trashed:
        print(trees.summary(tree), flush=True)
        asked = _stop(lambda: _running(sock, tree, folder), yes, asked)
    tree = trees.put_away(repo, name)
    print(f"{tree.name} is in the Trash. Bring it back with: {trees._say('restore', tree.name)}", flush=True)
    there = lambda: _running(sock, tree, folder, tree.trashed)        # noqa: E731
    if asked := _stop(there, yes, asked):
        wrong = _close(sock, there, asked)
        trees.keep(repo, name)      # What they committed between the look and their end.
        if wrong:
            raise ValueError(wrong)
    return 0


def _close(sock, look, asked):
    """Close each pane that shows only what was approved, read again just before. Returns what went wrong, if anything did.
    kitty closes a pane, not a program: what starts in the instant between that look and the close goes with it."""
    left, programs = [], []
    try:
        for win, pid in dict.fromkeys(key[:2] for key in asked):
            now = {key: words for key, words in look().items() if key[:2] == (win, pid)}
            if now.keys() - asked:
                left += now.values()
                continue
            for key in now:
                with suppress(ProcessLookupError, TypeError):       # Ended just now, or kitty could not say which it is.
                    programs.append(os.pidfd_open(key[2]))
            if win == KEPT:
                view = next((v for v in kept.alone() if v["pid"] == pid), None)
                left += now.values() if now and not (view and kept.finish(view, next(iter(now))[3])) else ()
            elif now and _run(["kitty", "@", "--to", sock, "close-window", "--match", f"id:{win} and pid:{pid}"], 5)[0] and not undo.end(sock, win, pid):
                left += now.values()
        ended = _ended(programs)
        if left:
            return f"{', '.join(left)} may still run, and now works in the Trash. It started after you answered, or kitty did not close the pane. Look there and close it yourself"
        if not ended:
            return "A program has not stopped although its pane is closed, and it now works in the Trash. Stop it yourself. Commits it drops from here on can be lost after 30 days"
        return ""
    finally:
        for fd in programs:
            os.close(fd)


WORDS = {"new": (2, 3), "list": (0,), "put-away": (1,), "restore": (1,)}      # How many words each takes. `files` takes any.


def _worktree(argv):
    op, *rest = argv or [""]
    yes, rest = "--yes" in rest, [a for a in rest if a != "--yes" or op == "files"]
    if op != "files" and len(rest) not in WORDS.get(op, ()):
        raise Usage("Use: kirx worktree new BRANCH AGENT [BASE], list, put-away NAME [--yes], restore NAME or files [PATH… | --none]")
    repo = trees.main_checkout(os.getcwd())
    if op == "files":
        if rest:
            copies.configure(STATE, repo, [] if rest == ["--none"] else rest)
        print("Selected", json.dumps(copies.selection(STATE, repo, print)))
        if not rest:
            print("Suggestions", json.dumps(copies.suggestions(repo)))
        return 0
    if op == "list":
        for tree in trees.checkouts(repo):
            print(tree.name, "in the Trash" if tree.trashed else "unfinished" if tree.unfinished else tree.listed, sep="\t")
        return 0
    if op == "restore":
        print(f"{rest[0]} is back in {trees.restore(repo, rest[0])}")
        return 0
    sock = _own_kitty_socket()
    if not sock:
        return _no_socket("worktree")
    if op == "put-away":
        return _put_away(sock, repo, rest[0], yes)
    branch, agent, *base = rest
    if agent not in agents.AGENTS or not shutil.which(agent):
        raise ValueError(f"{agent!r} is not an installed agent. Choose from: {', '.join(a for a in agents.AGENTS if shutil.which(a)) or 'none found, install one first'}")
    ctx = _context(sock, os.environ.get("KITTY_WINDOW_ID"))
    return _launch(sock, ctx, agent, [], _make(repo, branch, *base))


def _make(repo, branch, base="HEAD"):
    with _progress("Preparing the checkout") as report:
        return trees.create(STATE, repo, branch, base, report)


def _execute(argv, choice):
    if argv[:1] == ["worktree"]:
        return _worktree(argv[1:])
    save = argv[1:2] == ["--save"]
    if not choice and (len(argv) != 2 + save or argv[-1].startswith("-")):
        raise Usage("Use: kirx setup NAME, or kirx setup --save NAME")
    sock = _own_kitty_socket()
    if not sock:
        return _no_socket("projects")
    own = os.getenv("KITTY_WINDOW_ID")
    parent = os.getenv("KIRX_PROJECT_ORIGIN") if choice else None
    ctx = _context(sock, parent or own)
    if not choice:
        return _save(ctx, argv[2], None) if save else _open(sock, ctx, argv[1])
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
        return 2 if isinstance(e, Usage) else 1
    except KeyboardInterrupt:
        return 1
