"""What an outside surface may do for an agent's pane, in one place: the card, notifications, the CLI and MCP all ask `offer`.

Allow and Deny go to one outstanding blocking permission hook per pane (`run`, bin/mux-ask) and name its request. A screen never authorizes an Allow.
Without a hook only Deny is left, by name too: Escape in the menu that shows that request (kittymux_reply.cancel). Words go through kittymux_reply as well."""
from contextlib import contextmanager
import fcntl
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
LOOKING = ".looking-"


class Stale(ValueError):
    """The hook is gone or this is no longer its request."""


@contextmanager
def locked(directory):
    # Lock the directory itself so publication, withdrawal and reply share one
    # stable inode. No lock is held while the human reviews the request.
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if os.fstat(fd).st_uid != os.getuid():
            raise Stale
        deadline = time.monotonic() + 0.25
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
    if (not isinstance(req, dict) or req.get("version") != 2 or req.get("key") != key
            or req.get("id") != request_id or req.get("agent") not in AGENTS
            or not all(type(req.get(k)) in (float, int) for k in ("at", "until"))
            or not req["at"] <= time.time() < req["until"] <= req["at"] + WAIT_MAX
            or type(req.get("hook_pid")) is not int or req["hook_pid"] <= 0
            or not all(isinstance(req.get(k), str) and req[k].isprintable() and req[k].strip()
                       for k in ("tool", "what", "cwd"))):
        raise Stale
    os.kill(req["hook_pid"], 0)
    return req


def submit(directory, key, decision, request_id, *, confirm=None, dry=False):
    """Recheck after confirmation and create once. A successful submit is not an agent receipt."""
    if decision not in ("allow", "deny"):
        raise Stale
    with locked(directory) as fd:
        req = _current(fd, key, request_id)
    if confirm and not confirm(key, decision, request_id, {k: req[k] for k in ("agent", "tool", "cwd", "what")}):
        return False
    with locked(directory) as fd:
        if _current(fd, key, request_id) != req:
            raise Stale
        if dry:
            try:
                os.stat(key + ".answer", dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                return True
            raise Stale
        _publish(fd, key + ".answer", f"{decision} {request_id}\n".encode())
    return True


def pending(state_dir, key):
    """The request a hook holds for this pane now, or None."""
    try:
        with locked(Path(state_dir) / "asks") as fd:
            return _current(fd, key, json.loads(_read(fd, key + ".json", 32768))["id"])
    except (OSError, ValueError, TypeError, KeyError, RecursionError, OverflowError):
        return None


def offer(state_dir, key):
    """{agent, request, menu, reply, state, question}: `request` is the live hook request (Allow and Deny), `menu` the id of a request that only stands on the agent's
    screen (Deny, by Escape), `reply` the id words for this pane must name; each '' or None when it is not possible now. Opening the pane always is.
    A notification cannot show every word of a request, so it only opens the pane."""
    out = {"agent": "", "request": pending(state_dir, key), "menu": "", "reply": "", "state": "", "question": ""}
    try:
        with open(Path(state_dir) / "agents.json", encoding="utf-8") as f:
            row = next(r for r in json.load(f)["agents"] if r.get("key") == key and time.time() - r["published_at"] < 30)
        out.update(agent=row["agent"], state=row["state"], question=str(row.get("question") or ""))
        if out["request"] is None:
            out.update({k: row[k + "_id"] for k in ("menu", "reply") if re.fullmatch(ID, row.get(k + "_id") or "")})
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
        if path.read_text() == looking:
            os.utime(path, follow_symlinks=False)
            return
    except OSError:
        pass                                      # the first time, or the folder was cleared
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


def _available(directory, pid, wid, asked=None):
    """Someone can answer from outside, and nobody is looking at this pane: kirX's card (the kitty says which pane has the focus, on every desktop), or a desktop
    answerer, which needs Hyprland to say so. `asked` remembers Hyprland's last word for a second while a request waits."""
    looking = directory / (LOOKING + pid)
    try:
        if _fresh(looking):
            return looking.read_text() != wid
    except OSError:
        pass
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") or not _fresh(directory / ".answerer"):
        return False
    asked = {} if asked is None else asked
    if time.monotonic() - asked.get("at", -9) >= 1:
        asked["free"] = _focus_is_elsewhere(pid)
        asked["at"] = time.monotonic()
    return asked["free"]


def _focus_is_elsewhere(pid):
    result = subprocess.run(["hyprctl", "-j", "activewindow"], stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=1, check=True)
    focused = json.loads(result.stdout).get("pid")
    return type(focused) is int and focused > 0 and str(focused) != pid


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
        if not isinstance(command, str) or not command.strip() or len(command) > 240:
            raise Stale
        what = "Run: " + command
        rest = {k: v for k, v in args.items() if k not in ("command", "description")}
    elif tool in ("Edit", "Write", "MultiEdit", "NotebookEdit", "apply_patch"):
        field = next(k for k in ("file_path", "notebook_path", "path") if args.get(k))
        what = tool + ": " + args[field]
        rest = {k: v for k, v in args.items() if k != field}
    else:
        raise Stale
    if rest:
        what += " " + json.dumps(rest, ensure_ascii=False)
    if not what.isprintable() or len(what) > 250:
        raise Stale
    return tool, what


def _status(*args):
    try:
        subprocess.run([str(Path(__file__).resolve().parents[1] / "bin/mux-status"), *args],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2)
    except (OSError, subprocess.SubprocessError):
        pass


def run(agent, wait=45):
    pid, wid = os.getenv("KITTY_PID", ""), os.getenv("KITTY_WINDOW_ID", "")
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
    tool, what = _describe(payload, agent)
    cwd = payload.get("cwd", os.getcwd())
    if not isinstance(cwd, str) or not cwd.isprintable() or not cwd.startswith("/") or len(cwd) > 2000:
        return
    now = time.time()
    rid = secrets.token_hex(8)
    req = dict(version=2, id=rid, key=key, agent=agent, tool=tool, what=what, cwd=cwd,
               at=now, until=now + wait, hook_pid=os.getpid())
    request, answer = key + ".json", key + ".answer"
    with locked(directory) as fd:
        os.fchmod(fd, 0o700)
        _remove(fd, answer)
        _publish(fd, request, json.dumps(req).encode(), replace=True)
    asked = {}
    try:
        _status("--msg", f"Allow {tool}?", "waiting")
        while time.time() < req["until"]:
            time.sleep(0.2)
            if not _available(directory, pid, wid, asked):
                return
            with locked(directory) as fd:
                if _current(fd, key, rid) != req:
                    return
                try:
                    reply = _read(fd, answer, 64)
                except FileNotFoundError:
                    continue
                match = re.fullmatch(rb"(allow|deny) ([0-9a-f]{16})\n?", reply)
                if not match:
                    _remove(fd, answer)
                    continue
                if match[2].decode() != rid:
                    continue
                choice = match[1].decode()
                _remove(fd, request)
                _remove(fd, answer)
            _status("working")                     # a refused agent goes on too: its turn is not over
            if agent == "devin":
                print(json.dumps({"decision": "approve" if choice == "allow" else "block"}))
                return
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                                     "decision": {"behavior": choice}}}))
            return
    finally:
        with locked(directory) as fd:
            try:
                current = json.loads(_read(fd, request, 32768))
            except FileNotFoundError:
                current = None
            if current == req:
                _remove(fd, request)
                try:
                    reply = _read(fd, answer, 64)
                    if re.fullmatch(rb"(allow|deny) " + rid.encode() + rb"\n?", reply):
                        _remove(fd, answer)
                except FileNotFoundError:
                    pass


if __name__ == "__main__":
    try:
        run(sys.argv[1], *sys.argv[2:3])
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError, StopIteration, subprocess.SubprocessError):
        pass  # No decision: let the agent show its own prompt.
