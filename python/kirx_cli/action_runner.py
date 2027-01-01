"""Run a reviewed copy of an action, here or as a visible kitty child, and never let it outlive that.

`execute` forks a keeper. It starts the program in a session of its own, reads its output and holds one end of a pipe whose other end only
the runner has. However the runner goes (closed, hung up, ended or killed), the pipe closes and the keeper ends the program with everything
it started, also what detached itself: on Linux orphans come back to the keeper, which is their subreaper. Were the keeper itself killed,
the program gets the kernel's parent-death signal and the runner ends the rest. A program that ends by itself is left to have left
something running, a browser it opened for instance."""
import base64
import codecs
from contextlib import contextmanager
import ctypes
import fcntl
import json
import os
from pathlib import Path
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import time

QUIET_S = 30                      # a quiet action has no window to close, so it gets a limit
GRACE_S = 1.0                     # between asking the program to stop and ending it
TAIL = 8192
STOPPED = 130
# What reaches this kitty. Handed over only when the action asks for it and the card says so.
CONTROL = ("KITTY_LISTEN_ON", "KITTY_WINDOW_ID", "KITTY_PID", "KITTY_PUBLIC_KEY", "KITTY_RC_PASSWORD", "KITTYMUX_TARGET", "KITTYMUX_TARGET_PID")
_SUBREAPER, _DEATH_SIGNAL = 36, 1             # prctl


def clean(line):
    return "".join(c for c in line if c.isprintable())


def environment(env, sock="", wid=""):
    """The program's environment: without a way into kitty, or with `sock` and its own pane."""
    env = {k: v for k, v in env.items() if k not in CONTROL}
    return dict(env, KITTY_LISTEN_ON=sock, KITTY_WINDOW_ID=str(wid)) if sock else env


# ── the folder it runs in ─────────────────────────────────────────────────────
@contextmanager
def locked(state):
    """One writer at a time, across processes."""
    os.makedirs(state, mode=0o700, exist_ok=True)
    fd = os.open(os.path.join(state, "actions.lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def unpack(files, folder):
    folder.mkdir(mode=0o700)
    for name, (mode, data) in files.items():
        path = folder / name
        if data is None:
            path.mkdir()
        else:
            path.write_bytes(data)
            path.chmod(mode & 0o777)


@contextmanager
def workspace(state, files):
    """A private folder for one run. Its lock is held as long as the runner or the keeper lives, so `sweep` sees what was left behind."""
    with locked(state):
        sweep(state)
        folder = Path(tempfile.mkdtemp(dir=state, prefix="run-"))
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        unpack(files, folder / "files")
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        os.close(fd)


def sweep(state):
    """Remove the run folders nobody holds. Call it inside `locked`."""
    for path in Path(state).glob("run-*"):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            continue
        try:
            if os.fstat(fd).st_uid == os.getuid():
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass                                 # still running
        finally:
            os.close(fd)


# ── the program's life ────────────────────────────────────────────────────────
def _prctl(option, value):
    try:
        return ctypes.CDLL(None, use_errno=True).prctl(option, value, 0, 0, 0) == 0
    except (AttributeError, OSError):
        return False                             # not Linux


def _below(root):
    """Every live process under `root`, or None where /proc does not say."""
    parents = {}
    try:
        names = os.listdir("/proc")
    except OSError:
        return None
    for name in names:
        if name.isdigit():
            try:
                with open(f"/proc/{name}/stat", "rb") as f:
                    state, parent = f.read().rpartition(b")")[2].split()[:2]
            except (OSError, ValueError):
                continue
            if state not in (b"Z", b"X"):
                parents[int(name)] = int(parent)
    if os.getpid() not in parents:
        return None
    found, edge = set(), {root}
    while edge:
        edge = {pid for pid, parent in parents.items() if parent in edge} - found
        found |= edge
    return found


def _end(spare=(), group=None):
    """Ask everything under this process to stop, and end what is left after GRACE_S."""
    until, sent, sig = time.monotonic() + GRACE_S, set(), signal.SIGTERM
    while time.monotonic() < until + 5:
        if sig == signal.SIGTERM and time.monotonic() >= until:
            sent, sig = set(), signal.SIGKILL
        below = _below(os.getpid())
        if below is None:
            below = {-group} if group and _alive(-group) else set()
        below -= set(spare)
        if not below:
            return
        for pid in below - sent:
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        sent |= below
        time.sleep(.01)


def _alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _last(tail):
    line = tail.rstrip(b"\r\n").rsplit(b"\n", 1)[-1]
    return clean(line.decode(errors="replace"))[-240:]


def _keep(folder, argv, context, visible, timeout, env, alive):
    """The keeper: (exit code, last line) of the program."""
    os.setsid()
    for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: None)      # the pipe says when to stop; a handler, unlike "ignore", is not passed on to the program
    _prctl(_SUBREAPER, 1)
    me = os.getpid()

    def bound():
        _prctl(_DEATH_SIGNAL, signal.SIGKILL)
        if os.getppid() != me:
            os._exit(1)

    with tempfile.TemporaryFile(dir=folder) if not hasattr(os, "memfd_create") else os.fdopen(os.memfd_create("action"), "w+b") as src:
        # A file for stdin avoids a deadlock when the action writes before it reads a large screen. It never has a name.
        src.write(json.dumps(context).encode() + b"\n")
        src.seek(0)
        try:
            proc = subprocess.Popen(argv, cwd=folder / "files", env=env, stdin=src, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, start_new_session=True, preexec_fn=bound)
        except (OSError, subprocess.SubprocessError) as e:
            return 126, clean(str(e))
    end = None if timeout is None else time.monotonic() + timeout
    out, tail, decoder = proc.stdout.fileno(), b"", codecs.getincrementaldecoder("utf8")(errors="replace")
    os.set_blocking(out, False)

    def read():
        """Take what is there. False when there is no more."""
        nonlocal tail
        try:
            block = os.read(out, 16384)
        except BlockingIOError:
            return False
        tail = (tail + block)[-TAIL:]
        if visible and block:
            # Keep line breaks, never replay terminal commands.
            text = "".join(c for c in decoder.decode(block) if c.isprintable() or c in "\n\t")
            try:
                sys.stdout.write(text)
                sys.stdout.flush()
            except OSError:
                pass                             # its window is closing
        return bool(block)

    gone = os.pidfd_open(proc.pid) if hasattr(os, "pidfd_open") else None
    with proc.stdout, selectors.DefaultSelector() as events:
        events.register(alive, selectors.EVENT_READ, "alive")
        events.register(out, selectors.EVENT_READ, "out")
        if gone is not None:
            events.register(gone, selectors.EVENT_READ, "gone")
        while proc.poll() is None:
            left = None if end is None else end - time.monotonic()
            if left is not None and left <= 0:
                _end(group=proc.pid)
                return 124, "Timed out"
            wait = left if gone is not None else min(.05, .05 if left is None else left)
            for key, _ in events.select(wait):
                if key.data == "alive":
                    _end(group=proc.pid)
                    return STOPPED, "Stopped"
                if key.data == "out" and not read():
                    events.unregister(out)       # it closed its output and runs on
        # What it started may still hold the output. The program is done, so take what it said and do not wait for them.
        for _ in range(64):
            if not read():
                break
    code = proc.returncode
    return code if code >= 0 else 128 - code, _last(tail)


def execute(folder, argv, context, visible=False, timeout=QUIET_S, env=None, close=()):
    """(exit code, last line of output) of `argv` in `folder`/files. `timeout` None: until it ends or is stopped. `close`: descriptors that
    belong to this process alone."""
    env = dict(os.environ if env is None else env)
    env["PATH"] = str(Path(__file__).resolve().parents[2] / "bin") + os.pathsep + env.get("PATH", os.defpath)
    before = _below(os.getpid()) or set()
    _prctl(_SUBREAPER, 1)
    alive, hold = os.pipe()
    hear, say = os.pipe()
    sys.stdout.flush()
    sys.stderr.flush()
    pid = os.fork()
    if pid == 0:
        try:
            for fd in (hold, hear, *close):
                os.close(fd)
            result = _keep(folder, argv, context, visible, timeout, env, alive)
            if os.getppid() == 1 or select_readable(alive):
                shutil.rmtree(folder, ignore_errors=True)        # the runner is gone: nobody else will
            os.write(say, json.dumps(result).encode())
        except BaseException:
            _end()
        finally:
            os._exit(0)
    os.close(alive)
    os.close(say)
    heard = b""
    try:
        while block := os.read(hear, 4096):
            heard += block
    except KeyboardInterrupt:
        os.close(hold)
        hold = None
        while block := os.read(hear, 4096):
            heard += block
    finally:
        if hold is not None:
            os.close(hold)
        os.close(hear)
        os.waitpid(pid, 0)
        if not heard:                            # the keeper was killed
            _end(before)
        _prctl(_SUBREAPER, 0)
    return tuple(json.loads(heard)) if heard else (STOPPED, "Stopped")


def select_readable(fd):
    with selectors.DefaultSelector() as events:
        events.register(fd, selectors.EVENT_READ)
        return bool(events.select(0))


# ── in a pane or a window of its own ──────────────────────────────────────────
def pack(files):
    return {name: [mode, None if data is None else base64.b64encode(data).decode()] for name, (mode, data) in files.items()}


def pane(state, name):
    import kittymux_channel
    with kittymux_channel.connect(state, name) as link:
        job = link.recv(time.monotonic() + 10)
        files = {name: (mode, None if data is None else base64.b64decode(data)) for name, (mode, data) in job["files"].items()}
        env = environment(dict(os.environ, PATH=job["path"]), job["kitty"], job["context"]["window_id"])
        with workspace(state, files) as folder:
            code, line = execute(folder, job["argv"], job["context"], visible=True, timeout=None, env=env, close=(link.fileno(),))
        print(f"\nExit {code}  {line}", flush=True)
        try:
            link.send([code, line])
        except OSError:
            pass                                 # whoever asked has left; the pane shows it
    return code


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    sys.exit(pane(*sys.argv[1:3]))
