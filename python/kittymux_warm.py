"""One loaded card program for all kitties of this login, so the palette and the pages open without waiting for Python and cairo to load.

The parent (`serve`) loads what palette-kit.py needs, then sleeps in one poll: no timer, no CPU, nothing on screen. For a card, kitty gives it
the overlay's terminal and it forks: a copy that is that card, and ends with it. The parent is never used up, so the tenth opening is as quick
as the first, and nothing is left over from the card before. (A second copy waiting with its fonts loaded was measured too: 10 MB more, and no
quicker on screen.)

Kitties with the same code, painter, settings folder and language share one parent: its socket's name says what it loaded (`name`), and it is given
nothing else (`shared`). Theme, size, folder, terminal and environment are asked for or handed over card by card, after the fork: the parent
never sees them. An upgrade makes another name, so a card never meets old code. Both ends check that the other is the same user (`mine`). Without one ready, the card starts the ordinary way. kitty waits for one answer, the copy's pid,
for at most ANSWER_S.

The parent ends with the last kitty that holds a connection, and by itself IDLE_S after the last card: cards come in bursts, and somebody who
opens none should not pay for one. The next card then starts the ordinary way once, and a new parent loads behind it.

Linux only, through a private directory in XDG_RUNTIME_DIR. State lives in sys.modules["_kittymux_warm_rt"]."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
import socket
import sys
import time
import types

from kittymux_sharedlib import LIB
import kittymux_switches

HERE = os.path.dirname(os.path.realpath(__file__))
KIT = os.path.join(HERE, "palette-kit.py")
IDLE_S = 300.0
READY, ASK = b"r", b"c"
LOAD_S = 10.0
ANSWER_S = .1
AFTER_START = 2.0                # seconds after the sidebar's first load: the window comes first
AFTER_CARD = 0.6                 # and after a card that had to start the ordinary way: it draws first
ENV = ("KITTYMUX_STATE", "KITTYMUX_PAINTER", "KITTYMUX_READY_S", "KITTY_CONFIG_DIRECTORY", "KITTY_CACHE_DIRECTORY", "XDG_CONFIG_HOME", "XDG_CONFIG_DIRS",
       "XDG_DATA_HOME", "XDG_DATA_DIRS", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR", "HOME", "SHELL", "LANG", "LANGUAGE",
       "FONTCONFIG_FILE", "FONTCONFIG_PATH", "PYTHONPYCACHEPREFIX", "PYTHONPATH", "PYTHONHOME", "GI_TYPELIB_PATH", "LD_LIBRARY_PATH")
MODULES = ("kittymux_cardpx", "kittymux_above", "kittymux_tabsnap", "kittymux_pick", "kittymux_sockets", "kittymux_projectcard", "kittymux_away",
           "kittymux_left", "kittymux_undo", "kittymux_inbox", "kittymux_keymap", "kittymux_files", "kittymux_float")
_RT = sys.modules.setdefault("_kittymux_warm_rt", types.SimpleNamespace(conn=None, name="", ready=False, timer=None, code=None, mod=None))
_RT.code = _RT.mod = None        # drop any cached kitten module on hot reload so updated helpers take effect
_SHELLS = frozenset(("sh", "bash", "zsh", "fish", "dash", "ash", "ksh", "tcsh", "csh", "nu", "elvish", "xonsh", "pwsh"))
_PROC_SCAN_MAX = 4096
_PGRP_MAX = 64


# ── inside kitty ──────────────────────────────────────────────────────────────
def stamp() -> tuple:
    """What the running code was: any change to a kirX python file or to its painter makes another one."""
    files = []
    with os.scandir(HERE) as entries:
        for entry in entries:
            if entry.name.endswith(".py"):
                files.append((entry.name, *_version(entry.stat())))
    try:
        files.append((LIB.name, *_version(os.stat(LIB))))
    except OSError:
        pass                                     # not built: Cairo draws
    return tuple(sorted(files))


def _version(st) -> tuple:
    return st.st_dev, st.st_ino, st.st_ctime_ns, st.st_mtime_ns, st.st_size


def name() -> str:
    """The parent's address: everything that must be equal for two kitties to share one."""
    import hashlib
    from kitty.constants import config_dir, kitty_exe, version
    env = shared()
    key = HERE, stamp(), kittymux_switches.painter(env=env)[0], config_dir, kitty_exe(), tuple(version), sorted(env.items())
    return address(os.environ.get("XDG_RUNTIME_DIR", ""), hashlib.sha256(repr(key).encode()).hexdigest()[:24])


def address(runtime: str, key: str) -> str:
    """No private directory, no helper. The normal kitten works without one."""
    import stat
    if not os.path.isabs(runtime):
        return ""
    folder = os.path.join(runtime, "kirx-cards")
    path = os.path.join(folder, key)
    if len(os.fsencode(path)) >= 108:
        return ""
    try:
        for directory in (runtime, folder):
            if directory == folder:
                try:
                    os.mkdir(folder, 0o700)
                except FileExistsError:
                    pass
            st = os.lstat(directory)
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o700:
                return ""
    except OSError:
        return ""
    return path


def shared() -> dict:
    """The parent's whole environment: nothing of one kitty reaches another's card that is not the same in both, for all of it is in the name."""
    return {k: v for k, v in _env().items() if k in ENV or k.startswith("LC_")}


def _env() -> dict:
    from kitty.child import default_env
    return default_env()


def wanted() -> bool:
    """Also while a card is open: that is when the next parent is started."""
    from kittymux_above import drawn
    return sys.platform.startswith("linux") and os.environ.get("KITTYMUX_PANEL") != "1" and drawn()


def keep(delay: float = AFTER_START) -> None:
    """Have a parent soon. Cheap and safe to call again: one timer, one connection."""
    if _RT.conn is not None and _RT.name != name():
        drop()
    if _RT.conn is None and _RT.timer is None:
        import kittymux_timers
        _RT.timer = kittymux_timers.add(__name__, "_start", delay, False)


def hint() -> None:
    """Entering leader mode or the rail's Search button. An expired parent can still have an unread READY."""
    if _RT.conn is not None:
        import select
        poll = select.poll()
        poll.register(_RT.conn, 0)               # only hangup/error, never consume the greeting
        if not poll.poll(0):
            return
        drop()
    keep(0.0)


def _start(timer_id=None) -> None:
    """Connect to the parent another kitty started, or start it. A connection is also what keeps it alive."""
    if timer_id is not None and timer_id != _RT.timer:
        return
    _RT.timer = None
    if _RT.conn is not None or not wanted():
        return
    _RT.name, _RT.ready = name(), False
    if not _RT.name:
        return
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    conn.setblocking(False)
    try:
        conn.connect(_RT.name)
        if not mine(conn):
            raise ConnectionRefusedError
    except OSError:
        conn.close()
        conn = _spawn(_RT.name)
    _RT.conn = conn
    _RT.deadline = time.monotonic() + LOAD_S


def _spawn(address: str):
    import subprocess
    from kitty.constants import config_dir, kitty_exe
    import kittymux_scan
    ours, theirs = socket.socketpair()
    ours.setblocking(False)
    code = f"import sys; sys.path.insert(0, {HERE!r}); import kittymux_warm; kittymux_warm.serve()"
    with theirs:
        kittymux_scan.track_child(subprocess.Popen([kitty_exe(), "+runpy", code, config_dir, KIT, address], stdin=theirs, stdout=subprocess.DEVNULL,
                                                   start_new_session=True, cwd="/", env={**shared(), "PYTHONWARNINGS": "ignore", "KITTY_CONFIG_DIRECTORY": config_dir}))
    return ours


def mine(conn) -> bool:
    """Both endpoints must belong to this user."""
    import struct
    return struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1] == os.getuid()


def drop() -> None:
    conn, _RT.conn, _RT.ready = _RT.conn, None, False
    if conn is not None:
        conn.close()


def _hung_up(conn) -> bool:
    import select
    poll = select.poll()
    poll.register(conn, 0)                       # only hangup/error, never consume bytes
    return bool(poll.poll(0))


def ready() -> bool:
    """A parent that has finished loading this very code."""
    if _RT.conn is not None and _RT.name != name():
        drop()
    if _RT.conn is None:
        return False
    if _hung_up(_RT.conn):
        drop()
        return False
    if not _RT.ready:
        try:
            _RT.ready = _RT.conn.recv(1) == READY
        except BlockingIOError:
            if time.monotonic() >= getattr(_RT, "deadline", float("inf")):
                drop()                           # a parent stuck during startup must not pin every future opening
            return False
        except OSError:
            pass
        if not _RT.ready or _hung_up(_RT.conn):
            drop()
            return False
    return _RT.ready


def fork(child) -> int | None:
    """What `kitty.child.Child.fork` does, in a copy of the parent: a terminal of its own, and the words through a pipe (`send`). The write end
    of the pipe, or None: then kitty starts a program."""
    if not ready():
        return None
    import termios
    from kitty.child import openpty
    master, slave = openpty()
    words, tell = os.pipe()
    given = [slave, words] + ([child.remote_control_fd] if child.remote_control_fd > -1 else [])
    pid = 0
    try:
        _RT.conn.settimeout(ANSWER_S)
        socket.send_fds(_RT.conn, [ASK], given)
        reply = _RT.conn.recv(4)
        if len(reply) == 4:
            pid = int.from_bytes(reply, "little", signed=True)
        _RT.conn.setblocking(False)
    except OSError:
        pass
    os.close(slave)
    os.close(words)
    if pid <= 1:                                 # gone, or too busy: an answer that comes later must not be taken for the next one's
        os.close(master)
        os.close(tell)
        drop()
        return None
    child.forked, child.stdin, child.pid, child.child_fd = True, None, pid, master
    child.final_env, _ = child.get_final_env()
    child.final_exe, child.final_argv0 = child.resolved_exe, child.argv[0]
    child.initial_termios_state = termios.tcgetattr(master)
    child.terminal_ready_fd = os.open(os.devnull, os.O_RDONLY)      # kitty closes this at the first resize, as for any new child
    os.set_blocking(master, False)
    return tell


def run(boss, origin, kit: str, words: tuple):
    """`boss.run_kitten_with_metadata` for a card over `origin`, in a copy of the parent when there is one. The overlay window."""
    from kitty.child import Child
    import kittymux_panecwd
    original, tell = Child.fork, []
    want_ls = "--dialog" not in words and ("--page" not in words or words[words.index("--page") + 1] == "palette")
    warm_up = kit == KIT and ready()
    ls_text = listing(boss) if want_ls else None
    cold_data = (ls_text or "").encode() if not warm_up and want_ls and "--above" in words else b""
    cwd = kittymux_panecwd.cwd(getattr(origin, "child", None))

    def forked(child):
        try:
            fd = fork(child) if kit == KIT and not tell else None
        except Exception:
            _log()
            fd = None
        if fd is None:
            return original(child)
        tell.append(fd)
        return child.pid
    Child.fork = forked
    try:
        with _compiled():
            overlay = boss.run_kitten_with_metadata(kit, window=origin, input_data=cold_data, args=words, cwd=cwd)
        if overlay and tell:
            overlay._kirx_warm = True
            overlay._kirx_page = words[words.index("--page") + 1] if "--page" in words else None
            send(overlay, tell[0], words, ls_text if want_ls else None)
            tell.clear()                         # thread_write owns it now
    finally:
        Child.fork = original
        for fd in tell:
            os.close(fd)                         # a failed launch must release the waiting copy
    keep(AFTER_CARD)
    return overlay


@contextmanager
def _compiled():
    """kitty reads, compiles and execs the card's file at every opening on its main thread. Cache both while the file is unchanged."""
    from kittens import runner
    orig_import = getattr(runner, "import_kitten_main_module", None)

    def once(text, *how):
        if _RT.code is None or _RT.code[0] != (text, how):
            _RT.code = (text, how), compile(text, *how)
        return _RT.code[1]

    def load(cfg, path):
        if path == KIT:
            try:
                key = cfg, path, _version(os.stat(path))
            except OSError:
                key = None
            cached = getattr(_RT, "mod", None)
            if key is not None and cached is not None and cached[0] == key:
                return cached[1]
            mod = orig_import(cfg, path)
            if key is not None:
                _RT.mod = key, mod
            return mod
        return orig_import(cfg, path)

    runner.compile = once
    if orig_import is not None:
        runner.import_kitten_main_module = load
    try:
        yield
    finally:
        del runner.compile
        if orig_import is not None:
            runner.import_kitten_main_module = orig_import


def _read_cmdline(pid: int) -> list[str]:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return [a.decode("utf-8", "replace") for a in f.read(8192).split(b"\0") if a]
    except OSError:
        return []


def _is_plain_shell(cmd: list[str]) -> bool:
    """An interactive shell with no script or `-c` command: nothing else is wrapped inside its pgrp."""
    if not cmd:
        return False
    base = os.path.basename(cmd[0]).lstrip("-").lower()
    return base in _SHELLS and all(a.startswith("-") and a != "-c" for a in cmd[1:])


def _pgrp_members(pgrp: int, fallback_cwd: str, cache: dict | None = None) -> list[dict]:
    """Bounded scan of processes in foreground process group `pgrp`, leader first."""
    if cache is not None and "pgrps" in cache:
        by_pgrp = cache["pgrps"]
    else:
        by_pgrp: dict[int, list[int]] = {}
        try:
            with os.scandir("/proc") as entries:
                scanned = 0
                for entry in entries:
                    if not entry.name.isdigit():
                        continue
                    scanned += 1
                    if scanned > _PROC_SCAN_MAX:
                        break
                    try:
                        with open(f"{entry.path}/stat", "rb") as f:
                            stat = f.read(512)
                        i = stat.rfind(b")")
                        if i < 0:
                            continue
                        pg = int(stat[i + 1:].split(None, 3)[2])
                        bucket = by_pgrp.setdefault(pg, [])
                        if len(bucket) < _PGRP_MAX:
                            bucket.append(int(entry.name))
                    except (OSError, ValueError, IndexError):
                        pass
        except OSError:
            pass
        if cache is not None:
            cache["pgrps"] = by_pgrp
    pids = sorted(by_pgrp.get(pgrp, ()), key=lambda p: (0 if p == pgrp else 1, p))
    out = []
    for pid in pids:
        cmd = _read_cmdline(pid)
        if not cmd:
            continue
        try:
            pcwd = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            pcwd = fallback_cwd
        out.append({"pid": pid, "cmdline": cmd, "cwd": pcwd})
    return out


def _fg_proc(child, cwd: str, cache: dict | None = None) -> list:
    try:
        pgrp = os.tcgetpgrp(child.child_fd)
        if pgrp > 0:
            cmd = _read_cmdline(pgrp)
            if cmd:
                import kittymux_agents
                if _is_plain_shell(cmd) or kittymux_agents.agent_in(cmd):
                    return [{"pid": pgrp, "cmdline": cmd, "cwd": cwd}]
                members = _pgrp_members(pgrp, cwd, cache)
                return members or [{"pid": pgrp, "cmdline": cmd, "cwd": cwd}]
    except (OSError, AttributeError, TypeError, ValueError):
        pass
    argv = list(getattr(child, "argv", None) or ())
    pid = getattr(child, "pid", 0) or 0
    return [{"pid": pid, "cmdline": argv, "cwd": cwd}] if argv else []


def listing(boss) -> str | None:
    """What `kitty @ ls` would answer the palette, without scanning every process on the machine or leaking env."""
    try:
        if hasattr(boss, "os_window_map"):
            import kittymux_panecwd
            try:
                from kitty.fast_data_types import current_focused_os_window_id
                focused_id = current_focused_os_window_id()
            except Exception:
                focused_id = None
            active_tm = getattr(boss, "active_tab_manager", None)
            data, proc_cache = [], {}
            for osw, tm in list(boss.os_window_map.items()):
                is_foc = (osw == focused_id) if focused_id is not None else (tm is active_tm)
                active_tab = getattr(tm, "active_tab", None)
                tabs = []
                for tab in list(getattr(tm, "tabs", None) or ()):
                    lead = getattr(tab, "active_window", None)
                    while getattr(lead, "overlay_parent", None) is not None:
                        lead = lead.overlay_parent
                    wins = []
                    for w in list(tab):
                        if getattr(w, "overlay_parent", None) is not None:
                            continue
                        child = getattr(w, "child", None)
                        cwd = kittymux_panecwd.cwd(child) if child is not None else ""
                        wins.append({
                            "id": w.id, "title": getattr(w, "title", "") or "", "cwd": cwd,
                            "is_active": w is lead, "is_focused": bool(getattr(w, "is_focused", False)) or (w is lead and tab is active_tab and is_foc),
                            "pid": getattr(child, "pid", 0) or 0,
                            "cmdline": list(getattr(child, "argv", None) or ()),
                            "foreground_processes": _fg_proc(child, cwd, proc_cache) if child is not None else [],
                            "user_vars": dict(getattr(w, "user_vars", None) or {}),
                            "session_name": getattr(w, "session_name", "") or "",
                        })
                    tabs.append({
                        "id": tab.id, "title": getattr(tab, "name", "") or getattr(lead, "title", "") or getattr(tab, "title", "") or "",
                        "is_active": tab is active_tab, "is_focused": tab is active_tab and is_foc,
                        "session_name": getattr(tab, "session_name", "") or "", "windows": wins,
                    })
                if tabs:
                    data.append({"id": osw, "is_active": tm is active_tm, "is_focused": is_foc,
                                 "wm_class": getattr(tm, "wm_class", "") or "", "tabs": tabs})
            return json.dumps(data)
        data = list(boss.list_os_windows())
        for window in (w for o in data for t in o["tabs"] for w in t["windows"]):
            window.pop("env", None)
        return json.dumps(data)
    except Exception:
        _log()
        return None                              # the palette asks by itself


def send(overlay, fd: int, args: tuple, ls: str | None = None) -> None:
    """What varies from card to card. The program is the helper's own. The environment is what kitty gives any child, so that the tenth card finds
    the same programs (an agent in ~/.local/bin) as the first."""
    words = {"ls": ls, "window": overlay.id, "args": args, "cwd": overlay.child.cwd, "env": overlay.child.final_env}
    payload = json.dumps(words).encode()
    try:
        os.set_blocking(fd, False)
        sent = os.write(fd, payload)
        if sent == len(payload):
            os.close(fd)
            return
        payload = payload[sent:]
    except BlockingIOError:
        pass
    except OSError:
        os.close(fd)
        return
    from kitty.fast_data_types import thread_write
    thread_write(fd, payload)


def _log() -> None:
    import traceback
    sys.stderr.write("kirx waiting card: " + traceback.format_exc())


# ── the parent ────────────────────────────────────────────────────────────────
def serve() -> None:
    import signal
    config, kit, address = sys.argv[1:4]
    before = stamp()
    signal.pthread_sigmask(signal.SIG_SETMASK, ())                   # kitty reads its signals another way and blocks them
    for s in (signal.SIGHUP, signal.SIGINT, signal.SIGCHLD):         # a card that is closed early is still in our group; nobody waits for a card
        signal.signal(s, signal.SIG_IGN)
    first, door = socket.socket(fileno=os.dup(0)), socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    import fcntl
    # A killed helper leaves a socket file. Only its successor may unlink it.
    with first, door, open(address + ".lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        try:
            os.unlink(address)
        except FileNotFoundError:
            pass
        door.bind(address)
        try:
            door.listen(16)
            start = _load(config, kit)
            if stamp() == before:
                _serve(door, first, start, lock)
        finally:
            try:
                os.unlink(address)
            except FileNotFoundError:
                pass                             # the login ended first, and its directory with it


def _serve(door, first, start, lock) -> None:
    import select
    import time
    conns, until = [first], time.monotonic() + IDLE_S
    try:
        first.sendall(READY)
    except OSError:
        return                                   # that kitty was closed while this was loading
    while conns:
        asked, _, _ = select.select([door, *conns], [], [], max(0, until - time.monotonic()))
        if not asked:
            return                               # nobody wanted a card for a while. The cards that are open stay
        for s in asked:
            fds = []
            try:
                if s is door:
                    conn, _ = door.accept()
                    if mine(conn):
                        conns.append(conn)
                        conn.sendall(READY)
                    else:
                        conn.close()
                    continue
                said, fds, _, _ = socket.recv_fds(s, 1, 3)
                if said != ASK or len(fds) < 2:
                    raise OSError                # that kitty is gone
                s.sendall(_copy(start, [lock, door, *conns], fds, s).to_bytes(4, "little"))
                until = time.monotonic() + IDLE_S
            except OSError:
                if s in conns:
                    conns.remove(s)
                    s.close()
            for fd in fds:
                os.close(fd)


def _load(config: str, kit: str):
    """Everything a card needs, but no text drawn: pango's font thread does not survive a fork, and a copy would wait for it for ever at the
    first character it has not seen."""
    import ctypes
    import gc
    import importlib
    from kittens import runner
    start = runner.import_kitten_main_module(config, kit)
    sys.path.insert(0, HERE)
    for module in MODULES:
        try:
            importlib.import_module(module)
        except ImportError:
            pass
    try:
        paint = sys.modules.get("kittymux_paint")
        if paint is not None and paint.PAINTER == "rust":
            # Rust's painter has no background font thread, so pre-matching UI/mono faces and common marks is fork-safe and shared COW.
            for fam, weight in ((paint.UI_FONT, 400), (paint.UI_FONT, 500), (paint.UI_FONT, 600), (paint.MONO_FONT, 400)):
                paint._back.line(None, "A", 13.0, weight, fam, None, False, False)
            import kittymux_logos as logos
            for p in (os.path.join(logos.LOGOS_DIR, "shell.svg"), os.path.join(logos.LOGOS_DIR, "claude.svg"),
                      os.path.join(logos.LOGOS_DIR, "codex.svg"), os.path.join(logos.ICONS_DIR, "search.svg")):
                if os.path.isfile(p):
                    paint.ink_box(p)
        else:
            ctypes.CDLL("libfontconfig.so.1").FcInit()
        import kittymux_modal as M
        tpl = os.path.join(os.path.dirname(HERE), "kittymux-keys.conf.tpl")
        M.cached_action_keys(config, tpl)
        gc.collect()
        gc.freeze()                              # the copies share these pages; the collector would touch them all
        ctypes.CDLL(None).malloc_trim(0)
    except (OSError, AttributeError, KeyError):
        pass
    return start


def _copy(start, close, fds, conn) -> int:
    """The pid of a fork that is the card on that terminal."""
    pid = os.fork()
    if pid:
        return pid
    try:
        import struct
        kitty = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[0]
        for s in close:
            s.close()
        _card(start, kitty, *fds)
    except SystemExit:
        pass
    except BaseException:
        import traceback
        traceback.print_exc()
    os._exit(0)


def _card(start, kitty: int, tty: int, words_fd: int, remote: int = -1) -> None:
    """From here on this process is what kitty would have started in that terminal."""
    import signal
    from kittens import runner
    os.login_tty(tty)
    for s in (signal.SIGHUP, signal.SIGCHLD):
        signal.signal(s, signal.SIG_DFL)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    with open(words_fd, "rb") as f:
        said = f.read()
    if not said:
        return                                   # the overlay never came
    words = json.loads(said)
    os.environ.clear()
    os.environ.update(words["env"])
    os.environ["KITTY_PID"] = str(kitty)
    os.environ["KITTY_WINDOW_ID"] = str(int(words["window"]))
    if remote > -1:
        os.environ["KITTY_LISTEN_ON"] = f"fd:{remote}"
        os.set_inheritable(remote, True)
    try:
        os.chdir(words["cwd"] or os.path.expanduser("~"))
    except OSError:
        pass
    sys.stdin = sys.__stdin__ = open(0, closefd=False)
    sys.stdout = sys.__stdout__ = open(1, "w", closefd=False)
    sys.stderr = sys.__stderr__ = open(2, "w", closefd=False)
    sys.argv[3:] = words["args"]  # keep the config and kitten supplied at startup
    os.getppid = lambda: kitty          # a card finds its kitty's files (agent states, mutes) by its parent's number
    if words["ls"]:
        _answered(start["start"], words["ls"])
    runner.import_kitten_main_module = lambda *_: start
    runner.main()
    sys.stdout.flush()
    sys.stderr.flush()


def _answered(ui, text: str) -> None:
    """The card's first `kitty @ ls` is answered from what kitty sent along. Every later one asks again."""
    import subprocess
    ask = ui.remote_control

    def remote_control(cmd, **how):
        if list(cmd) != ["ls"]:
            return ask(cmd, **how)
        ui.remote_control = ask
        return subprocess.CompletedProcess(cmd, 0, text, "")
    remote_control._kirx_cached_ls = True
    ui.remote_control = remote_control
