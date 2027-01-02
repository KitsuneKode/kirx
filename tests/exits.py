"""The ways out for smoke_exit.sh: start a process that draws, end it, read how it ended."""
import collections
import contextlib
import fcntl
import json
import os
import pty
import select
import signal
import socket
import struct
import subprocess
import sys
import termios
import threading
import time

TREE, TMP, ROUNDS = sys.argv[1], sys.argv[2], int(sys.argv[3])
ONLY = os.environ.get("KMX_ONLY", "")
CFG, STATE = os.path.join(TMP, "cfg"), os.path.join(TMP, "state")
COLORS = {"background": 0x0D1116, "foreground": 0xDCE0E5, "color1": 0xF47067, "color2": 0x57AB5A, "color4": 0x539BF5}
CONF = """confirm_os_window_close 0
allow_remote_control socket-only
include {tree}/kittymux.conf
watcher {tree}/python/pane-state.py
tab_bar_edge left
tab_bar_min_tabs 1
geninclude {tree}/python/kittymux_layout.py
"""
SESSION = """new_tab one
cd {tmp}
launch sh
launch sh
new_tab two
launch bash -c 'printf "· Pondering… (12s · ↓ 1.2k tokens)\\n"; exec -a claude sleep 86400'
"""
DRAW = """
import atexit, sys
from kitty.fast_data_types import run_at_exit_cleanup_functions
atexit.register(run_at_exit_cleanup_functions)      # first in, so last out: kitty resets cairo after everything else
sys.path.insert(0, sys.argv[1])
import cairo, kittymux_paint as dp, kittymux_theme as th
pt = dp.Painter(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 300, 100)), 1.0, th.from_colors({colors}), dp.Resources())
pt.text(5, 50, "a row", 12, 0xffffff)
{end}
"""
# What a running kitty does when `kirx settings painter rust` comes after a picture drawn with Cairo: new modules, then the exit hook.
SWITCH = """atexit.unregister(dp.release)
import os
os.environ["KITTYMUX_PAINTER"] = "rust"
for name in [n for n in sys.modules if n.startswith("kittymux_paint")]:
    del sys.modules[name]
import kittymux_paint
assert kittymux_paint.PAINTER == "rust" or not os.path.exists(sys.argv[1] + "/../native/target/release/libkirx_paint.so")
kittymux_paint.release()"""
ENDS = {"by itself": "", "on an error": "raise RuntimeError('wanted')", "switched over": SWITCH,
        "holding on": "atexit.unregister(getattr(dp, 'release', None))"}
# 120: Python could not write its last words, because the terminal is gone. Nobody reads that one; a signal leaves a core dump.
WANT = {"terminal gone": {"exit 0", "exit 120"}, "on an error": {"exit 1"}, "holding on": {"signal 6"}}


def setup() -> None:
    os.makedirs(CFG)
    os.makedirs(STATE, mode=0o700)
    python = os.path.join(TREE, "python")
    for name in os.listdir(python):
        if name == "tab_bar.py" or (name.startswith("kittymux_") and name.endswith(".py")):
            os.symlink(os.path.join(python, name), os.path.join(CFG, name))
    with open(os.path.join(CFG, "kitty.conf"), "w", encoding="utf-8") as f:
        f.write(CONF.format(tree=TREE))
    with open(os.path.join(TMP, "session"), "w", encoding="utf-8") as f:
        f.write(SESSION.format(tmp=TMP))


def env(**more) -> dict:
    return {**os.environ, "KITTY_CONFIG_DIRECTORY": CFG, "KITTYMUX_STATE": STATE, "KITTYMUX_SOCKET_DIRS": TMP, "KITTYMUX_NOTIFY": "0",
            "KITTYMUX_PXBAR": "on", "KITTY_CACHE_DIRECTORY": os.path.join(TMP, "cache"), **more}


def ended(status: int) -> str:
    return f"signal {-status}" if status < 0 else f"exit {status}"


def terminal(way: str) -> str:
    sock = os.path.join(TMP, "sock")
    with contextlib.suppress(FileNotFoundError):        # the kitty before this one may still be taking it away
        os.unlink(sock)
    with open(os.path.join(TMP, "log"), "w", encoding="utf-8") as log:
        p = subprocess.Popen(["kitty", "-o", "linux_display_server=x11", "--class", "kmx-exit", "--listen-on", f"unix:{sock}",
                              "--session", os.path.join(TMP, "session")], env=env(), stdout=log, stderr=log)

    def kitty(*args) -> subprocess.CompletedProcess:
        return subprocess.run(["kitty", "@", "--to", f"unix:{sock}", *args], capture_output=True, text=True, timeout=20)
    drew = os.path.join(TMP, "drew")
    if os.path.exists(drew):
        os.unlink(drew)
    until = time.monotonic() + 40
    up = False
    while time.monotonic() < until and not up:
        if os.path.exists(sock):
            kitty("kitten", os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_pxbar.py"), drew)
            up = os.path.exists(drew) and bool(json.load(open(drew, encoding="utf-8"))["windows"])
        time.sleep(0.2)
    if not up:
        p.kill()
        p.wait()
        return "never drew"
    if way == "quit":
        kitty("action", "quit")
    elif way == "last pane":
        for w in [w["id"] for o in json.loads(kitty("ls").stdout) for t in o["tabs"] for w in t["windows"]]:
            kitty("close-window", "--match", f"id:{w}")
    else:
        p.send_signal({"terminated": signal.SIGTERM, "hung up": signal.SIGHUP}[way])
    try:
        return ended(p.wait(30))
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
        return "never ended"


def answer(link: socket.socket) -> None:
    """Just enough of kitty for the card to start: every command it sends succeeds and returns nothing."""
    buf = b""
    while True:
        try:
            data = link.recv(65536)
        except OSError:
            return
        if not data:
            return
        buf += data
        while b"\x1b\\" in buf:
            message, buf = buf.split(b"\x1b\\", 1)
            command = json.loads(message.split(b"@kitty-cmd", 1)[1])
            if not command.get("no_response"):
                reply = {"ok": True, "data": "[]" if command["cmd"] == "ls" else ""}
                link.sendall(b"\x1bP@kitty-cmd" + json.dumps(reply).encode() + b"\x1b\\")


def card(way: str) -> str:
    ours, theirs = socket.socketpair()
    os.set_inheritable(theirs.fileno(), True)
    pid, fd = pty.fork()
    if pid == 0:
        args = ["--origin", "1", "--colors", json.dumps(COLORS), "--page", "palette", "--above", "[1240, 800, 1.0, 240, 8]"]
        os.execvpe("kitty", ["kitty", "+runpy", "from kittens.runner import main; main()", CFG,
                             os.path.join(TREE, "python", "palette-kit.py"), *args],
                   env(KITTY_WINDOW_ID="1", TERM="xterm-kitty", KITTY_LISTEN_ON=f"fd:{theirs.fileno()}"))
    theirs.close()
    threading.Thread(target=answer, args=(ours,), daemon=True).start()
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 200, 1800, 1000))
    buf = b""

    def read(seconds: float, until: bytes = b"") -> bool:
        nonlocal buf
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if until and until in buf:
                return True
            if select.select([fd], [], [], 0.05)[0]:
                try:
                    buf += os.read(fd, 1 << 16)
                except OSError:
                    return False
        return not until
    drew = read(20, b"\x1b_G")
    if way == "Escape":
        os.write(fd, b"\x1b[27u")
    elif way == "terminated":
        os.kill(pid, signal.SIGTERM)
    else:
        os.close(fd)
    status, end = None, time.monotonic() + 15
    while status is None and time.monotonic() < end:
        if way != "terminal gone":
            read(0.05)
        done, raw = os.waitpid(pid, os.WNOHANG)
        status = os.waitstatus_to_exitcode(raw) if done else None
        time.sleep(0.02)
    if status is None:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
    if way != "terminal gone":
        os.close(fd)
    ours.close()
    return "never drew" if not drew else "never ended" if status is None else ended(status)


def painter(way: str) -> str:
    code = DRAW.format(colors=COLORS, end=ENDS[way])
    run = subprocess.run(["kitty", "+runpy", f"import sys; sys.argv = ['x', {os.path.join(TREE, 'python')!r}]\n{code}"],
                         env=env(KITTYMUX_PAINTER="cairo"), capture_output=True, text=True)       # what DRAW draws on
    return ended(run.returncode)


def main() -> int:
    if ROUNDS < 1:
        sys.exit("FAIL: KMX_ROUNDS must be at least 1")
    setup()
    bad = tried = 0
    for name, run, ways in (("kitty", terminal, ("quit", "terminated", "hung up", "last pane")),
                            ("the card", card, ("Escape", "terminated", "terminal gone")),
                            ("a process that drew", painter, ("by itself", "on an error", "switched over", "holding on"))):
        for way in ways:
            if ONLY and ONLY not in f"{name}: {way}":
                continue
            tried += 1
            seen = collections.Counter(run(way) for _ in range(ROUNDS))
            ok = set(seen) <= WANT.get(way, {"exit 0"})
            bad += not ok
            print("  ok  " if ok else "  FAIL", f"{name}: {way}{' (control, must abort)' if way == 'holding on' else ''}:",
                  ", ".join(f"{k} x{v}" for k, v in seen.items()), flush=True)
    if not tried:
        sys.exit(f"FAIL: KMX_ONLY={ONLY!r} names no case")
    print("FAIL: something that draws does not end cleanly" if bad else "PASS: every process that draws a picture ends without a crash")
    return bool(bad)


sys.exit(main())
