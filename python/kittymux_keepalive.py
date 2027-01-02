"""Keep this tab alive: move the agent of an ordinary tab into the Rex server on this computer, in the same conversation, so it goes on
when kitty closes. It still pauses when the computer sleeps.

Two halves. In kitty: `label` (is the menu item there), `ask` (the question) and `start`, which opens a small overlay over the pane. In
that overlay (`kirx keep-pane`, kirx_cli/keep.py): `read`, then `move`.

What they promise:
- Nothing is stopped before kirX knows the conversation from the process itself (`conversation`), can write the command that opens it again
  from options it knows (`again`), and has Rex on the line.
- The question is about one process and one conversation (`seen`). If either changed meanwhile, kirX asks again.
- Two copies never run at once. The old one is asked to end (SIGTERM, never SIGKILL), and no process on this computer may have the
  conversation when Rex is asked for it. Rex is asked ONCE. Without an answer nobody knows, so nothing asks again: the person gets the
  command and Rex's list. Only a no from Rex, or a program that ended there, offers to carry on here.
- Of the agent's environment only the folder of its account goes to Rex, which saves what it starts."""
from __future__ import annotations

from contextlib import contextmanager, suppress
import fcntl
from functools import lru_cache
import glob
import json
import os
from pathlib import Path
import shutil
import signal
import time
from typing import NamedTuple

import kittymux_resume as R

ROOT = Path(__file__).resolve().parent.parent
ACCOUNT = {"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}      # kept with the move; see kittymux_agentsnap._ACCOUNT_VARS
STOP_S = 10.0                    # how long an agent gets to save and leave
GONE_S = 5.0
START_S = 30.0                   # how long the conversation gets to open in Rex

GONE = "The agent is no longer there."
UNKNOWN = "kirX cannot tell which conversation this is."
UNMOVED = "kirX can't move this one. It was started in a way kirX cannot repeat."
EMPTY = "It has no conversation yet. Say something to it first."
CHANGED = "It changed since you were asked. Ask again."
TWICE = "This conversation is also open somewhere else."
MOVING = "Another agent is being moved. Try again in a moment."
NO_REX = "Rex does not answer."
STAYS = "It did not stop in time."
MAYBE = "Rex may have it already"
LOST = "Its answer did not arrive. Look before you open it again."
UNSEEN = "Its view did not open here."
FAILED = "It did not start in Rex."
NOT_ASKED = "kirX cannot tell whether it is working."
BYPASS = "It goes on without asking for permission."


class Cannot(Exception):
    """Why not, in words for the person. `carry`: the agent was stopped and no copy runs, so it may carry on here. `sent`: Rex was asked and
    may have it; the session it was asked in, "" for a new one."""
    def __init__(self, why: str, title: str = "", carry: bool = False, sent: str | None = None):
        super().__init__(why)
        self.title, self.carry, self.sent = title, carry, sent


class Agent(NamedTuple):
    pane: int
    name: str                    # "claude"
    sid: str
    argv: tuple                  # opens the conversation again
    cwd: str
    env: dict                    # the whole environment it has now: only ever for carrying on here
    home: str                    # Claude's folder for this account
    procs: tuple                 # ((pid, start time), …), the first one is asked to end


@lru_cache(maxsize=1)
def agents() -> dict:
    return R.load_agents(str(ROOT / "assets" / "resume-agents.json"), os.path.expanduser("~/.config/kittymux/resume.json"))


# ── the old one ───────────────────────────────────────────────────────────────
def _children(pid: int, proc: str = "/proc") -> list:
    try:
        return [int(c) for t in os.listdir(f"{proc}/{pid}/task") for c in Path(f"{proc}/{pid}/task/{t}/children").read_text().split()]
    except (OSError, ValueError):
        return []


def _argv(pid: int, proc: str = "/proc") -> list:
    try:
        return [a.decode("utf-8", "replace") for a in Path(f"{proc}/{pid}/cmdline").read_bytes().split(b"\0") if a]
    except OSError:
        return []


def _env(pid: int, proc: str = "/proc") -> dict:
    try:
        raw = Path(f"{proc}/{pid}/environ").read_bytes()
    except OSError:
        return {}
    return {k: v for k, eq, v in (os.fsdecode(row).partition("=") for row in raw.split(b"\0")) if eq}


def _is(pid: int, name: str, proc: str = "/proc") -> bool:
    return (R.agent_of(agents(), _argv(pid, proc)) or ("",))[0] == name


def _family(pid: int, name: str, proc: str = "/proc") -> tuple:
    """The agent's own processes at and under `pid`: a launcher in node and the program it starts are both the agent."""
    out, todo = [], [pid]
    while todo:
        at = todo.pop(0)
        todo += _children(at, proc)
        if at == pid or _is(at, name, proc):
            start = R.proc_start(at, proc)
            if start is not None:
                out.append((at, start))
    return tuple(out)


def _alive(procs, proc: str = "/proc") -> list:
    """Those still running. A zombie has ended."""
    out = []
    for pid, start in procs:
        try:
            state = Path(f"{proc}/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except (OSError, IndexError):
            continue
        if state not in "ZX" and R.proc_start(pid, proc) == start:
            out.append((pid, start))
    return out


def home_of(env: dict, home: str) -> str:
    """Claude's folder for the account with this environment."""
    return env.get("CLAUDE_CONFIG_DIR") or os.environ.get("KITTYMUX_CLAUDE_HOME") or os.path.join(home, ".claude")


def conversation(name: str, pids, claude: str, proc: str = "/proc") -> str:
    """The conversation these processes have open, as they themselves say it. "" when they do not, or say more than one."""
    d = agents().get(name) or {}
    if d.get("locator") == "claude-registry":
        ids = {got["id"] for pid in pids if (got := R.claude_session(claude, pid, proc))}
    elif d.get("locator") == "open-file" and d.get("open_file_pattern"):
        ids = set(R.open_session_ids(list(pids), d["open_file_pattern"], proc))
    else:
        ids = ()
    return next(iter(ids)) if len(ids) == 1 else ""


def again(name: str, argv, idx: int, sid: str) -> tuple | None:
    """The command that opens this conversation again, or None. Only options kirX knows and keeps (assets/resume-agents.json): any other word
    may be a first task, which would run a second time, or open another conversation."""
    d, rest, kept = agents()[name], list(argv[idx + 1:]), []
    opens = [sid if t == "{id}" else t for t in d["exact"]]
    for i in range(len(rest)):
        if rest[i:i + len(opens)] == opens:               # kirX opened it this way before
            del rest[i:i + len(opens)]
            break
    while rest:
        flag, joined, _value = rest[0].partition("=")
        two = not joined and len(rest) > 1 and not rest[1].startswith("-")
        if flag in d.get("strip_with_value", ()):
            n = 1 + two
        elif flag in d["keep_with_value"] and (joined or two):
            n = 1 + two
            kept += rest[:n]
        elif rest[0] in d["keep"] or rest[0] in d.get("strip", ()):
            n = 1
            kept += [rest[0]] if rest[0] in d["keep"] else []
        else:
            return None
        del rest[:n]
    return (*argv[:idx + 1], *kept, *opens) if idx < 2 else None


def _says(name: str, pid: int, proc: str = "/proc") -> str:
    """The conversation this one process says it has open."""
    env = _env(pid, proc)
    return conversation(name, [pid], home_of(env, env.get("HOME") or os.path.expanduser("~")), proc)


def copies(name: str, sid: str, proc: str = "/proc") -> tuple:
    """Every process of this agent on this computer that has this conversation open, or was started on it."""
    found = []
    for entry in os.listdir(proc):
        if entry.isdecimal() and (R.agent_of(agents(), argv := _argv(pid := int(entry), proc)) or ("",))[0] == name:
            start = R.proc_start(pid, proc)
            if start and (sid in argv or _says(name, pid, proc) == sid):
                found.append((pid, start))
    return tuple(_alive(found, proc))


def read(window: dict | None, home: str, seen: tuple = (), proc: str = "/proc") -> Agent:
    """The agent in this pane (a row of sessions._live_windows), or Cannot. `seen`: (pid, start time, conversation) the question was about."""
    hit = next(((p, got) for p in (window or {}).get("fg", []) if p["pid"] and (got := R.agent_of(agents(), p["cmdline"]))), None)
    if hit is None:
        raise Cannot(GONE)
    pid, (name, idx) = hit[0]["pid"], hit[1]
    env, procs = _env(pid, proc), _family(pid, name, proc)
    claude = home_of(env, home)
    sid = conversation(name, [p for p, _ in procs], claude, proc)
    if not sid:
        raise Cannot(UNKNOWN)
    argv = again(name, hit[0]["cmdline"], idx, sid)
    if not argv:
        raise Cannot(UNMOVED)
    if name == "claude" and not glob.glob(os.path.join(glob.escape(claude), "projects", "*", sid + ".jsonl")):
        raise Cannot(EMPTY)
    if len(seen) != 3 or tuple(seen[:2]) not in procs or seen[2] != sid:
        raise Cannot(CHANGED)
    if set(copies(name, sid, proc)) - set(procs):
        raise Cannot(TWICE)
    try:
        cwd = os.readlink(f"{proc}/{pid}/cwd")
    except OSError:
        cwd = window["cwd"]
    return Agent(window["id"], name, sid, (shutil.which(argv[0], path=env.get("PATH")) or argv[0], *argv[1:]), cwd, env, claude, procs)


def same(agent: Agent) -> bool:
    """Is it still that process, in that conversation? Asked right before it is stopped."""
    return agent.procs[0] in _alive(agent.procs) and conversation(agent.name, [p for p, _ in agent.procs], agent.home) == agent.sid


@contextmanager
def alone():
    """One move at a time on this computer: two over one pane would each start a copy. The lock goes with the process."""
    import kittymux_layout
    folder = kittymux_layout.state_dir()
    os.makedirs(folder, mode=0o700, exist_ok=True)
    fd = os.open(os.path.join(folder, "keep.lock"), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Cannot(MOVING) from None
        yield
    finally:
        os.close(fd)


def until(what, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while not what():
        if time.monotonic() > end:
            return False
        time.sleep(.1)
    return True


def stop(procs, seconds: float = STOP_S) -> bool:
    """Ask the agent to end and wait until all of it has. Half way, what is left of it is asked directly."""
    def ask(pid, start):
        with suppress(ProcessLookupError):
            fd = os.pidfd_open(pid)                       # this process for good, even if the number is used again
            try:
                if R.proc_start(pid) == start:
                    signal.pidfd_send_signal(fd, signal.SIGTERM)
            finally:
                os.close(fd)
    ask(*procs[0])
    if until(lambda: not _alive(procs), seconds / 2):
        return True
    for process in _alive(procs):
        ask(*process)
    return until(lambda: not _alive(procs), seconds / 2)


# ── the new one ───────────────────────────────────────────────────────────────
class Rex:
    """The server on this computer. Every method raises one of `_bad()` when it does not answer as it should."""
    def __init__(self, server: str | None = None):
        import kittymux_rexclient as C
        self.C, self.sid = C, ""
        self.ctrl, self.server = C.connect_client(server)
        self.ready()

    def ready(self) -> None:
        sessions = self.ctrl.call("session.list", {}).get("sessions") or []
        self.sid = sessions[0]["session_id"] if sessions else ""
        if self.sid:
            self.ctrl.call("session.attach", {"session_id": self.sid})

    def start(self, command, cwd: str, label: str) -> None:
        """Ask for the new copy. Call it once: a request without an answer may have been carried out."""
        import kittymux_layout
        theme = self.C.active_theme_args(kittymux_layout.state_dir()) or None
        layout = self.C._shell_layout(cwd, command=command, theme=theme, interactive=True)
        if self.sid:
            window = self.ctrl.call("session.new_window", {"session_id": self.sid, "layout": layout, "focus": True, "window_label": label})
        else:
            got = self.ctrl.call("session.create", {"initial_windows": [{"layout": layout}]})
            self.sid, window = got["session_id"], got["initial_windows"][0]
        self.wid, self.bid = window["window_id"], window["block_ids"][0]

    def ended(self) -> bool:
        """Did the program there end? Then its terminal is closed as well: Rex would start a saved one again after a restart."""
        import kittymux_rexattach as RA
        if self.sid not in [s["session_id"] for s in self.ctrl.call("session.list", {})["sessions"]]:
            return True                                   # the session went with its last terminal
        if self.bid not in json.dumps(self.ctrl.call("session.attach", {"session_id": self.sid})["view"]):
            return True
        got = self.ctrl.call(f"{RA.TERMINAL_CREATOR}.process", {"session_id": self.sid, "block_id": self.bid, "args": {}})
        if not got.get("last_exit") or got.get("child"):
            return False
        self.C.close_block(self.ctrl, self.sid, self.bid, undoable=False)
        return True

    def view(self, sock: str, over: int, name: str) -> int | None:
        from kirx_cli import CLI_PATH
        return self.C.launch_attached_pane(sock, CLI_PATH, self.server, self.sid, self.wid, self.bid, location="over",
                                           pane_title=name, anchor_kitty_id=over, agent=name)

    def close(self) -> None:
        with suppress(*_bad()):
            self.ctrl.ws.close(graceful=True)


def _bad() -> tuple:
    from kittymux_rexattach import ProtocolError
    return OSError, ValueError, KeyError, IndexError, TypeError, ProtocolError


def command(agent: Agent) -> list:
    """What Rex starts, and starts again after the server did. The account's folder goes in front, so a shell's own settings cannot change it."""
    key = ACCOUNT.get(agent.name, "")
    return (["env", f"{key}={agent.env[key]}"] if agent.env.get(key) else []) + list(agent.argv)


def move(agent: Agent, connect, view, sure=lambda: True, say=lambda words: None, *, stop_s=STOP_S, gone_s=GONE_S, start_s=START_S) -> None:
    """Move it, or raise Cannot. `connect()` gives a Rex. `sure()` is the last look before it is stopped. `view(rex)` shows the new one here."""
    from kittymux_rexattach import Declined
    try:
        rex = connect()                                   # before anything is stopped
    except _bad():
        raise Cannot(NO_REX) from None
    try:
        if not sure():
            raise Cannot(CHANGED)
        say("Stopping it here")
        if not stop(agent.procs, stop_s):
            raise Cannot(STAYS)
        say("Starting it again in Rex")
        try:
            rex.ready()
        except _bad():
            raise Cannot(NO_REX, carry=True) from None
        if not until(lambda: not copies(agent.name, agent.sid), gone_s):
            raise Cannot(TWICE)

        def runs():                                       # it says so itself: one that was only started on it may still refuse
            return any(_says(agent.name, pid) == agent.sid for pid, _ in copies(agent.name, agent.sid))
        try:
            rex.start(command(agent), agent.cwd, agent.name)
        except Declined:
            raise Cannot(FAILED, carry=True) from None    # the only no that means it was not made
        except _bad():
            raise Cannot(LOST, MAYBE, sent=rex.sid) from None
        try:
            if not until(lambda: runs() or rex.ended(), start_s) or not (opened := runs()) and not rex.ended():
                raise OSError("neither open nor ended")
        except _bad():
            raise Cannot(LOST, MAYBE, sent=rex.sid) from None
        if not opened:
            raise Cannot(FAILED, carry=True)
        if not view(rex):
            raise Cannot(UNSEEN, "It runs in Rex", sent=rex.sid)
    finally:
        rex.close()


# ── in kitty ──────────────────────────────────────────────────────────────────
def label(panes) -> str:
    """The menu item's words, or "" when there is nothing to keep. `panes`: (command lines, user vars) of each pane of the tab."""
    import kittymux_agents
    panes = list(panes)
    if not hasattr(os, "pidfd_open"):
        return ""                                         # not Linux
    found = [hit[0] for cmds, uv in panes if not (uv or {}).get("kittymux_rex_block")
             if (hit := next((h for c in cmds if (h := R.agent_of(agents(), list(c)))), None))]
    if len(found) != 1 or "keep" not in agents()[found[0]]:
        return ""
    return "Keep this tab alive" if len(panes) == 1 else f"Keep {kittymux_agents.product_label(found[0])} alive"


def _panes(boss, tab) -> list:
    from kittymux_cards import foreground
    from kittymux_tabactions import _live_windows
    return [(w, [foreground(w.child)[0]], getattr(w, "user_vars", {})) for w in _live_windows(boss, tab)]


def label_of(boss, tab) -> str:
    return label((cmds, uv) for _w, cmds, uv in _panes(boss, tab))


def risky(name: str, argv) -> bool:
    """Was it told not to ask for permission? The move keeps that."""
    import kittymux_launcher as L
    return bool(L.risk_of(L.load_risk(str(ROOT / "assets" / "agent-risk.json"), os.path.expanduser("~/.config/kittymux/risk.json")), name, list(argv)))


def busy(pane) -> str:
    """Why stopping the agent in this pane would interrupt it, or ""."""
    import kittymux_ask
    import kittymux_closeguard as guard
    import kittymux_closerule
    states, ids = kittymux_closerule.check([pane], "auto")          # also with "Ask before closing" off: the move does end it
    ids = [i for i in ids if states[str(i)][0] in guard.BUSY]
    return kittymux_ask.reason(states, ids) if ids else ""


def now(boss, pane_id: int) -> str:
    """For the overlay, which runs outside kitty (modal-kit.py --keep): what only kitty knows about the pane below it. A shell that shows its
    prompt can still have a job in the background."""
    pane = boss.window_id_map.get(pane_id)
    return json.dumps({} if pane is None else {"busy": busy(pane), "prompt": bool(pane.at_prompt) and not _children(pane.child.pid)})


def _seen(pane, name: str) -> tuple:
    """(pid, start time, conversation) of the agent in front in this pane, or ()."""
    try:
        pid = os.tcgetpgrp(pane.child.child_fd)
    except (OSError, ValueError, TypeError, AttributeError):
        return ()
    procs = _family(pid, name)
    sid = conversation(name, [p for p, _ in procs], home_of(_env(pid), os.path.expanduser("~")))
    return (*procs[0], sid) if procs and sid else ()


def ask(boss, tab_id: int) -> bool:
    """The question, or first what Rex still needs."""
    import kittymux_agents
    import kittymux_ask
    import kittymux_rexclient as C
    tab = boss.tab_for_id(tab_id)
    if tab is None or not label_of(boss, tab):
        return False
    pane, (name, idx), argv = next((w, hit, cmds[0]) for w, cmds, uv in _panes(boss, tab) if not uv.get("kittymux_rex_block") and (hit := R.agent_of(agents(), list(cmds[0]))))

    def question(title, lines, yes, then):
        boss.confirm(kittymux_ask.Ask(f"{title}\n{lines}", title, lines, yes, tab_id), lambda ok, *_: then() if ok else None,
                     window=boss.active_window, title=title, confirm_on_accept=False)
        return True
    if not C.is_local_rex_ready():
        if shutil.which("rex"):
            return question("Start Rex first?", "Rex keeps an agent running without kitty.\nIt is not running on this computer.", "Start Rex",
                            lambda: boss.run_background_process([str(ROOT / "bin" / "kirx"), "rex", "setup", "--start"]))
        return question("Install Rex first", "Rex keeps an agent running without kitty.\nIt is not installed on this computer.", "Open its page", lambda: boss.open_url(C.INSTALL_URL))
    seen = _seen(pane, name)
    if not seen or not again(name, argv, idx, seen[2]):
        return start(boss, pane)                          # it says why not: a question here would promise what cannot be kept
    why, who = busy(pane), kittymux_agents.product_label(name)
    lines = (why, "It restarts in the same conversation.", risky(name, argv) and BYPASS, "Closing kitty will not stop it. Sleep pauses it.")
    return question(f"Keep {who} alive?", "\n".join(filter(None, lines)), "Keep alive", lambda: start(boss, pane, (*seen, *["busy"] * bool(why))))


def start(boss, pane, seen: tuple = ()) -> bool:
    """The overlay that does the work, over the pane it is about. No tab changes and no other window gets the keyboard. `seen`: what the question
    was about, and "busy" when it said so."""
    tab = pane.tabref()
    if tab is None or boss.window_id_map.get(pane.id) is not pane:
        return False
    from kitty.tabs import SpecialWindow
    tab.new_special_window(SpecialWindow([str(ROOT / "bin" / "kirx"), "keep-pane", str(pane.id), *map(str, seen)], overlay_for=pane.id, cwd="/",
                                         override_title="Keep alive"), copy_colors_from=pane)
    return True
