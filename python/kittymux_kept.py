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
import struct
import sys
import time
import types

WAS = "KIRX_KEPT_WAS"                # in a saved layout: the terminal this pane showed, as <block>:<pid>:<start>
SESSION = "kirX"                     # the Rex session they are in
TICKS = os.sysconf("SC_CLK_TCK")
NO = "no"                            # in its place: this one pane stays an ordinary one
VAR = "kittymux_kept"                # the same, as a variable of the pane
LINUX = sys.platform.startswith("linux") and os.path.exists("/proc/self/stat")
ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
CLIENT = os.path.join(ROOT, "native", "target", "release", "kirx-rex-attach")
PACE = (2.0, 10.0)                   # the layout is saved this long after a change, this far apart: the next kitty opens it by itself
ALONE_S = 3 * 86400                  # an idle shell nobody has looked at for this long is ended
TEND_S = 3600
CLI = os.path.join(ROOT, "bin", "kittymux")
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
    if env.get("KIRX_REX_ATTACH") == "python" or not os.access(CLIENT, os.X_OK):
        return "kirX's native client is not built"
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


def read(path: str) -> dict | None:
    """One view file, or None when it is not one of ours. `shown`: a viewer has it open. `alive`: its program runs."""
    import fcntl
    import kittymux_procs as P
    try:
        with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), encoding="utf-8") as f:
            if os.fstat(f.fileno()).st_uid != os.getuid():
                return None
            lock = fcntl.fcntl(f, fcntl.F_GETLK, struct.pack("hhqqi4x", fcntl.F_RDLCK, 0, 0, 0, 0))
            rows = dict(line.split("=", 1) for line in f.read(8192).splitlines() if "=" in line)
            since = os.fstat(f.fileno()).st_mtime
        out = {"id": os.path.basename(path), "pid": int(rows["PID"]), "start": int(rows["START"]), "viewer": int(rows["VIEWER"]),
               "block": rows["BLOCK"], "session": rows["SESSION"], "server": rows["SERVER"], "kitty": int(rows.get("KITTY_PID") or 0),
               "env": {k: v for k, v in rows.items() if k.startswith("KITTY_")}, "since": since, "shown": struct.unpack("hhqqi4x", lock)[0] != fcntl.F_UNLCK}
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


def alone(env=None) -> list[dict]:
    """What runs without a window."""
    return [v for v in views(env) if v["alive"] and not v["shown"]]


def was(view: dict) -> str:
    return f"{view['id']}:{view['pid']}:{view['start']}"


def shown(env=None) -> set:
    """The ids of the terminals that some window shows, in any kitty."""
    return {v["id"] for v in views(env) if v["shown"]}


def of_block(block: str, env=None) -> dict | None:
    """The view of a Rex block when it is one of these and no window shows it."""
    ident = str(block).rsplit(":", 1)[-1]
    view = read(os.path.join(folder(env), ident)) if _ID.fullmatch(ident) and folder(env) else None
    return view if view and view["alive"] and not view["shown"] else None


def refresh(env) -> None:
    """A program outlives the pane it was started in, and its KITTY_ variables name that old pane. Point `env` at the one that shows it now.
    Only for a program of that terminal: a kitty started from one hands REX_BLOCK on to all its panes. lib/kept.sh does the same."""
    ident = env.get("REX_BLOCK", "").rsplit(":", 1)[-1]
    if not env.get("KITTY_PID") or not _ID.fullmatch(ident) or not folder(env):
        return
    view = read(os.path.join(folder(env), ident))
    if view and view["shown"] and (os.getsid(0) == view["pid"] or not os.path.exists(f"/proc/{env['KITTY_PID']}")):
        for name in ("KITTY_WINDOW_ID", "KITTY_PID", "KITTY_LISTEN_ON", "KITTY_PUBLIC_KEY"):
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


def agent(view: dict) -> list[str]:
    """What it was started as, or [] for a shell."""
    import kittymux_procs as P
    run = P.command(view["pid"])
    return run if run and os.path.basename(run[0]).lstrip("-") not in P.SHELLS else []


def idle(view: dict) -> bool:
    """A shell at its prompt with nothing behind it: no child at all, so no job, no agent, nothing stopped."""
    import kittymux_procs as P
    p, run = P.read(view["pid"]), P.command(view["pid"])
    return (p is not None and p.start == view["start"] and p.state == "S" and p.fg == p.pgrp and bool(run)
            and os.path.basename(run[0]).lstrip("-") in P.SHELLS and not P.children(p.pid))


def finish(view: dict) -> bool:
    """End one for good, with what it started, as closing its pane would (kittymux_ending). True when it is gone."""
    import kittymux_ending
    import kittymux_procs as P
    snap = P.snapshot(view["pid"], 0)
    hang_up(view)
    if snap is not None and snap["start"] == view["start"]:
        kittymux_ending.end([snap], time.monotonic())
    return not P.alive(view["pid"], view["start"])


def leftovers(env=None) -> list[tuple]:
    """(session, block, view) for each shell Rex put in place of a kept terminal when it started again: it begins with the server, holds
    nothing, nobody typed in it, and no pane has it. Rex does that for every terminal it had, and nobody would ever see them."""
    import kittymux_procs as P
    import kittymux_rexattach as RA
    out, ctrl, now = [], RA.RexControl(RA.Endpoint.parse(server(env))), time.time()
    try:
        ours = {v["id"] for v in views(env) if v["alive"] or v["shown"]}
        for s in ctrl.call("session.list", {}).get("sessions") or []:
            if s.get("label") != SESSION:
                continue
            ctrl.call("session.attach", {"session_id": s["session_id"]})
            for b in ctrl.call("session.list_blocks", {"session_id": s["session_id"]}).get("blocks") or []:
                target = {"session_id": s["session_id"], "block_id": b["block_id"]}
                if b.get("creator_name") != RA.TERMINAL_CREATOR or b["block_id"].rsplit(":", 1)[-1] in ours:
                    continue
                pid = (ctrl.call(f"{RA.TERMINAL_CREATOR}.process", {**target, "args": {}}).get("child") or {}).get("pid")
                p = P.read(pid) if type(pid) is int else None
                parent = P.read(p.ppid) if p is not None else None
                if parent is None or not idle({"pid": p.pid, "start": p.start}) or p.start - parent.start > 60 * TICKS:
                    continue
                read_last = os.stat(f"/proc/{p.pid}/fd/0").st_atime
                if read_last - (now - time.clock_gettime(time.CLOCK_BOOTTIME) + p.start / TICKS) < 15:
                    ctrl.call("block.close", target)
                    out.append(target)
    finally:
        ctrl.ws.close(graceful=True)
    return out


def tidy(now: float, env=None, limit: float = ALONE_S) -> list[dict]:
    """End the idle shells that had no window for `limit` seconds of a running computer, and drop the files of what is over.
    `now` is the monotonic clock, which neither a sleep nor a wrong date moves. Returns what was ended."""
    import fcntl
    import json
    path = os.path.join(os.path.dirname(folder(env)), "alone.json")
    try:
        ledger = os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "r+", encoding="utf-8")
    except OSError:
        return []
    with ledger:
        fcntl.flock(ledger, fcntl.LOCK_EX)
        try:
            since = {str(k): float(v) for k, v in json.load(ledger).items()}
        except (ValueError, TypeError, AttributeError):
            since = {}
        keep, ended = {}, []
        for v in views(env):
            if v["shown"]:
                continue
            if not v["alive"]:
                if os.path.exists(f"/proc/{v['kitty']}"):        # else the next kitty says what became of it
                    forget(v, env)
                continue
            if not idle(v):
                continue
            first = since.get(was(v), now)
            if now - first >= limit and finish(v):
                ended.append(v)
            else:
                keep[was(v)] = first
        ledger.seek(0)
        ledger.truncate()
        json.dump(keep, ledger)
    try:
        ended += leftovers(env) if not lacking(env) else []
    except Exception:                                            # Rex said no, or went away: the next hour will do
        pass
    return ended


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


def _plan(args: dict, default: list[str]) -> tuple[list[str] | None, str] | None:
    """(the agent's command, or None for the shell; the terminal it was before) for a `Tab.new_window` call that Rex can keep, else None."""
    if (args.get("overlay_for") is not None or args.get("overlay_behind") or args.get("stdin") or args.get("dock") or args.get("hold")
            or args.get("hold_after_ssh") or args.get("pass_fds") or args.get("remote_control_fd", -1) != -1 or args.get("is_clone_launch")
            or args.get("remote_control_passwords")):
        return None                                  # a card, a pager, a pipe, a pane that answers for itself
    cmd = args.get("cmd")
    if cmd is not None and list(cmd) == default:
        cmd = None
    if cmd is not None:
        import kittymux_agents
        if "resume-prompt" not in cmd[:4] and not kittymux_agents.agent_in(cmd):
            return None
        cmd = list(cmd)
    old = (args.get("env") or {}).get(WAS, "")
    old = old if old == NO or _WAS.fullmatch(old) else ""
    if old == NO or not (old or enabled()):
        return None
    if lacking() and not (old and server() and os.access(CLIENT, os.X_OK)):      # with one, the client opens an ordinary pane and says what ended
        return None
    return cmd, old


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
            if (call.get("env") or {}).get(WAS) is not None:
                call["env"] = {k: v for k, v in call["env"].items() if k != WAS}
                args, kwargs = (), call
            if plan:
                command, old = plan
                env, run = dict(call.get("env") or {}), command
                startup = call.get("startup_command_via_shell_integration")
                if startup:
                    from kitty.shell_integration import join
                    env["KITTY_SI_RUN_COMMAND_AT_STARTUP"] = startup if isinstance(startup, str) else join(default[0], startup)
                if command is None:
                    run, more = _shell(default, env)
                    env.update(more)
                run = [CLIENT, CLI, "rex", "keep", "-S", server(), *(["--was", old] if old else []), *(["--shell"] if command is None else []), "--", *run]
                args, kwargs = (), {**call, "use_shell": False, "cmd": run, "env": env, "startup_command_via_shell_integration": ()}
        except Exception:
            _log()
            plan = None
        window = original(tab, *args, **kwargs)
        if plan:
            try:
                _dress(window, plan[0], default, call.get("env"))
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
    if view is None or view["viewer"] != child.pid:
        return False
    child._kirx_kept = view
    child.__class__ = Kept()
    return True


def of(window) -> dict | None:
    """What a pane keeps: its view, or None for an ordinary pane."""
    child = getattr(window, "child", None)
    view = getattr(child, "_kirx_kept", None)
    if view is not None and not _viewing(child):
        return None                                                          # Rex went away, and an ordinary shell took the pane over
    if view is None and getattr(child, "_kirx_keeps", False):                # it has not said so yet
        view = next((v for v in views() if v["viewer"] == child.pid), None)
    return view


def any_here() -> bool:
    """Does this kitty show a kept pane?"""
    try:
        from kitty.fast_data_types import get_boss
        return any(of(w) is not None for w in list(getattr(get_boss(), "window_id_map", {}).values()))
    except Exception:
        return False


def _viewing(child) -> bool:
    """Is the pane's own process still the viewer? Without Rex it becomes the shell or the agent itself."""
    import kittymux_procs as P
    p = P.read(child.pid) if getattr(child, "pid", None) else None
    return p is not None and p.name == os.path.basename(CLIENT)[:15]


def _program(child):
    """The first program of a kept pane as it is now, or None: an ordinary pane, or one that is only opening."""
    view = getattr(child, "_kirx_kept", None)
    if view is None:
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
                return [self.process_desc(pid) for pid in K.processes_in_group(front(self))]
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


def _as_launch_command(original):
    def as_launch_command(window, *args, **kwargs):
        line = original(window, *args, **kwargs)
        view = of(window)
        if line and view is not None:
            line = [t for t in line if not t.startswith((f"--var={VAR}=", f"--env={WAS}="))]
            # kitty reads its own note about the pane only as the first word
            line.insert(1 + (len(line) > 1 and not line[1].startswith("-")), f"--env={WAS}={was(view)}")
            spec = window.creation_spec
            if not (spec and spec.cmd):                          # opened again as it was: the line must say what it is
                line += agent(view)
        return line
    return as_launch_command


def act(boss, action: dict) -> None:
    """The card's "kept-end": end what runs without a window. Anything but an idle shell is asked about first."""
    view = next((v for v in alone() if v["pid"] == action.get("pid") and v["start"] == action.get("start")), None)
    if view is None:
        return

    def end(ok, *_):
        if ok:
            boss.run_background_process([CLI, "left", "end", str(view["pid"])])
    if idle(view):
        end(True)
        return
    from kittymux_ask import Ask, program
    title, line = f"End {program(command(view))}?", "It is still running.\nIt will be lost."
    boss.confirm(Ask(f"{title} {line}", title, line, "End"), end, window=boss.active_window, title=title, confirm_on_accept=False)


_RT = sys.modules.setdefault("_kittymux_kept_rt", types.SimpleNamespace(due=0.0))


def tend(now: float) -> None:
    """A minute after the start and then once an hour: a helper ends what nobody came back to."""
    try:
        _RT.due = _RT.due or now + 60
        if now >= _RT.due:
            _RT.due = now + TEND_S
            if os.path.isdir(folder()) and server():
                import subprocess
                import kittymux_scan
                kittymux_scan.track_child(subprocess.Popen([CLI, "left", "tidy"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                           stderr=subprocess.DEVNULL, start_new_session=True))
    except Exception:
        _log()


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
