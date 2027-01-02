"""What an outside surface may do for an agent's pane, in one place: the card, notifications, the CLI and MCP all ask `offer`.

Allow and Deny go to one outstanding blocking permission hook per pane (`run`, bin/mux-ask) and name its request. A screen never authorizes an Allow.
Without a hook only Deny is left, by name too: Escape in the menu that shows that request (kittymux_reply.cancel). Words go through kittymux_reply as well.
An Allow is a person's: at the card, typed at a kitty pane, or a yes in the desktop dialog that MCP opens."""
from contextlib import contextmanager
import fcntl
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import signal
import stat
import subprocess
import sys
import time

PANE = r"w[1-9][0-9]{0,9}\.[1-9][0-9]{0,9}"
ID = r"[0-9a-f]{16}"
AGENTS = ("claude", "codex", "devin")
WAIT_MAX = 590          # seconds a hook may hold a request. Its timeout in the agent's settings is longer (kirx_cli/hooks.py)
FRESH_S = 10
HOOK_LOCK_S = 5         # a hook waits this long for the folder: giving up would drop an answer that was accepted
LOOKING = ".looking-"
PROC = "/proc"
VERSION = 3
OUTSIDE = "only you can allow: on the card, or typed in a kitty pane"


class Stale(ValueError):
    """The hook is gone or this is no longer its request."""


class Refused(Stale):
    """Not a person's answer. Its words say why."""


@contextmanager
def locked(directory, wait=0.25):
    # Lock the directory itself so publication, withdrawal and reply share one
    # stable inode. No lock is held while the human reviews the request.
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if os.fstat(fd).st_uid != os.getuid():
            raise Stale
        os.fchmod(fd, 0o700)
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)
        yield fd
    finally:
        os.close(fd)


def _read(fd, name, limit):
    source = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(source, "rb") as f:
        info = os.fstat(source)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise Stale
        data = f.read(limit + 1)
        if len(data) > limit:
            raise Stale
        return data


def _publish(fd, name, data, *, replace=False):
    tmp = ".ask-" + secrets.token_hex(12)
    dest = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
    try:
        with os.fdopen(dest, "wb") as f:
            f.write(data)
        if replace:
            os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
        else:
            os.link(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
    finally:
        _remove(fd, tmp)


def _remove(fd, name):
    try:
        os.unlink(name, dir_fd=fd)
    except FileNotFoundError:
        pass


def _current(fd, key, request_id):
    if not re.fullmatch(PANE, key) or not re.fullmatch(ID, request_id):
        raise Stale
    req = json.loads(_read(fd, key + ".json", 32768))
    if (not isinstance(req, dict) or req.get("version") != VERSION or req.get("key") != key
            or req.get("id") != request_id or req.get("agent") not in AGENTS
            or not all(type(req.get(k)) in (float, int) for k in ("at", "until"))
            or not req["at"] <= time.time() < req["until"] <= req["at"] + WAIT_MAX
            or not re.fullmatch(r"[0-9a-f]{64}", str(req.get("secret")))
            or type(req.get("hook_pid")) is not int or req["hook_pid"] <= 0
            or not all(isinstance(req.get(k), str) and req[k].isprintable() and req[k].strip()
                       for k in ("tool", "what", "cwd"))):
        raise Stale
    os.kill(req["hook_pid"], 0)
    return req


def _taken(fd, key):
    """Whether another hook of this pane still has its request here, also when it was answered and that hook has not read the answer yet."""
    try:
        req = json.loads(_read(fd, key + ".json", 32768))
        os.kill(req["hook_pid"], 0)
        return time.time() < req["until"] + HOOK_LOCK_S
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return False


def _choice(fd, name, req):
    """The decision that waits for this record, '' when there is none. A file made for anything else goes."""
    try:
        reply = _read(fd, name, 128)
    except FileNotFoundError:
        return ""
    except (OSError, ValueError):
        reply = b""
    choice = next((c for c in ("allow", "deny") if hmac.compare_digest(reply, seal(req, c))), "")
    if not choice:
        _remove(fd, name)
    return choice


def seal(req, decision):
    """What an answer file must hold: the decision over the whole record, keyed with the secret its hook put in it. A file that only has the right name, or the
    public id, decides nothing. Any program of yours can read that secret too: this stops accidents and single commands, not a hostile program (SECURITY.md)."""
    words = json.dumps([decision, req], sort_keys=True, ensure_ascii=True).encode()
    return f"{decision} {hmac.new(bytes.fromhex(req['secret']), words, 'sha256').hexdigest()}\n".encode()


def nobody():
    """'' when a person runs this program: it has a kitty pane's own terminal, in front, and no agent between it and that kitty. Else why not.
    A script, a service, `setsid`, `script` or an agent's shell has none of that."""
    import kittymux_agents
    try:
        mine, _group, front = _tty(os.getpid())
        if mine and front == os.getpgrp():
            pid = os.getpid()
            while pid > 1:
                with open(f"{PROC}/{pid}/cmdline", "rb") as f:
                    if pid != os.getpid() and kittymux_agents.agent_in(f.read().decode(errors="replace").rstrip("\0").split("\0")):
                        return "an agent started this. An agent cannot allow its own request"
                if _kept(pid, mine):
                    return ""
                # A card is a copy of a waiting program that may have ended since; it knows the kitty it belongs to (kittymux_warm._card).
                parent = os.getppid() if pid == os.getpid() else _tty(pid, parent=True)
                try:
                    kitty = os.path.basename(os.readlink(f"{PROC}/{parent}/exe")).removesuffix(" (deleted)") in ("kitty", ".kitty-wrapped")
                except OSError:
                    kitty = False                 # another user's program: not your kitty
                if kitty and _tty(parent)[0] != mine:
                    return "" if _tty(pid)[0] == mine else OUTSIDE
                pid = parent
    except (OSError, ValueError, IndexError):
        pass
    return OUTSIDE


def _kept(pid, terminal):
    """Whether this is the program of a tab kept in Rex that a kitty pane shows now: it is Rex's child, and its viewer is kitty's (kittymux_kept)."""
    import kittymux_kept
    view = next((v for v in kittymux_kept.views() if v["pid"] == pid and v["alive"] and v["shown"]), None)
    if view is None or _tty(pid)[0] != terminal:
        return False
    return os.path.basename(os.readlink(f"{PROC}/{_tty(view['viewer'], parent=True)}/exe")).removesuffix(" (deleted)") in ("kitty", ".kitty-wrapped")


def _tty(pid, parent=False):
    """(its terminal, its process group, the group in front there), or its parent."""
    with open(f"{PROC}/{pid}/stat", encoding="utf-8", errors="replace") as f:
        row = f.read().rpartition(")")[2].split()
    return int(row[1]) if parent else (int(row[4]), int(row[2]), int(row[5]))


def submit(directory, key, decision, shown, *, asked=False, dry=False):
    """Answer the request somebody read: `shown` is its whole record, and it is compared with the one that waits now under the lock that publishes the answer.
    Once. An Allow needs a person at a kitty pane (`nobody`), or `asked`: the desktop dialog they just said yes to. True is not a receipt from the agent."""
    if decision not in ("allow", "deny") or not isinstance(shown, dict):
        raise Stale
    if decision == "allow" and not (asked or dry) and (why := nobody()):
        raise Refused(why)
    with locked(directory) as fd:
        if _current(fd, key, str(shown.get("id"))) != shown:
            raise Stale
        if dry:
            try:
                os.stat(key + ".answer", dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                return True
            raise Stale
        _publish(fd, key + ".answer", seal(shown, decision))
    return True


def pending(state_dir, key, *, wait=0.25):
    """The request a hook holds for this pane now, or None."""
    try:
        with locked(Path(state_dir) / "asks", wait) as fd:
            return _current(fd, key, json.loads(_read(fd, key + ".json", 32768))["id"])
    except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
        return None


def held_id(state_dir, wid, agent, entry):
    """A blocking hook can leave the old spinner on screen. Never wait on a lock inside kitty."""
    if entry.get("status") == "waiting" and entry.get("hook_id"):
        held = pending(state_dir, f"w{os.getpid()}.{wid}", wait=0)
        if held and held["agent"] == agent and held["id"] == entry["hook_id"]:
            return held["id"]
    return None


def offer(state_dir, key):
    """{agent, request, menu, menu_fp, reply, state, question}: `request` is the live hook request (Allow and Deny), `menu` the one-time id of a request that only stands
    on the agent's screen (Deny, by Escape) and `menu_fp` its words as the inbox knows them, `reply` the id words for this pane must name; each '' or None when it is not possible now. Opening the pane always is.
    A notification cannot show every word of a request, so it only opens the pane."""
    out = {"agent": "", "request": pending(state_dir, key), "menu": "", "menu_fp": "", "reply": "", "state": "", "question": ""}
    try:
        with open(Path(state_dir) / "agents.json", encoding="utf-8") as f:
            row = next(r for r in json.load(f)["agents"] if r.get("key") == key and time.time() - r["published_at"] < 30)
        out.update(agent=row["agent"], state=row["state"], question=str(row.get("question") or ""))
        if out["request"] is None:
            out.update({k: row[k + "_id"] for k in ("menu", "reply") if re.fullmatch(ID, row.get(k + "_id") or "")},
                       menu_fp=str(row.get("menu_fp") or ""))
    except (OSError, ValueError, TypeError, KeyError, StopIteration, AttributeError):
        pass
    if out["request"]:
        out["agent"] = out["request"]["agent"]
    return out


def presence(state_dir, pid, windows):
    """Tell the hooks of this kitty which of its panes you are looking at. Written by the scanner, on every focus change and pass, once answering from outside
    is on (`asks/` exists). A hook holds a request only while this is fresh and names another pane, so a prompt is never kept from someone in front of it."""
    directory = Path(state_dir) / "asks"
    if not directory.is_dir() or directory.is_symlink():
        return
    looking = str(next((w.id for w in windows if getattr(w, "is_focused", False)), 0))
    path = directory / f"{LOOKING}{pid}"
    try:
        if _read(None, path, 32) == looking.encode():
            os.utime(path, follow_symlinks=False)
            return
    except (OSError, Stale):
        pass                                      # the first time, the folder was cleared, or something else has that name
    try:
        with locked(directory) as fd:
            for old in os.listdir(fd):
                if old.startswith(LOOKING) and not os.path.exists("/proc/" + old[len(LOOKING):]):
                    _remove(fd, old)
            _publish(fd, path.name, looking.encode(), replace=True)
    except (OSError, Stale):
        pass                                      # not written: the agent shows its own prompt


def _fresh(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISREG(info.st_mode) and 0 <= time.time() - info.st_mtime < FRESH_S


def _available(directory, pid, wid):
    """Someone can answer from outside, and nobody is looking at this pane: the kitty itself says which pane has the focus (`presence`)."""
    looking = directory / (LOOKING + pid)
    try:
        return _fresh(looking) and looking.read_text() != wid
    except OSError:
        return False


# Printable for Python, and still nothing on a screen, or what looks like a space and is none: fillers, joiners, variation selectors, an empty Braille cell.
_HIDDEN = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0\U000e0000-\U000e0fff]")
_RTL_WORD = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefe\U00010800-\U00010fff\U0001e800-\U0001efff]+")


def visible(text: str) -> str:
    """`text` with every character that would not show, or would turn the line around, written as ⟨U+202E⟩. Ask this before the text is wrapped."""
    if text.isascii() and text.isprintable():
        return text
    return "".join(c if c.isprintable() and not _HIDDEN.match(c) else f"⟨U+{ord(c):04X}⟩" for c in text)


def in_order(text: str) -> str:
    """One line for a painter, which reads right-to-left words together with what stands between them: each such word keeps to itself, so that the
    words and signs of a command stand in the order they run."""
    return "\u200e" + _RTL_WORD.sub("\\g<0>\u200e", text) if _RTL_WORD.search(text) else text


def _describe(payload, agent):
    tool, args = payload["tool_name"], payload["tool_input"]
    if not isinstance(args, dict) or payload.get("hook_event_name", "PermissionRequest") != "PermissionRequest":
        raise Stale
    if agent == "devin" and tool != "exec":
        raise Stale
    if (agent == "devin" and tool == "exec") or tool in ("Bash", "shell", "shell_command", "exec_command", "local_shell"):
        command = args["command"]
        if isinstance(command, list) and command and all(isinstance(a, str) for a in command):
            command = shlex.join(command)
        if not isinstance(command, str) or not command.strip() or "\0" in command:
            raise Stale
        # An escaped command is labelled, so a literal backslash-n is distinct from a newline.
        what = "Run: " + command if visible(command) == command else "Run (JSON): " + json.dumps(command)
        rest = {k: v for k, v in args.items() if k not in ("command", "description")}
    elif tool in ("Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch"):
        field = next(k for k in ("file_path", "notebook_path", "path") if args.get(k))
        what = tool + ": " + args[field]
        rest = {k: v for k, v in args.items() if k != field}
    else:
        raise Stale
    if rest:
        what += " " + json.dumps(rest, ensure_ascii=False)
    if len(what) > 2000:
        raise Stale(f"Request has {len(what)} characters after escaping. The card allows 2000. Answer in the pane.")
    if not what.isprintable():
        raise Stale
    what = visible(what)
    if len(what) > 2000:
        raise Stale("Request is too long with its hidden characters shown. Answer in the pane.")
    return tool, what


def _status(*args):
    try:
        subprocess.run([str(Path(__file__).resolve().parents[1] / "bin/mux-status"), *args],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
    except (OSError, subprocess.SubprocessError):
        pass


def _pane(directory=None, was=None):
    """(kitty, window) that show this agent. One kept in Rex outlives its pane (kittymux_kept): then it is the new one, once its kitty says what
    you look at, and `was` until then, while nothing else can be there. Shown outside kitty it has none, and its own prompt is the place."""
    if was and os.getenv("REX_BLOCK"):
        import kittymux_kept
        kittymux_kept.refresh(os.environ)
    now = os.getenv("KITTY_PID", ""), os.getenv("KITTY_WINDOW_ID", "")
    if not was or re.fullmatch(PANE, "w%s.%s" % now) and _fresh(directory / (LOOKING + now[0])):
        return now
    return now if os.path.exists(f"{PROC}/{was[0]}") else was


def run(agent, wait=45):
    pid, wid = _pane()
    key = f"w{pid}.{wid}"
    if agent not in AGENTS or not re.fullmatch(PANE, key):
        return
    directory = Path(os.environ["KITTYMUX_STATE"]) / "asks"
    if directory.is_symlink() or not _available(directory, pid, wid):
        return
    wait = int(os.getenv("MUX_ASK_WAIT", wait))
    if not 1 <= wait <= WAIT_MAX:
        return
    def timeout(*_):
        raise Stale
    signal.signal(signal.SIGALRM, timeout)
    signal.alarm(2)
    raw = sys.stdin.buffer.read(2_000_001)
    signal.alarm(0)
    if len(raw) > 2_000_000:
        return
    payload = json.loads(raw)
    try:
        tool, what = _describe(payload, agent)
    except Stale as why:
        if str(why):
            _status("--msg", str(why), "waiting")
        return
    cwd = payload.get("cwd", os.getcwd())
    if not isinstance(cwd, str) or not cwd.isprintable() or not cwd.startswith("/") or len(cwd) > 2000:
        return
    until = time.time() + wait
    while True:                                   # one request of a pane at a time: a second one waits for its turn and never replaces the first
        with locked(directory, HOOK_LOCK_S) as fd:
            pid, wid = _pane(directory, (pid, wid))
            key, now = f"w{pid}.{wid}", time.time()
            request, answer = key + ".json", key + ".answer"
            if now >= until or not _available(directory, pid, wid):
                return
            if not _taken(fd, key):
                req = dict(version=VERSION, id=secrets.token_hex(8), secret=secrets.token_hex(32), key=key, agent=agent, tool=tool, what=what, cwd=cwd,
                           at=now, until=until, hook_pid=os.getpid())
                _remove(fd, answer)
                _publish(fd, request, json.dumps(req).encode(), replace=True)
                break
        time.sleep(0.2)
    try:
        _status("--msg", f"kirx-ask:{req['id']} Allow {tool}?", "waiting")
        choice = ""
        while not choice:
            time.sleep(0.2)
            with locked(directory, HOOK_LOCK_S) as fd:
                if json.loads(_read(fd, request, 32768)) != req:
                    return
                choice = _choice(fd, answer, req)
                there = (pid, wid) if choice else _pane(directory, (pid, wid))
                moved = there != (pid, wid)
                if moved and _taken(fd, "w%s.%s" % there):
                    _remove(fd, request)          # another one waits there, and where this one is shown now is not its pane: the agent asks itself
                    return
                if moved:
                    old, (pid, wid) = request, there
                    key = f"w{pid}.{wid}"
                    request, answer, req = key + ".json", key + ".answer", {**req, "key": key}
                    _remove(fd, answer)
                    _publish(fd, request, json.dumps(req).encode(), replace=True)
                    _remove(fd, old)
                if not choice and (time.time() >= until or not _available(directory, pid, wid)):
                    _remove(fd, request)          # in the step that found no answer, so none can be accepted and then lost
                    return
            if moved:
                _status("--msg", f"kirx-ask:{req['id']} Allow {tool}?", "waiting")
        _status("working")                         # a refused agent goes on too: its turn is not over
        if agent == "devin":
            print(json.dumps({"decision": "approve" if choice == "allow" else "block"}))
        else:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": choice}}}))
    finally:
        with locked(directory, HOOK_LOCK_S) as fd:
            try:
                current = json.loads(_read(fd, request, 32768))
            except FileNotFoundError:
                current = None
            if current == req:
                _remove(fd, request)
                _remove(fd, answer)


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))         # bin/mux-ask starts Python without it
    try:
        run(sys.argv[1], *sys.argv[2:3])
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError, StopIteration, subprocess.SubprocessError):
        pass  # No decision: let the agent show its own prompt.
