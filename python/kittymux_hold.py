"""One hold on sleep for this kitty, taken from logind and gone with kitty.

`systemd-inhibit` keeps the lock for as long as its command runs. The command is a `cat` on a pipe whose other end only this
kitty has: closing the pipe ends it, and so does kitty dying, even by SIGKILL. No system setting is written. The command says
one line once logind has granted the lock, so `held()` is what logind did and never what was asked for.

Never blocks: it starts the process, reads the pipe without waiting, and the scanner reaps it.
"""
import os
import subprocess
import sys
import types

_RT = sys.modules.setdefault("_kittymux_hold_rt", types.SimpleNamespace())
for _name, _value in (("proc", None), ("what", ""), ("held", False), ("failed", 0.0)):
    if not hasattr(_RT, _name):          # an older version's state survives a reload, without the fields it did not know
        setattr(_RT, _name, _value)
IDLE, LID = "idle", "idle:handle-lid-switch"
WHY = "Agents are working"
RETRY_S = 60.0            # a computer that refused is asked again after this long, not twice a second


def take(what: str, now: float) -> None:
    """Hold `what` (IDLE or LID). Asking again for the same changes nothing."""
    if _RT.proc is not None and _RT.what == what:
        return
    if _RT.failed and now - _RT.failed < RETRY_S:
        return
    release()
    try:
        _RT.proc = subprocess.Popen(
            ["systemd-inhibit", f"--what={what}", "--mode=block", "--who=kirX", f"--why={WHY}",
             "sh", "-c", "echo held; exec cat >/dev/null"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd="/", start_new_session=True)
        os.set_blocking(_RT.proc.stdout.fileno(), False)
        _RT.what = what
    except OSError:
        _RT.failed = now


def held(now: float) -> bool:
    """Is the lock ours at this moment?"""
    if _RT.proc is None:
        return False
    try:
        said = os.read(_RT.proc.stdout.fileno(), 64)
    except BlockingIOError:
        said = None                       # nothing new: still asking, or still held
    except OSError:
        said = b""
    if said:
        _RT.held, _RT.failed = True, 0.0
    if said == b"" or _RT.proc.poll() is not None:        # refused, or somebody ended it
        release()
        _RT.failed = now
    return _RT.held


def asked(now: float) -> bool:
    """Is the lock ours, or is logind still thinking about it?"""
    held(now)
    return _RT.proc is not None


def release() -> None:
    proc, _RT.proc, _RT.held, _RT.what = _RT.proc, None, False, ""
    if proc is None:
        return
    for end in (proc.stdin, proc.stdout):
        try:
            end.close()
        except OSError:
            pass
    try:
        proc.terminate()
    except OSError:
        pass
    import kittymux_scan
    kittymux_scan.track_child(proc)       # reaped on a later tick
