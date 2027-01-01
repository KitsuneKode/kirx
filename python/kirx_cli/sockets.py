import json
import os
import shutil
import stat
import subprocess
import sys
import time

import kittymux_diag
import kittymux_layout
import kittymux_switches
import kittymux_wmfocus

from .common import STATE


def _run(cmd: list[str], timeout: float = 3.0) -> tuple[int, str]:
    try:
        inherited = {}
        if "--to" in cmd and cmd.index("--to") + 1 < len(cmd):
            import kittymux_sockets
            fd = kittymux_sockets.socket_fd(cmd[cmd.index("--to") + 1])
            if fd is not None:
                inherited["pass_fds"] = (fd,)
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **inherited)
        return p.returncode, p.stdout
    except Exception:
        return 1, ""


def _socket_dirs() -> list[str]:
    override = os.environ.get("KITTYMUX_SOCKET_DIRS")             # ':'-separated: confine discovery (tests, or a setup that keeps its sockets elsewhere)
    if override:
        return [d for d in override.split(":") if d and os.path.isdir(d)]
    dirs = ["/tmp"]
    rt = os.environ.get("XDG_RUNTIME_DIR")
    if rt and os.path.isdir(rt):
        dirs.insert(0, rt)                     # the private place first
    return dirs


def _sockets() -> list[str]:
    """Kitty sockets we may trust: real sockets owned by us, in /tmp or $XDG_RUNTIME_DIR."""
    import glob
    import kittymux_sockets
    # a kitty that exited can leave its socket file behind: it is not a kitty (doctor warned about it, upgrade tried to reload it)
    socks = [s for d in _socket_dirs() for s in glob.glob(os.path.join(d, "mykitty-*"))
             if _owned_socket(s) and kittymux_sockets.pid_alive(os.path.basename(s))]
    env = os.environ.get("KITTY_LISTEN_ON", "")
    ok_env = [env] if env.startswith("unix:") and _owned_socket(env[5:]) else []
    every = list(dict.fromkeys(ok_env + [f"unix:{s}" for s in socks]))
    by_path = {e: e[5:] for e in every}                                       # a socket and its /tmp compatibility link are ONE kitty: list it once
    kept = kittymux_sockets.dedupe(list(by_path.values()))
    return [e for e in every if by_path[e] in kept]


def _owned_socket(path: str) -> bool:
    """A kitty socket we may trust: a real socket owned by us (anyone can create files
    in /tmp — never send window contents to a socket someone else planted)."""
    try:
        st = os.stat(path)
    except OSError:
        return False
    return stat.S_ISSOCK(st.st_mode) and st.st_uid == os.getuid()


def _own_kitty_socket() -> str | None:
    """The kitty this process was started FROM (kitty spawns key-bound commands, so its pid names the socket even when the environment is stale; then the environment hints),
    or None when we were not started inside a kitty at all (a window-manager bind, a plain terminal)."""
    import kittymux_sockets
    return kittymux_sockets.own(_socket_dirs(), _owned_socket)


def _no_socket(cmd: str) -> int:
    """Say there is no kitty to talk to, in the one wording, and leave a line for a command that had no terminal (a key-bound one). Exit code 1."""
    print(kittymux_diag.no_socket_message(cmd, _socket_dirs()), file=sys.stderr)
    if not sys.stderr.isatty():
        kittymux_diag.log_failure(kittymux_layout.state_dir(), cmd, "no kitty socket")
    return 1


def _target_socket() -> str | None:
    """The kitty instance this command was launched from.

    Order matters: an explicit KITTYMUX_TARGET; then the kitty we were started from; finally the newest socket we own."""
    import kittymux_sockets
    sock, how = kittymux_sockets.target_how(_own_kitty_socket, _socket_dirs(), _owned_socket)
    if how == "newest":
        _note_guess(sock, "the newest one")
    return sock


def _note_guess(sock: str | None, which: str) -> None:
    """When a command had to GUESS its kitty (it was not started inside one), say which, so "it did that in the wrong window" is not a mystery. Only for a person at a
    terminal: a key-bound command has nowhere to print and a script would only see noise."""
    try:
        if sock and sys.stderr.isatty():
            pid = _socket_pid(sock)
            print(f"kirX: acting on {'kitty ' + str(pid) if pid else 'a kitty'} ({which}: this command was not started inside a kitty)", file=sys.stderr)
    except Exception:
        pass


def _socket_pid(sock: str) -> int | None:
    tail = sock.rsplit("-", 1)[-1]
    return int(tail) if tail.isdigit() else None


def _notify(msg: str) -> None:
    if not kittymux_switches.enabled("notify", STATE):
        return                                     # same off-switch as the agent notifications
    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-a", "kittymux", "-t", "1400", "--", "tab bar", msg],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


_LS_MEMO: dict = {}


def _ls(sock: str, *, fresh: bool = False) -> list | None:
    """`kitty @ ls` of one socket (~22 ms), remembered for 2 s: one picker run asks the same question for focus, rows and the working directory.
    `fresh` is for a read that follows a focus change: the memo would still name the previous OS window."""
    if not fresh:
        hit = _LS_MEMO.get(sock)
        if hit and time.monotonic() - hit[0] < 2.0:
            return hit[1]
    rc, out = _run(["kitty", "@", "--to", sock, "ls"], 6)
    data = None
    if rc == 0:
        try:
            parsed = json.loads(out)
            data = parsed if isinstance(parsed, list) else None
        except ValueError:
            data = None
    _LS_MEMO[sock] = (time.monotonic(), data)
    return data


def _focused_socket() -> str | None:
    """Which kitty a launcher acts on. An explicit KITTYMUX_TARGET, else the kitty this command was started FROM (a key inside kitty must act on that kitty, never on whichever one
    happens to have focus — a second kitty, a scratch instance or a test rig must not be hijacked), else — started from outside every kitty, e.g. a window-manager bind — the one
    that has the keyboard focus right now, else the newest."""
    explicit = os.environ.get("KITTYMUX_TARGET", "")
    if explicit:
        return explicit if explicit.startswith("unix:") and _owned_socket(explicit[5:]) else None
    own = _own_kitty_socket()
    if own:
        return own
    for sock in _sockets():
        data = _ls(sock)
        if data and any(o.get("is_focused") for o in data):
            _note_guess(sock, "the one with the keyboard focus")
            return sock
    return _target_socket()


def _focus_wm(pid, sock: str | None = None) -> None:
    """Bring the kitty at `sock` to the front: its active window's OS window, not just any window of the pid (one kitty
    is often several OS windows on other workspaces)."""
    if not str(pid).isdigit() or not sock:
        return
    data = _ls(sock, fresh=True) or []
    osw = next((o for o in data if o.get("is_active")), None) or next((o for o in data if o.get("last_focused")), None)
    tab = next((t for t in (osw or {}).get("tabs", []) if t.get("is_active")), None)
    win = next((w for w in (tab or {}).get("windows", []) if w.get("is_active")), None)
    if win:
        kittymux_wmfocus.focus(sock, win["id"], pid, run=_wm_run)


def _wm_run(argv, **kw):
    """kittymux_wmfocus's runner, through _run (one place that runs things, and the one the tests stand in for)."""
    from types import SimpleNamespace
    rc, out = _run(argv, kw.get("timeout", 4))
    return SimpleNamespace(returncode=rc, stdout=out)


def _launch(sock: str, args: list[str]) -> bool:
    rc, _ = _run(["kitty", "@", "--to", sock, "launch", *args], 8)
    return rc == 0


def _launch_tab_before_scratch(sock: str, make) -> bool:
    """`make(before_scratch)` → launch args. A tab goes before the `!scratch` tab when there is one (so scratch stays last), else plain."""
    return _launch(sock, make(True)) or _launch(sock, make(False))


def _focus_cwd(sock: str | None) -> str:
    """Working directory of the focused window of that kitty (what `--cwd=current` will use), else ''."""
    for osw in (_ls(sock) or []) if sock else []:
        if osw.get("is_focused"):
            for tab in osw.get("tabs", []):
                if tab.get("is_active"):
                    for w in tab.get("windows", []):
                        if w.get("is_active") or w.get("is_focused"):
                            return w.get("cwd", "")
    return ""


def _inbox_socket(pid) -> str | None:
    for d in _socket_dirs():
        path = os.path.join(d, f"mykitty-{pid}")
        if _owned_socket(path):
            return f"unix:{path}"
    return None


def _nudge_bars() -> int:
    """Reload every running kitty once so a switch shows now (the bar reads the switches on each redraw).
    Returns how many kitties answered. The switches live in the shared state directory, so every kitty is the right audience."""
    done = 0
    for sock in _sockets():
        if _run(["kitty", "@", "--to", sock, "load-config"], 8)[0] == 0:
            done += 1
    return done


def _reloaded(n: int) -> str:
    return f"reloaded {n} kitt{'y' if n == 1 else 'ies'}" if n else "no running kitty found — the bar picks it up on its next redraw"
