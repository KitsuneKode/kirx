"""One private Rex process and control connection per app. Linux, no discovery."""
from contextlib import contextmanager
import ctypes
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time

from .pictures import Pictures
from kittymux_rexattach import Endpoint, RexControl, TERMINAL_CREATOR


def command(argv, unsafe, directory):
    if unsafe:
        return argv
    bwrap = shutil.which("bwrap", path=os.defpath)
    if not bwrap:
        raise ValueError("bwrap required (only --unsafe permits unsandboxed execution)")
    exe = shutil.which(argv[0])
    if not exe or not Path(exe).is_file():
        raise ValueError("executable not found")
    # Keep Rex's controlling PTY. A new session here drops SIGWINCH.
    args = [bwrap, "--unshare-all", "--die-with-parent", "--clearenv",
            "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--dir", "/tmp/home"]
    for path in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc/ld.so.cache", "/etc/fonts"):
        if os.path.exists(path):
            args += ["--ro-bind", path, path]
    for key, value in dict(HOME="/tmp/home", PATH="/usr/bin:/bin", TERM="xterm-256color",
                           COLORTERM="truecolor", LANG="C.UTF-8", DO_NOT_TRACK="1",
                           REX_AUTOSTART="0", TMPDIR="/tmp").items():
        args += ["--setenv", key, value]
    if directory:
        source = Path(directory).resolve(strict=True)
        if not source.is_dir() or source in (Path("/"), Path.home(), Path("/run"), Path("/tmp")):
            raise ValueError("choose a dedicated fixture directory for --ro")
        args += ["--ro-bind", str(source), "/work"]
    else:
        args += ["--dir", "/work"]
    target = "/program/" + Path(argv[0]).name
    return args + ["--ro-bind", str(Path(exe).resolve()), target, "--chdir", "/work", "--", target, *argv[1:]]


def private_env(root):
    return dict(PATH=os.defpath, HOME=root, LANG="C.UTF-8", SHELL="/bin/sh", TMPDIR=root,
                REX_AUTOSTART="0", REX_RUNTIME_DIR=root + "/rt", XDG_RUNTIME_DIR=root,
                XDG_CONFIG_HOME=root + "/cfg", XDG_STATE_HOME=root + "/state",
                XDG_DATA_HOME=root + "/data", XDG_CACHE_HOME=root + "/cache", DO_NOT_TRACK="1")


def supervise():
    # Only in the dedicated, single-threaded driver process. Adopt orphaned
    # grandchildren too (a PTY child can create its own process group).
    if ctypes.CDLL(None).prctl(36, 1, 0, 0, 0):  # PR_SET_CHILD_SUBREAPER
        raise OSError("cannot supervise app processes")


def reap():
    children = Path("/proc/thread-self/children")
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            for child in children.read_text().split():
                # An unreaped direct child cannot have its PID reused.
                try:
                    os.kill(int(child), signal.SIGKILL)
                except ProcessLookupError:
                    pass
            time.sleep(.005)


def start(root):
    path = root + "/rex.sock"
    address = "unix://" + path
    rex = shutil.which("rex")
    if not rex:
        raise ValueError("install Rex with terminal.modes and terminal.input support")
    server = subprocess.Popen([rex, "--autostart=false", "-S", address, "server", "run",
                               "--listen", address, "--state-dir", root + "/srv",
                               "--restore=false", "--no-fs"], cwd=root, env=private_env(root),
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(300):
        if server.poll() is not None:
            break
        try:
            return server, RexControl(Endpoint(path=path))
        except (FileNotFoundError, ConnectionRefusedError):
            time.sleep(.01)
    raise ValueError("private Rex server failed to start")


@contextmanager
def launch(config):
    if Path("/proc/thread-self/children").read_text().strip():
        raise ValueError("app supervision requires a dedicated process")
    argv = command(config["argv"], config["unsafe"], config["ro"])
    with tempfile.TemporaryDirectory(prefix="kx-") as root:
        try:
            server, ctrl = start(root)
            pictures = Pictures()
            try:
                # Rex snapshots omit graphics. Subscribe before the app's first byte.
                gate = Path(root) / "ready"
                wait = 'until test -f "$1"; do sleep .01; done; shift; exec "$@"'
                cmd = ["/bin/sh", "-c", wait, "app", str(gate), *argv]
                term = Terminal(ctrl, cmd, config["size"], config["unsafe"])
                term.pictures = pictures
                pictures.connect(term)
                gate.touch()
                yield term
            finally:
                pictures.close()
                ctrl.ws.close()
                server.terminate()
                try:
                    server.wait(.5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait()
        finally:
            reap()


class Terminal:
    def __init__(self, ctrl, argv, size, unsafe):
        self.ctrl = ctrl
        cols, rows = size
        options = dict(command=argv, shell="none", size=dict(columns=cols, rows=rows),
                       exit=dict(on_completion=False))
        if unsafe:
            options.update(cwd=os.getcwd(), env={"PATH": os.environ["PATH"]})
        block = dict(flavor=TERMINAL_CREATOR + ".shell", options=options)
        result = ctrl.call("session.create", {"initial_windows": [{"layout": {"block": block}}]})
        sid = result["session_id"]
        self.target = dict(session_id=sid, block_id=result["initial_windows"][0]["block_ids"][0])
        ctrl.call("session.attach", {"session_id": sid})
        self.size = list(size)

    def call(self, method, **args):
        return self.ctrl.call(TERMINAL_CREATOR + "." + method, dict(self.target, args=args))

    def exit(self):
        self.pictures.drain()
        return self.call("process").get("last_exit")

    def capture(self, fmt="text", **options):
        area = {"from": dict(tag="active", x=0, y=0)}
        result = self.call("format", format=fmt, area=area, max_bytes=49152, **options)
        chunks = [result["content"]]
        offset = len(chunks[0].encode())
        while "id" in result and not result.get("eof"):
            blob = self.call("blob_read", id=result["id"], offset=offset, max_bytes=49152)
            chunks.append(blob["data"])
            offset += len(chunks[-1].encode())
            if blob["eof"]:
                break
            if not chunks[-1] or offset > 4000000:
                raise ValueError("screen exceeds capture limit")
        return "".join(chunks)

    def modes(self):
        data = self.call("modes")
        return data["screen"], {m["number"] for m in data["modes"] if m["set"] and not m.get("ansi")}

    def act(self, step):
        op, *args = step
        if op == "size":
            self.call("resize", columns=args[0], rows=args[1])
            self.size = args
        elif op == "press":
            # Rex expects a binding name for shifted punctuation.
            self.call("input", parts=[dict(key="shift+/" if k == "?" else k) for k in args])
        elif op in ("type", "paste"):
            self.call("input", parts=[{"text" if op == "type" else "paste": args[0]}])
        else:
            raise ValueError("unknown input")

    def settle(self, quiet=.05, limit=.5, first=False, match=None, cancelled=None, timing=None):
        start = time.monotonic()
        last = None
        cursor = True
        if timing is not None:
            cursor = timing.pop("cursor", True)
            last = timing.pop("before")
            since = timing["start"]
        while True:
            if cancelled and cancelled():
                raise BrokenPipeError("client disconnected")
            if getattr(self, "recording", None):
                self.recording.sample(self)
            data = self.capture("vt", extra_cursor=cursor)
            now = time.monotonic()
            if data != last:
                if timing is not None:
                    timing["changes"] += 1
                    timing.setdefault("first_ms", round((now - timing["start"]) * 1000, 1))
                last, since = data, now
            stable = now - since >= quiet
            if match and match(self.capture()) and (stable or now - start >= min(limit, .15)):
                return data, not stable, True
            if stable and not match and (not first or self.capture().strip()):
                return data, False, True
            if now - start >= limit or (first or match) and self.exit() is not None:
                return data, not stable, False
            time.sleep(min(.02, max(.001, quiet - (now - since))))
