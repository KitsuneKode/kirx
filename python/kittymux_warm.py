"""One card program kept ready, so the palette and the pages open without waiting for Python, cairo and the fonts to load.

It is a kitty child like any other, started a moment after the window and after each card, with its own terminal and nothing on screen.
It loads what palette-kit.py needs and then sleeps in one read: no timer, no CPU. Opening a card gives that child to the new overlay and
writes it the words it would have been started with. It is used once, so nothing is left over from the card before.

It ends with kitty (its terminal goes away). It is not used when any kirX file changed since it started, so an upgrade never meets old code.
Without one ready, the card starts the ordinary way. State lives in sys.modules["_kittymux_warm_rt"], across reloads of this file."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
import sys
import types

HERE = os.path.dirname(os.path.realpath(__file__))
KIT = os.path.join(HERE, "palette-kit.py")
READY = b"kirx-ready"
LENGTH = 8                       # digits before the message
AFTER_START = 2.0                # seconds after the sidebar's first load: the window comes first
AFTER_CARD = 0.6                 # and after a card opened: it draws first, and closing and opening again finds the next one ready
MODULES = ("kittymux_cardpx", "kittymux_above", "kittymux_tabsnap", "kittymux_pick", "kittymux_sockets", "kittymux_ports", "kittymux_away")
_RT = sys.modules.setdefault("_kittymux_warm_rt", types.SimpleNamespace(child=None, stamp=None, timer=None, code=None))


# ── inside kitty ──────────────────────────────────────────────────────────────
def stamp() -> tuple:
    """What the running code was: any change to a kirX python file makes another one."""
    with os.scandir(HERE) as entries:
        return tuple(sorted((e.name, e.stat().st_mtime_ns, e.stat().st_size) for e in entries if e.name.endswith(".py")))


def wanted() -> bool:
    from kittymux_above import usable
    from kitty.fast_data_types import get_boss
    return os.environ.get("KITTYMUX_PANEL") != "1" and usable(get_boss())


def keep(delay: float = AFTER_START) -> None:
    """Have one ready soon. Cheap and safe to call again: one timer, one child."""
    if _RT.child is not None and _RT.stamp != stamp():
        drop()
    if _RT.child is None and _RT.timer is None:
        import kittymux_timers
        _RT.timer = kittymux_timers.add(__name__, "_start", delay, False)


def _start(timer_id=None) -> None:
    _RT.timer = None
    if _RT.child is not None or not wanted():
        return
    from kitty.child import Child
    from kitty.constants import config_dir, kitty_exe
    from kitty.fast_data_types import get_boss
    remote = get_boss().add_fd_based_remote_control()
    try:
        now = stamp()
        child = Child([kitty_exe(), "+runpy", f"import sys; sys.path.insert(0, {HERE!r}); import kittymux_warm; kittymux_warm.wait()", config_dir, KIT],
                      os.path.expanduser("~"), None, {"PYTHONWARNINGS": "ignore"}, remote_control_fd=remote.fileno())
        child.fork()
        child.mark_terminal_ready()
        _RT.child, _RT.stamp = child, now
    finally:
        remote.close()


def drop() -> None:
    """End the one that waits. kitty reaps it."""
    import signal
    child, _RT.child = _RT.child, None
    if child is not None:
        try:
            os.kill(child.pid, signal.SIGKILL)
        except OSError:
            pass
        os.close(child.child_fd)


def take():
    """The child, when it has finished loading and is this very code; else None."""
    child = _RT.child
    if child is None:
        return None
    if _RT.stamp != stamp():
        drop()
        return None
    try:
        said = os.read(child.child_fd, 4096)
    except BlockingIOError:
        return None                              # still loading: it will be ready for the next card
    except OSError:
        said = b""
    if READY not in said:
        drop()
        return None
    _RT.child = None
    child.terminal_ready_fd = os.open(os.devnull, os.O_RDONLY)      # kitty closes this at the first resize, as for any new child
    return child


def run(boss, origin, kit: str, words: tuple):
    """`boss.run_kitten_with_metadata` for a card over `origin`, in the waiting child when there is one. The overlay window."""
    tab, child, given = origin.tabref(), None, {}
    try:
        child = take() if kit == KIT else None
    except Exception:
        _log()
    if child is not None and tab is not None:
        def launch_child(**how):                 # kitty would start `how["cmd"]` here
            given.update(how)
            child.argv = list(how["cmd"])
            return child
        tab.launch_child = launch_child
    try:
        with _compiled():
            overlay = boss.run_kitten_with_metadata(kit, window=origin, input_data=b"", args=words)
    finally:
        if child is not None and tab is not None:
            del tab.launch_child
    if overlay:
        if given:
            overlay._kirx_page = words[words.index("--page") + 1] if "--page" in words else None     # its command line does not say
            send(overlay, given, listing(boss) if "--dialog" not in words and ("--page" not in words or overlay._kirx_page == "palette") else None)
        keep(AFTER_CARD)
    return overlay


@contextmanager
def _compiled():
    """kitty reads and compiles the card's file again at every opening (10 ms on its main thread). Compile the same text once."""
    from kittens import runner

    def once(text, *how):
        if _RT.code is None or _RT.code[0] != (text, how):
            _RT.code = (text, how), compile(text, *how)
        return _RT.code[1]
    runner.compile = once
    try:
        yield
    finally:
        del runner.compile


def listing(boss) -> str | None:
    """What `kitty @ ls` would answer the palette, without the process that asks. No environment: the palette has no use for it."""
    try:
        data = list(boss.list_os_windows())
        for window in (w for o in data for t in o["tabs"] for w in t["windows"]):
            window.pop("env", None)
        return json.dumps(data)
    except Exception:
        _log()
        return None                              # the palette asks by itself


def send(overlay, given: dict, ls: str | None = None) -> None:
    cmd = given["cmd"]
    words = json.dumps({"ls": ls, "argv": cmd[cmd.index("+runpy") + 2:], "cwd": given.get("cwd") or "",
                        "env": {**(given.get("env") or {}), "KITTY_WINDOW_ID": str(overlay.id)}}).encode()
    overlay.write_to_child(b"%0*d" % (LENGTH, len(words)) + words)


def _log() -> None:
    import traceback
    sys.stderr.write("kirx warm card: " + traceback.format_exc())


# ── inside the waiting child ──────────────────────────────────────────────────
def _exactly(fd: int, count: int) -> bytes:
    out = b""
    while len(out) < count:
        got = os.read(fd, count - len(out))
        if not got:
            raise SystemExit(0)                  # kitty is gone
        out += got
    return out


def wait() -> None:
    """Load everything, say so, sleep until kitty says what to show, then be that card."""
    import importlib
    import termios
    import tty
    from kittens import runner
    fd = os.open(os.ctermid(), os.O_RDWR | os.O_CLOEXEC)
    before = termios.tcgetattr(fd)
    tty.setraw(fd)
    config, kit = sys.argv[1:3]
    os.environ["KITTY_CONFIG_DIRECTORY"] = config
    loaded = runner.import_kitten_main_module(config, kit)
    sys.path.insert(0, HERE)
    for name in MODULES:
        try:
            importlib.import_module(name)
        except ImportError:
            pass
    _draw_once()
    os.write(fd, READY)
    try:
        words = json.loads(_exactly(fd, int(_exactly(fd, LENGTH))))
    except OSError:
        raise SystemExit(0) from None
    termios.tcsetattr(fd, termios.TCSANOW, before)
    os.close(fd)
    os.environ.update(words["env"])
    try:
        os.chdir(words["cwd"] or os.path.expanduser("~"))
    except OSError:
        pass
    sys.argv[1:] = words["argv"]
    if words["ls"]:
        _answered(loaded["start"], words["ls"])
    runner.import_kitten_main_module = lambda *_: loaded
    runner.main()


def _answered(ui, text: str) -> None:
    """The card's first `kitty @ ls` is answered from what kitty sent along. Every later one asks again."""
    import subprocess
    ask = ui.remote_control

    def remote_control(cmd, **how):
        if list(cmd) != ["ls"]:
            return ask(cmd, **how)
        ui.remote_control = ask
        return subprocess.CompletedProcess(cmd, 0, text, "")
    ui.remote_control = remote_control


def _draw_once() -> None:
    """The fonts load at the first text: a throwaway card, never shown."""
    try:
        import kittymux_cardpx as CP
        import kittymux_palette as P
        import kittymux_theme as T
        CP.render([P._item("Tabs", "Ready", "", right="1")], "", 0, 0, T.from_colors({}), 800, 600, 1.0, title="Ready", placeholder="Ready", palette=True)
    except Exception:
        pass
