"""Shells and agents that live in Rex, in panes that look and behave like any other ("kept" panes). `kirx rex keep` is the pane's program:
it shows a terminal of this computer's Rex server (native/rex-attach/src/keep.rs). Closing kitty, a crash or an update leaves that terminal
running, and the next kitty shows it where it was.

One file per terminal, `$XDG_RUNTIME_DIR/kirx/views/<block>`, written by the viewer: what runs there and which pane shows it. The viewer
holds a lock on it while it lives, so a file without one is a program that runs without a window. The folder is in memory: after a reboot or
a logout it is gone, and so is everything that ran.

In kitty: every pane kitty starts passes `Tab.new_window`. A shell or an agent is started through `keep` there; everything else, and
everything when Rex is not there, starts as always. The pane's child then answers for the program in Rex (`Kept`), so that its
folder, its command and its state are read as in any pane. Linux only: both sides know a process by /proc."""
from __future__ import annotations

import os
import re
import stat
import struct
import sys
import time

WAS = "KIRX_KEPT_WAS"                # in a saved layout: the terminal this pane showed, as <block>:<pid>:<start>
SESSION = "kirX"                     # the Rex session they are in
TICKS = os.sysconf("SC_CLK_TCK")
NO = "no"                            # in its place: this one pane stays an ordinary one
SHOW = "KIRX_KEPT_SHOW"              # the same for one that somebody picked from a list: it is shown even while the setting is off
VAR = "kittymux_kept"                # the same, as a variable of the pane
LINUX = sys.platform.startswith("linux") and os.path.exists("/proc/self/stat")
ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
CLIENT = os.path.join(ROOT, "native", "target", "release", "kirx-rex-attach")
PACE = (2.0, 10.0)                   # the layout is saved this long after a change, this far apart: the next kitty opens it by itself
USAGE = b"[--was BLOCK:PID:START] [--only]"                  # in the client's help: an older one cannot do all of this
CLI = os.path.join(ROOT, "bin", "kittymux")
MOST = 1 << 16                       # a view file has ten short lines
ENVIRON = 1 << 20                    # of what a program was started with: a huge environment is not read to its end
CHANGED = 3                          # what `kirx left end --seen` says when something else runs there by now
PANE = ("KITTY_WINDOW_ID", "KITTY_PID", "KITTY_LISTEN_ON", "KITTY_PUBLIC_KEY")
_ID = re.compile(r"[0-9A-Za-z-]{1,64}")
_WAS = re.compile(r"([0-9A-Za-z-]{1,64}):(\d{1,10}):(\d{1,20})")


# ── what is kept: no kitty here ───────────────────────────────────────────────
def server(env=None) -> str:
    """This computer's Rex socket. A kitty with sockets or a state folder of its own (a test, `kirx demo`) uses only a server it is given by
    name: what somebody tries out must never end up among their real sessions."""
    env = os.environ if env is None else env
    if private(env):
        return env.get("KITTYMUX_REX_ENDPOINT", "")
    if env.get("REX_SERVER"):
        return env["REX_SERVER"]
    base = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    new, old = os.path.join(base, "rex", "server.sock"), os.path.join(base, "rex")
    return old if not os.path.exists(new) and os.path.exists(old) and not os.path.isdir(old) else new


def private(env) -> bool:
    return bool(env.get("KITTYMUX_SOCKET_DIRS") or env.get("KITTYMUX_STATE"))


def lacking(env=None) -> str:
    """What is missing for keeping tabs, in a few words, or "". Cheap: kitty asks before every new pane."""
    env = os.environ if env is None else env
    srv = server(env)
    if not LINUX:
        return "only on Linux"
    if env.get("KIRX_REX_ATTACH") == "python":
        return "KIRX_REX_ATTACH asks for the other client"
    if why := client():
        return why
    if not env.get("XDG_RUNTIME_DIR"):
        return "no private runtime folder"
    if srv.partition("://")[0] not in (srv, "unix"):
        return "REX_SERVER names another computer"
    if not srv:
        return "this kitty has a state folder of its own and no KITTYMUX_REX_ENDPOINT"
    path = srv.removeprefix("unix://")
    try:
        if os.stat(path).st_uid != os.getuid():
            return "the Rex server here is not yours"
    except OSError:
        return "no Rex server runs here"
    return _unwell(srv, env)


def client() -> str:
    """What is wrong with the native client, or "". It is built apart from these files, so it may be an older one."""
    global _CLIENT
    try:
        st = os.stat(CLIENT)
        if _CLIENT[0] != (st.st_mtime_ns, st.st_size):
            with open(CLIENT, "rb") as f:
                _CLIENT = (st.st_mtime_ns, st.st_size), USAGE in f.read(1 << 25) and os.access(CLIENT, os.X_OK)
        return "" if _CLIENT[1] else "kirX's native client is older than kirX"
    except OSError:
        return "kirX's native client is not built"


_CLIENT: tuple = (None, False)


def _unwell(srv: str, env) -> str:
    """The last try failed less than a minute ago: the client wrote down why."""
    import hashlib
    path = os.path.join(env["XDG_RUNTIME_DIR"], "kirx", "unwell", hashlib.sha1(srv.encode()).hexdigest()[:16])
    try:
        if time.time() - os.stat(path).st_mtime > 60:
            return ""
        with open(path, encoding="utf-8") as f:
            why = f.read(200)
    except OSError:
        return ""
    if "ConnectionRefused" in why:                      # nobody listened, which costs nothing to ask again: it may be back
        import socket
        try:
            with socket.socket(socket.AF_UNIX) as s:
                s.setblocking(False)
                s.connect(srv.removeprefix("unix://"))
            return ""
        except OSError:
            return "no Rex server runs here"
    if "Revision(Newer)" in why:
        return "Rex is newer than this kirX understands"
    return "this Rex is too old" if "Revision" in why else "Rex did not answer in time"


def folder(env=None) -> str:
    base = (os.environ if env is None else env).get("XDG_RUNTIME_DIR")
    return os.path.join(base, "kirx", "views") if base else ""


def _open(path: str, mode: str = "r"):
    """A view file. FileNotFoundError: there is none. Any other OSError: nobody can say whether a window shows that terminal, so it counts as
    shown. Never waits, whatever has that name."""
    fd = os.open(path, (os.O_RDONLY if mode == "r" else os.O_RDWR) | os.O_NOFOLLOW | os.O_NONBLOCK)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > MOST:
        os.close(fd)
        raise PermissionError(path)
    return open(fd, mode, encoding="utf-8")


def _holder(f) -> int | None:
    """The process that has this file locked, which is the viewer in the pane that shows it, or None. Asking takes nothing."""
    import fcntl
    lock = struct.unpack("hhqqi4x", fcntl.fcntl(f, fcntl.F_GETLK, struct.pack("hhqqi4x", fcntl.F_RDLCK, 0, 0, 0, 0)))
    return None if lock[0] == fcntl.F_UNLCK else lock[4]


def _in_use(path: str) -> bool:
    try:
        with _open(path) as f:
            return _holder(f) is not None
    except FileNotFoundError:
        return False
    except OSError:
        return True


def read(path: str) -> dict | None:
    """One view file, or None when it is not one of ours. `viewer`: who has it open now, whatever it says. `alive`: its program runs."""
    import kittymux_procs as P
    try:
        with _open(path) as f:
            holder, rows = _holder(f), dict(line.split("=", 1) for line in f.read().splitlines() if "=" in line)
            out = {"id": os.path.basename(path), "pid": int(rows["PID"]), "start": int(rows["START"]), "viewer": holder or 0, "shown": holder is not None,
                   "block": rows["BLOCK"], "session": rows["SESSION"], "server": rows["SERVER"], "kitty": int(rows.get("KITTY_PID") or rows.get("LAST_KITTY_PID") or 0),
                   "env": {k: v for k, v in rows.items() if k.startswith("KITTY_")}, "since": os.fstat(f.fileno()).st_mtime}
    except (OSError, ValueError, KeyError):
        return None
    out["alive"] = P.alive(out["pid"], out["start"])
    return out


def views(env=None) -> list[dict]:
    where = folder(env)
    try:
        names = [n for n in os.listdir(where) if _ID.fullmatch(n)] if where else []
    except OSError:
        return []
    return [v for v in (read(os.path.join(where, n)) for n in names) if v is not None]


def alone(env=None, theirs=None) -> list[dict]:
    """What runs without a window, the oldest first. `theirs` (`again`): what only Rex can say is ours."""
    known = views(env)
    return sorted([v for v in known if v["alive"] and not v["shown"]] + _strays(env, {v["id"] for v in known if v["alive"]}, theirs or {}), key=lambda v: (v["since"], v["pid"]))


def again(rows: list) -> dict:
    """{block: (session, window)} of our session in Rex, from kittymux_rexclient.running. After a restart Rex starts a shell in place of each
    that ended, and that one has nothing of ours in its environment."""
    return {r["block_id"]: (r["session_id"], r["window_id"]) for r in rows if r["name"] == SESSION}


def _strays(env, known: set, theirs: dict) -> list[dict]:
    """What is ours and has no file, or one about what ran there before: it was lost, or Rex started again. A program knows its block, and mostly
    that it is one of ours."""
    import kittymux_procs as P
    out, rex, here = [], {}, ((os.environ if env is None else env).get("XDG_RUNTIME_DIR") or "").encode()
    if not here:
        return out
    boot = time.time() - time.clock_gettime(time.CLOCK_BOOTTIME)
    for pid in (int(n) for n in os.listdir("/proc") if n.isdigit()):
        try:
            if os.stat(f"/proc/{pid}").st_uid != os.getuid():
                continue
            p = P.read(pid)
            if p is None or not rex.setdefault(p.ppid, (q := P.read(p.ppid)) is not None and q.name.startswith("rex")):
                continue
            with open(f"/proc/{pid}/environ", "rb") as f:
                own = dict(v.split(b"=", 1) for v in f.read(ENVIRON).split(b"\0") if v.startswith((b"KIRX_KEPT=", b"REX_BLOCK=", b"XDG_RUNTIME_DIR=")))
            block = own[b"REX_BLOCK"].decode()
            if block not in theirs and own.get(b"XDG_RUNTIME_DIR") != here:          # a server of somebody else's test
                continue
            session, window = theirs.get(block) or (own[b"KIRX_KEPT"].decode(), "")
        except (OSError, KeyError, ValueError):
            continue
        ident = block.rsplit(":", 1)[-1]
        if _ID.fullmatch(ident) and ident not in known and not _in_use(os.path.join(folder(env), ident)):
            out.append({"id": ident, "pid": pid, "start": p.start, "viewer": 0, "block": block, "session": session, "window": window, "server": server(env), "kitty": 0,
                        "env": {}, "since": _made(ident) or boot + p.start / TICKS, "shown": False, "alive": True})
    return out


def _made(ident: str) -> float:
    """When Rex made this terminal: its ids begin with that (UUID 7). Rex starts all its old shells again at once, so their own age is the same."""
    return int(ident.replace("-", "")[:12], 16) / 1000 if re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[0-9a-f-]{17}", ident) else 0.0


def was(view: dict) -> str:
    return f"{view['id']}:{view['pid']}:{view['start']}"


def shown(env=None) -> set:
    """The ids of the terminals that some window shows, in any kitty."""
    return {v["id"] for v in views(env) if v["shown"]}


def free(panes, mine, env=None) -> list:
    """The panes of a Rex window without the kept ones another window shows: one terminal is never on the screen twice."""
    there = {"block:" + b for b in shown(env)} - set(mine)
    return [p for p in panes if p.block_id not in there]


def taken(view: dict | None) -> bool:
    """Whether a window shows this one already; it says so."""
    if not view or not view["shown"]:
        return False
    print("kirx rex: that terminal is open in another window already", file=sys.stderr)
    return True


def of_block(block: str, env=None) -> dict | None:
    """The view of a Rex block when it is one of these and its program runs. Whoever wants to open it looks at `shown` first."""
    ident = str(block).rsplit(":", 1)[-1]
    if not _ID.fullmatch(ident) or not folder(env):
        return None
    view = read(os.path.join(folder(env), ident))
    return view if view and view["alive"] else next((v for v in _strays(env, set(), {}) if v["id"] == ident), None)


def hold(block: str, env=None):
    """Show this block in the caller, which keeps what this returns. None: it is not a kept one. ProtocolError: a window shows it already."""
    import fcntl
    ident = str(block).rsplit(":", 1)[-1]
    if not _ID.fullmatch(ident) or not folder(env):
        return None
    f = None
    try:
        f = _open(os.path.join(folder(env), ident), "r+")
        fcntl.lockf(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _shown_here(f)
    except FileNotFoundError:
        return None
    except OSError:
        if f is not None:
            f.close()
        import kittymux_rexapi
        raise kittymux_rexapi.ProtocolError("This terminal is open in another window already.") from None
    return f


def _shown_here(f) -> None:
    """Its programs look up in this file where to ask: that is the caller's pane now, or none outside kitty. LAST_KITTY_PID keeps which kitty
    had it, and opens it again when that one is gone."""
    old = f.read().splitlines()
    if not old or not old[0].startswith("BLOCK="):
        return
    rows, here = dict(line.split("=", 1) for line in old if "=" in line), dict(os.environ)
    refresh(here)
    pane = [f"{k}={here[k]}" for k in PANE if k in here]
    last = rows.get("KITTY_PID") or rows.get("LAST_KITTY_PID")
    text = "\n".join([*(line for line in old if not line.startswith(("VIEWER=", "KITTY_", "LAST_"))), f"VIEWER={os.getpid()}",
                      *(pane or ([f"LAST_KITTY_PID={last}"] if last else []))]) + "\n"
    f.seek(0)
    f.write(text)
    f.truncate()                         # which writes out what is waiting first


def _below(root: int, kitty: str) -> bool:
    """Is this a program of the terminal whose first one is `root`, also in a session of its own, as some agents start their hooks? Not when
    the kitty it knows is in between."""
    import kittymux_procs as P
    if os.getsid(0) == root:
        return True
    pid = os.getpid()
    while pid > 1 and pid != root and str(pid) != kitty and (p := P.read(pid)) is not None:
        pid = p.ppid
    return pid == root


def refresh(env) -> None:
    """A program outlives the pane it was started in, and its KITTY_ variables name that old pane. Point `env` at the one that shows it now.
    Only for a program of that terminal: a kitty started from one hands REX_BLOCK on to all its panes. lib/kept.sh and native/kitty do the same."""
    ident = env.get("REX_BLOCK", "").rsplit(":", 1)[-1]
    if not env.get("KITTY_PID") or not _ID.fullmatch(ident) or not folder(env):
        return
    view = read(os.path.join(folder(env), ident))
    if view and view["shown"] and (_below(view["pid"], env["KITTY_PID"]) or not os.path.exists(f"/proc/{env['KITTY_PID']}")):
        for name in PANE:
            env.pop(name, None)
        env.update(view["env"])


def cwd(view: dict) -> str:
    try:
        return os.readlink(f"/proc/{_group(view)}/cwd").removesuffix(" (deleted)")
    except OSError:
        return os.path.expanduser("~")


def _group(view: dict) -> int:
    import kittymux_procs as P
    p = P.read(view["pid"])
    return p.fg if p is not None and p.fg > 0 else view["pid"]


def command(view: dict) -> list[str]:
    import kittymux_procs as P
    return P.command(_group(view)) or P.command(view["pid"])


def now(view: dict) -> str:
    """What is in front there now, PID:START:NAME, and a line like it for each job in the background, which ends with it. A question names them
    (`said`), and only those are ended."""
    import kittymux_ask
    import kittymux_procs as P
    group, snap = _group(view), P.snapshot(view["pid"], 0, view["start"])
    p = P.read(group)
    return "\n".join([f"{group}:{p.start if p else 0}:{kittymux_ask.program(P.command(group) or P.command(view['pid']))}",
                      *(f"{j.pid}:{j.start}:{kittymux_ask.program(P.command(j.pid) or [j.name])}" for j in (P.Pane(snap).jobs() if snap else ()))])


def said(seen: str) -> tuple[str, list[str]]:
    """The names in `now`: (what is in front, the jobs in the background)."""
    name, *jobs = [line.split(":", 2)[2] for line in seen.split("\n")]
    return name, jobs


def among(jobs: list[str]) -> str:
    """The jobs in a few words: a question is one small card."""
    return jobs[0] if len(jobs) == 1 else f"{', '.join(jobs[:2])} and {len(jobs) - 2} more" if len(jobs) > 2 else " and ".join(jobs)


def _started(view: dict) -> list[str]:
    """The command of its first program, or [] while that still waits for it (`kirx rex shell`)."""
    import kittymux_procs as P
    run = P.command(view["pid"])
    return run if run[:1] != [CLIENT] else []


def agent(view: dict) -> list[str]:
    """What it was started as, or [] for a shell."""
    import kittymux_procs as P
    run = _started(view)
    return run if run and os.path.basename(run[0]).lstrip("-") not in P.SHELLS else []


def safe(run: list[str], window) -> list[str]:
    """An agent's command as a layout may hold it: without its secrets, and without any word that only stands for one. When it cannot be started
    without them, our note that says so."""
    import kittymux_agents
    import kittymux_journal
    import kittymux_mask
    argv, _, blocked = kittymux_mask.startable(kittymux_mask.command(run))
    if not blocked:
        return argv
    return [CLI, "resume-prompt", "--note", kittymux_journal.start_note({"agent": kittymux_agents.agent_in(run) or kittymux_mask.text(os.path.basename(run[0])), "blocked": blocked,
                                                                         "sid": (getattr(window, "user_vars", None) or {}).get("kittymux_sid")})]


def _safe_ask(cmd: list[str], window) -> list[str]:
    """The same for our question (`asks`), which holds the command twice."""
    import kittymux_resume
    info = kittymux_resume.parse_info(cmd[3]) if cmd[2] == "--info" else None
    if info is None:
        return cmd
    orig, again = safe(info["orig"], window), safe(info["resume"], window)
    return orig if orig[0] == CLI else again if again[0] == CLI else [*cmd[:3], kittymux_resume.prompt_info(info["agent"], info["mode"], info["sid"], orig, again)]


def finish(view: dict, seen: str = "") -> bool | None:
    """End one for good, with what it started, as closing its pane would (kittymux_ending). True when it is gone. None, and nothing is ended,
    when something else than `seen` (`now`) is in front by now: a person agreed to end that one. Nothing is ended that a window shows: no
    viewer can open it while this has its file. Only ever because a person asked: nobody can tell from outside whether a shell waits for
    nothing or for an answer."""
    import fcntl
    import kittymux_ending
    import kittymux_procs as P
    held = None
    try:
        held = _open(os.path.join(folder(), view["id"]), "r+")
        fcntl.lockf(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except FileNotFoundError:
        pass
    except OSError:
        if held is not None:
            held.close()
        return False
    try:
        snap = P.snapshot(view["pid"], 0, view["start"])
        if snap is None:
            return True                                                      # it ended by itself
        if seen and now(view) != seen:
            return None
        hang_up(view)
        kittymux_ending.end([snap], time.monotonic())
        return not P.alive(view["pid"], view["start"])
    finally:
        if held is not None:
            held.close()


def forget(view: dict, env=None) -> None:
    try:
        os.unlink(os.path.join(folder(env), view["id"]))
    except OSError:
        pass


def hang_up(view: dict) -> None:
    """It is closed for good: say so to its program, as a terminal that goes away does."""
    import signal
    import kittymux_procs as P
    forget(view)
    p = P.read(view["pid"])
    if p is not None and p.start == view["start"]:
        P.send(p, signal.SIGHUP)
        P.send(p, signal.SIGCONT)


# ── inside kitty ──────────────────────────────────────────────────────────────
def enabled() -> bool:
    import kittymux_switches
    return os.environ.get("KITTYMUX_PANEL") != "1" and kittymux_switches.enabled("rex-persist")


def asks(cmd) -> bool:
    """Is this our question whether to resume an agent, or our note why it is not started, exactly as we write them?"""
    import kittymux_resume
    return len(cmd) == 4 and list(cmd[:2]) == [CLI, "resume-prompt"] and (cmd[2] == "--note" or cmd[2] == "--info" and kittymux_resume.parse_info(cmd[3]) is not None)


def _plan(args: dict, default: list[str]) -> tuple[list[str] | None, str, bool] | None:
    """(the agent's command, or None for the shell; the terminal it was before; whether to open only that) for a `Tab.new_window` call that
    Rex can keep, else None."""
    if (args.get("overlay_for") is not None or args.get("overlay_behind") or args.get("stdin") or args.get("dock") or args.get("hold")
            or args.get("hold_after_ssh") or args.get("pass_fds") or args.get("remote_control_fd", -1) != -1 or args.get("is_clone_launch")
            or args.get("remote_control_passwords")):
        return None                                  # a card, a pager, a pipe, a pane that answers for itself
    env, cmd = args.get("env") or {}, args.get("cmd")
    picked, old = str(env.get(SHOW) or ""), str(env.get(WAS) or "")
    only = bool(_WAS.fullmatch(picked))
    if old == NO or not (only or enabled()):         # off is off, whatever a saved layout says
        return None
    old = picked if only else old if _WAS.fullmatch(old) else ""
    if cmd is not None and list(cmd) == default:
        cmd = None
    if cmd is not None:
        import kittymux_agents
        if not asks(cmd) and not kittymux_agents.agent_in(cmd, strict=True):
            return None
        cmd = list(cmd)
    if lacking() and not (old and server() and not client()):      # with one, the client opens an ordinary pane and says what ended
        return None
    return cmd, old, only


def _shell(default: list[str], env: dict) -> tuple[list[str], dict]:
    """The shell as kitty starts it, with its shell integration: (command, what that adds to the environment)."""
    from kitty.child import default_env
    from kitty.fast_data_types import get_options
    from kitty.shell_integration import modify_shell_environ
    before = {**default_env(), **env}
    after, argv = dict(before), list(default)
    modify_shell_environ(get_options(), after, argv)
    return argv, {k: v for k, v in after.items() if before.get(k) != v}


def _new_window(original):
    import inspect
    signature = inspect.signature(original)

    def new_window(tab, *args, **kwargs):
        plan = None
        try:
            bound = signature.bind(tab, *args, **kwargs)
            bound.apply_defaults()
            call = dict(bound.arguments)
            call.pop(next(iter(signature.parameters)))
            from kitty.fast_data_types import get_options
            from kitty.utils import resolved_shell
            if call.get("cmd") is None and not call.get("use_shell") and getattr(tab.args, "args", None):
                call["cmd"] = list(tab.args.args)
            default = list(resolved_shell(get_options()))
            plan = _plan(call, default)
            if not {WAS, SHOW}.isdisjoint(call.get("env") or {}):
                call["env"] = {k: v for k, v in call["env"].items() if k not in (WAS, SHOW)}
                args, kwargs = (), call
            if plan:
                command, old, only = plan
                env, run = dict(call.get("env") or {}), command
                startup = call.get("startup_command_via_shell_integration")
                if startup:
                    from kitty.shell_integration import join
                    env["KITTY_SI_RUN_COMMAND_AT_STARTUP"] = startup if isinstance(startup, str) else join(default[0], startup)
                if command is None:
                    run, more = _shell(default, env)
                    env.update(more)
                run = [CLIENT, CLI, "rex", "keep", "-S", server(), *(["--was", old] if old else []), *(["--only"] if only else []), *(["--shell"] if command is None else []), "--", *run]
                args, kwargs = (), {**call, "use_shell": False, "cmd": run, "env": env, "startup_command_via_shell_integration": ()}
        except Exception:
            _log()
            plan = None
        window = original(tab, *args, **kwargs)
        if plan:
            try:
                _dress(window, plan[0], default, call.get("env"))
                window.child._kirx_was = plan[1]
            except Exception:
                _log()
        return window
    return new_window


def _dress(window, command: list[str] | None, default: list[str], env: dict | None) -> None:
    """The pane is what runs in it, not the viewer: for its name, its saved line, and everything that asks its child."""
    child, shell = window.child, command or default
    child.argv, child._kirx_keeps = list(shell), True
    child.__class__ = Kept()
    spec = window.creation_spec
    if spec is not None:
        window.creation_spec = spec._replace(cmd=command, use_shell=command is None, env=tuple(env.items()) if env else None)
    name = os.path.basename(shell[0])
    if window.child_title == window.default_title:
        window.child_title = name
    window.default_title = name


def adopt(window) -> bool:
    """The viewer in this pane said what it shows (the variable VAR). Its own file says whether that is true."""
    child = window.child
    match = _WAS.fullmatch(str((getattr(window, "user_vars", None) or {}).get(VAR) or ""))
    view = read(os.path.join(folder(), match[1])) if match else None
    if view is None or view["viewer"] != child.pid:                          # only who has the file open shows it
        return False
    was, child._kirx_kept = getattr(child, "_kirx_kept", None), view
    child.__class__ = Kept()
    if was and was["id"] != view["id"]:                                      # Rex started again: the saved layout names the old one until it is saved
        import kittymux_timers
        kittymux_timers.add(__name__, "moved", .1, False)
    return True


def moved(_timer=None) -> None:
    import kittymux_scan
    kittymux_scan.scan_all()


def of(window) -> dict | None:
    """What a pane keeps: its view, or None for an ordinary pane."""
    child = getattr(window, "child", None)
    view = getattr(child, "_kirx_kept", None)
    if view is not None and not _viewing(child):
        return None                                                          # Rex went away, and an ordinary shell took the pane over
    if view is None and getattr(child, "_kirx_keeps", False):                # it has not said so yet
        view = next((v for v in views() if v["viewer"] == child.pid), None)
    return view


def here() -> dict:
    """{window: the terminal it shows} in this kitty. They change under the same windows when Rex starts again, and a saved layout names them."""
    try:
        from kitty.fast_data_types import get_boss
        return {str(w.id): v["id"] for w in list(getattr(get_boss(), "window_id_map", {}).values()) if (v := of(w)) is not None}
    except Exception:
        return {}


def _viewing(child) -> bool:
    """Is the pane's own process still the viewer? Without Rex it becomes the shell or the agent itself."""
    import kittymux_procs as P
    p = P.read(child.pid) if getattr(child, "pid", None) else None
    return p is not None and p.name == os.path.basename(CLIENT)[:15]


def _program(child):
    """The first program of a kept pane as it is now, or None: an ordinary pane, or one that is only opening."""
    view = getattr(child, "_kirx_kept", None)
    if view is None or not _viewing(child):                                  # as in `of`: an ordinary shell took the pane over
        return None
    import kittymux_procs as P
    p = P.read(view["pid"])
    return p if p is not None and p.start == view["start"] else None


def front(child) -> int:
    """The process group in the foreground of a pane, as `os.tcgetpgrp`: in Rex for a kept pane, -1 while that has none to show."""
    p = _program(child)
    if p is not None:
        return p.fg
    return -1 if getattr(child, "_kirx_keeps", False) and _viewing(child) else os.tcgetpgrp(child.child_fd)


def root(child) -> int | None:
    """The pane's first program."""
    p = _program(child)
    return p.pid if p is not None else getattr(child, "pid", None)


_KEPT = None


def Kept():
    """kitty's Child that answers for the program in Rex. Made once per load of this module, in kitty only."""
    global _KEPT
    if _KEPT is not None:
        return _KEPT
    from kitty import child as K

    class KeptChild(K.Child):
        @property
        def root_pid(self):
            return root(self)

        def get_pid_for_cwd(self, oldest=False):
            try:
                group = K.processes_in_group(front(self))
                if group:
                    return min(group) if oldest else max(group)
            except Exception:
                pass
            return root(self)

        @property
        def pid_for_cwd(self):
            return self.get_pid_for_cwd()

        @property
        def foreground_processes(self):
            try:
                group = front(self)
                if group < 0:                                                # only opening: what it was asked to run
                    return [{"pid": self.pid, "cmdline": list(self.argv), "cwd": self.cwd}]
                return [self.process_desc(pid) for pid in K.processes_in_group(group)]
            except Exception:
                return []

        @property
        def background_processes(self):
            p = _program(self)
            if p is None:
                return super().background_processes
            try:
                groups = K.process_group_map()
                return [self.process_desc(pid) for group, pids in groups.items() if group != p.fg and K.session_id(pids) == p.sid for pid in pids]
            except Exception:
                return []

        @property
        def cmdline(self):
            return self._asked(K.cmdline_of_pid) or list(self.argv)

        @property
        def environ(self):
            return self._asked(K.environ_of_process) or dict(self.final_env)

        @property
        def current_cwd(self):
            return self._asked(K.cwd_of_process) or None

        def _asked(self, what):
            pid = root(self) if _program(self) is not None or not _viewing(self) else None      # None: only opening, and the viewer is not the answer
            try:
                return what(pid) if pid else None
            except Exception:
                return None

        def get_memory_used_by_child(self):
            p = _program(self)
            if p is None:
                return super().get_memory_used_by_child()
            return K.memory_used_by_process_tree_rooted_at(p.pid, True)        # its control group is the whole server's
    _KEPT = KeptChild
    return KeptChild


def saving(path: str) -> bool:
    """Is this kirX's own folder of saved layouts?"""
    import kittymux_switches
    return bool(path) and (os.path.abspath(path) + "/").startswith(os.path.join(os.path.abspath(kittymux_switches.state_dir()), "sessions") + "/")


def _as_launch_command(original):
    """What a saved layout says about a pane. kitty writes the variables it was started with into it, and the last command line: neither
    belongs in a file of ours. And a kept pane says which terminal it shows, and what runs there now."""
    def as_launch_command(window, ser_opts, *args, **kwargs):
        line = original(window, ser_opts, *args, **kwargs)
        view, ours = of(window), saving(getattr(ser_opts, "base_dir", "") or "")
        child = getattr(window, "child", None)
        meant = view is None and getattr(child, "_kirx_keeps", False)        # only opening, or Rex did not come
        if not line or not (ours or view is not None):
            return line
        from kittymux_resume import _command_start
        at = _command_start(line)                                            # a word like `--env=` after this is the program's own
        line, command = [t for t in line[:at] if not t.startswith((f"--var={VAR}=", "--env="))], line[at:]
        _startup(line, window, view is not None or meant)
        if (view is not None or meant) and ours:
            spec = window.creation_spec
            cmd = list(spec.cmd or ()) if spec else []
            now = agent(view) if view and _started(view) else cmd            # until it runs: what it was asked to run
            if "resume-prompt" in now:
                command = _safe_ask(cmd, window) if asks(cmd) else []        # the question is still open
            else:
                command = safe(now, window) if now else []
            before = was(view) if view else getattr(child, "_kirx_was", "") if _viewing(child) else ""
            if before:                                                       # kitty reads its own note about the pane only as the first word
                line.insert(1 + (len(line) > 1 and not line[1].startswith("-")), f"--env={WAS}={before}")
        return line + command
    return as_launch_command


def _startup(line: list[str], window, kept: bool) -> None:
    """kitty's note of what ran in the shell, which may begin with `TOKEN=… `: an agent by its process, and that line only without one."""
    import json
    import kittymux_agents
    import kittymux_procs as P
    from kittymux_resume import UNSERIALIZE
    at = next((i for i, t in enumerate(line) if t.startswith(UNSERIALIZE)), None)
    note = json.loads(line[at].removeprefix(UNSERIALIZE)) if at is not None else {}
    said = note.get("cmd_at_shell_startup")
    if not said:
        return
    now = P.command(front(window.child))
    said = said if isinstance(said, list) else [str(said)]
    if now and kittymux_agents.agent_in(now, strict=True):
        note["cmd_at_shell_startup"] = safe(now, window) if kept else now
    elif kept or any("=" in t for t in said[:1]) or os.path.basename(said[0]) in ("env", "export"):
        del note["cmd_at_shell_startup"]
    line[at] = UNSERIALIZE + json.dumps(note)


def act(boss, action: dict) -> None:
    """The card's "kept-": end one that runs without a window, which is asked about first, and again when something else runs there by the
    time of the answer. And the card's own question, answered."""
    if action.get("op") in ("kept-on", "kept-off"):
        import kittymux_switches
        kittymux_switches.set_switch(kittymux_switches.state_dir(), "rex-persist", action["op"] == "kept-on")
        return
    same = lambda v: v["alive"] and (v["pid"], v["start"]) == (action.get("pid"), action.get("start"))          # noqa: E731
    ident = str(action.get("block")).rsplit(":", 1)[-1]
    view = read(os.path.join(folder(), ident)) if _ID.fullmatch(ident) and folder() else None
    if view is None or not same(view):                                       # no file of it: only then a look at every process, on kitty's own time
        view = next((v for v in alone(theirs={action.get("block"): ("", "")}) if same(v)), None)
    if view is None or view["shown"]:
        return
    seen = now(view)

    def end(ok, *_):
        if ok:
            boss.run_background_process([CLI, "left", "end", str(view["pid"]), "--seen", seen], notify_on_death=ended)

    def ended(status, _error):                                               # kitty hands on what waitpid says
        if status == CHANGED << 8:
            act(boss, action)
    from kittymux_ask import Ask
    name, jobs = said(seen)
    title, line = f"End {name}?", f"It is still running.\nIn the background: {among(jobs)}.\nAll of it will be lost." if jobs else "It is still running.\nIt will be lost."
    boss.confirm(Ask(f"{title} {line}", title, line, "End"), end, window=boss.active_window, title=title, confirm_on_accept=False)


def install() -> None:
    """Called at each load of the bar: before kitty makes its first pane, and again with new code at a reload."""
    if not LINUX:
        return
    from kitty.fast_data_types import get_boss
    from kitty.tabs import Tab
    from kitty.window import Window
    from kittymux_barsize import _hook
    _hook(Tab, "new_window", _new_window)
    if hasattr(Window, "as_launch_command"):
        _hook(Window, "as_launch_command", _as_launch_command)
    boss = get_boss()
    for window in list(getattr(boss, "window_id_map", {}).values()) if boss is not None else ():
        if of(window) is not None or VAR in (getattr(window, "user_vars", None) or {}):
            adopt(window)


def _log() -> None:
    import traceback
    sys.stderr.write("kirx keep: " + traceback.format_exc())
