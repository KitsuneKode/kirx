import json
import os
import shutil
import subprocess
import sys
import time

import kittymux_diag
import kittymux_layout
import kittymux_sockets
import kittymux_switches
import kittymux_wmfocus
from kittymux_sockets import directories as _socket_dirs, is_owned_socket as _owned_socket, socket_pid as _socket_pid

from .common import STATE


def _handles(sock: str) -> tuple:
    """What a program needs to inherit to reach kitty at `sock`: the descriptor, when kitty gave us one instead of a path."""
    fd = kittymux_sockets.socket_fd(sock)
    return () if fd is None else (fd,)


def _run(cmd: list[str], timeout: float = 3.0) -> tuple[int, str]:
    try:
        to = cmd[cmd.index("--to") + 1] if "--to" in cmd[:-1] else ""
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, pass_fds=_handles(to))
        return p.returncode, p.stdout
    except Exception:
        return 1, ""


def _sockets() -> list[str]:
    return kittymux_sockets.discover(_socket_dirs())


def _own_kitty_socket() -> str | None:
    """The kitty this process was started FROM (kitty spawns key-bound commands, so its pid names the socket even when the environment is stale; then the environment hints),
    or None when we were not started inside a kitty at all (a window-manager bind, a plain terminal)."""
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
    import kittymux_pick
    return kittymux_pick.focus_cwd(_ls(sock) if sock else [])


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
