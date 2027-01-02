"""The way to a Rex server on another machine: one link per machine, for every pane, list, command and forward.

The system's ssh carries it: it asks its questions itself, in the person's own terminal. kirX never sees an answer,
never turns the host key check off and writes nothing in ~/.ssh. Rex has the list of machines. Rex's own way, `rex -S ssh://...`,
signs in again for every command, which takes seconds on a far machine. A machine that is paired with this computer needs no ssh:
kittymux_rexpair carries its link, and ssh is what remains when that fails and the machine has such an address too.

For other code: `open_link` (the local socket), `state` (how the link is, and when it was last heard), `let_go`. The process that keeps
a link is kittymux_rexkeep.py."""
import fcntl
import hashlib
import json
import os
import re
import select
import signal
import socket
import stat
import subprocess
import sys
import termios
import time
import unicodedata
from typing import NamedTuple
from urllib.parse import quote, unquote

import kittymux_rexlink as link

FAR = 0.15                      # seconds there and back. From here on a person notices
TERMINAL = "com.superlogical.terminal"
PATIENCE = 30                   # for a try that cannot ask anybody anything
PERSIST = 60                    # ssh ends by itself this long after the last thing that used it: nobody else may be left to end it
_ADDRESS = re.compile(r"ssh://(?:[\w.+~-]+@)?([a-z0-9][\w.-]*)(?::\d{1,5})?/?", re.ASCII | re.IGNORECASE)
# Ours, for a machine that Rex is paired with: its id in the person's `rex hosts` and the name it had. Rex's own address for it stays in Rex.
_PAIRED = re.compile(r"paired://([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})/([\w.~%-]{1,800})", re.ASCII)


class Link(NamedTuple):
    state: str                  # one of kittymux_rexlink
    heard: float | None         # the time.time() of the last answer. Rex itself needs up to 90 s to notice silence, so count from here
    why: str                    # one sentence for the person. Plain ASCII
    act: str = ""               # what only the person can do about it: Wake, Answer or Connect

    @property
    def waits(self):
        """Trying again without the person is useless, or would wake a machine that may sleep."""
        return bool(self.act)


class Unlinked(OSError):
    def __init__(self, found):
        super().__init__(found.why)
        self.found = found


def is_address(server):
    """A machine that a link leads to."""
    return isinstance(server, str) and bool(_ADDRESS.fullmatch(server) or _PAIRED.fullmatch(server))


def paired(host):
    """The id of the machine in `rex hosts`, when Rex is paired with it."""
    found = _PAIRED.fullmatch(host)
    return "host:" + found[1] if found else ""


def paired_address(host_id, label):
    return f"paired://{host_id.removeprefix('host:')}/{quote(label, safe='')}"


def name(host):
    """What a sentence calls it. Plain ASCII, like the sentence."""
    if found := _PAIRED.fullmatch(host):
        label = unicodedata.normalize("NFKD", unquote(found[2])).encode("ascii", "ignore").decode()
        return "".join(c for c in label if c.isprintable()).strip()[:24] or "That machine"
    return _ADDRESS.fullmatch(host)[1][:24]


def destination(host):
    """Where ssh goes for this machine: nowhere ("") for a paired one without such an address."""
    if not (host_id := paired(host)):
        return host.rstrip("/")
    import kittymux_rex as rex
    client = rex.Client.discover()
    saved = next((found for hid, _, found in client.hosts() if hid == host_id), ()) if client else ()
    return next((a.rstrip("/") for a in saved if _ADDRESS.fullmatch(a)), "")


def socket_path(host):
    """Where the link to this machine is, when there is one."""
    return _file(host, "sock")


def reach(server):
    """The address a `rex` command should be given: the link's own socket, for a machine behind ssh."""
    return "unix://" + socket_path(server) if is_address(server) else server


def _file(host, kind):
    if not is_address(host):
        raise ValueError("not an ssh:// address")
    base = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    key = paired(host) or host.rstrip("/")               # a paired machine keeps its link when it gets another name
    return os.path.join(base, "kirx-rex", hashlib.sha256(key.encode()).hexdigest()[:24] + "." + kind)


def _private_folder(host):
    folder = os.path.dirname(_file(host, "sock"))
    os.makedirs(folder, 0o700, exist_ok=True)
    found = os.lstat(folder)
    if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid() or found.st_mode & 0o077:
        raise Unlinked(Link(link.REFUSED, None, "The folder for links is not private."))


def forget(host, *kinds):
    for kind in kinds:
        try:
            os.unlink(_file(host, kind))
        except FileNotFoundError:
            pass


def _write(path, value, raw=False):
    fd = os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with open(fd, "w", encoding="utf-8") as f:
        f.write(value if raw else json.dumps(value))
    os.replace(path + ".new", path)


# --- what the other code asks --------------------------------------------------------------------------------------------


def state(host):
    """How the link is, without touching the network."""
    try:
        with open(_file(host, "json"), encoding="utf-8") as f:
            found = Link(*json.load(f))
    except (OSError, ValueError, TypeError):
        return Link(link.LET_GO, None, "Not connected.")
    if found.state == link.LINKED and not _held(host):
        return found._replace(state=link.LOST, why="Connection lost.")        # whoever kept it was killed
    return found


def linked(host):
    """Opening something there needs no new connection."""
    return _accepts(_file(host, "line"))


def open_link(host, ask=False):
    """The path of the local socket, connecting first if need be. `ask`: a person is at this terminal and may answer ssh."""
    path, there = socket_path(host), linked(host)
    if ask and (not there or rows(host).get("lag", 0) >= FAR):
        with open("/dev/tty", "w") as screen:                                # the picture clears it
            print(f"Connecting to {name(host)}.", file=screen, end="\r\n")
    _private_folder(host)
    if there:
        return path
    with open(_file(host, "turn"), "w") as turn:
        try:
            fcntl.flock(turn, fcntl.LOCK_EX | (0 if ask else fcntl.LOCK_NB))
        except BlockingIOError:
            raise Unlinked(Link(link.LOST, state(host).heard, "Connecting.")) from None
        if linked(host):
            return path
        found = state(host)
        if found.waits and not ask:
            raise Unlinked(found)
        try:
            _start(host, turn)
        except Unlinked as err:
            if not (ask and err.found.act):
                raise
            sign_in(host)
            _start(host, turn)
    return path


def rows(host, kind="rows"):
    """Only the current keeper can vouch for a list, even when a dead keeper left its socket behind."""
    try:
        with open(_file(host, kind), encoding="utf-8") as f:
            found = json.load(f)
        return found if isinstance(found, dict) and _held(host, found.get("keeper", 0)) and os.path.exists(socket_path(host)) else {}
    except (OSError, ValueError):
        return {}


def find(host, query, partial=False):
    """The session and the terminal of this name, when the link knows them without asking: {} or what a pane is attached to."""
    found = rows(host)
    if partial and not found:
        # Before views and agent records arrive the keeper already knows session IDs.
        labels = rows(host, "names").get("labels", {})
        matches = [sid for sid, label in labels.items() if query in (sid, sid.partition(":")[2], label)]
        return {"session_id": matches[0]} if len(matches) == 1 else {}
    if session := found.get("blocks", {}).get(query):
        return {"session_id": session, "block_id": query}
    named = [s for s in found.get("sessions", ()) if query in (s["id"], s["id"].partition(":")[2], s["label"])]
    if len(named) != 1 or not (view := found["views"].get(named[0]["id"])):
        return {}
    window = next((w for w in view.get("windows") or () if w.get("window_id") == view.get("active_window_id")), {})
    block = window.get("focused_block_id")
    terminal = any(b.get("block_id") == block and b.get("creator_name") == TERMINAL for x in window.get("layers") or () for b in x.get("blocks") or ())
    return {"session_id": named[0]["id"], "block_id": block} if terminal else {}


class Line:
    """The link's own control connection, shared: a request costs one round trip and no handshake. It speaks like rexattach.WebSocket."""

    def __init__(self, host, ask):
        open_link(host, ask)
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(_file(host, "line"))
        self.data = b""

    def send(self, _, payload):
        self.sock.sendall(payload + b"\n")

    def message(self):
        line, end, rest = self.data.partition(b"\n")
        if not end:
            return None
        self.data = rest
        return 1, line

    def read(self):
        if not (more := self.sock.recv(65536)):
            raise ConnectionResetError("the link ended")
        self.data += more

    def receive(self, deadline):
        while (found := self.message()) is None:
            self.sock.settimeout(max(.001, deadline - time.monotonic()))
            self.read()
        return found

    def close(self, graceful=False):
        self.sock.close()


def use(host):
    """Hold this open for as long as the link is needed. The last one to close it lets the machine go, some minutes later."""
    file = open(_file(host, "use"), "w")
    fcntl.flock(file, fcntl.LOCK_SH)
    return file


def let_go(host):
    """End the link, so that the machine may sleep. Panes stay, and connect again when the person asks."""
    with open(_file(host, "lock"), "a+") as lock:
        lock.seek(0)
        pid = lock.read().strip()
        if _free(lock):
            _write(_file(host, "json"), Link(link.LET_GO, state(host).heard, "Link closed.", "Connect"))
            return hang_up(host)                                             # its keeper was killed, but ssh stayed
        os.kill(int(pid), signal.SIGTERM)
        end = time.monotonic() + 5
        while os.path.exists(f"/proc/{pid}") and time.monotonic() < end:
            time.sleep(.02)


# --- starting a link -----------------------------------------------------------------------------------------------------


def _accepts(path):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(1)
        try:
            sock.connect(path)
            return True
        except OSError:
            return False


def _free(lock):
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def _held(host, keeper=None):
    try:
        with open(_file(host, "lock")) as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return keeper is None or lock.read() == str(keeper)
            return False
    except OSError:
        return False


def at_prompt():
    """Somebody typed this command in a terminal and waits for it. A program that draws its own screen reads keys raw."""
    try:
        return os.tcgetpgrp(0) == os.getpgrp() and bool(termios.tcgetattr(0)[3] & termios.ICANON)
    except (OSError, termios.error):
        return False


def _start(host, turn):
    """Start the process that keeps the link, and stay until it is up or has failed. It holds the turn as long, also if we end first: a
    second pane must wait for that link and not start another."""
    keeper = subprocess.Popen(["python3", os.path.join(os.path.dirname(os.path.realpath(__file__)), "kittymux_rexkeep.py"), host, str(turn.fileno())],
                              pass_fds=[turn.fileno()], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
    with keeper.stdout:
        try:
            if not select.select([keeper.stdout], [], [], PATIENCE)[0]:
                raise Unlinked(Link(link.LOST, state(host).heard, f"No answer from {name(host)}."))
            answer = keeper.stdout.read()
        except BaseException:
            keeper.terminate()
            keeper.wait()
            raise
    if answer != b"ready":
        raise Unlinked(Link(*json.loads(answer)) if answer else Link(link.LOST, None, "The link did not start."))


def explain(said, host):
    """What ssh printed, as a Link."""
    said, at = said.lower(), name(host)
    if "is suspended" in said:
        return Link(link.ASLEEP, None, f"{at} is asleep.", "Wake")
    if "identification has changed" in said:
        return Link(link.REFUSED, None, f"{at} needs you to sign in. Its host key changed.", "Answer")
    if "host key verification failed" in said:
        return Link(link.REFUSED, None, f"{at} needs you to sign in. Check its host key.", "Answer")
    if "permission denied" in said or "authentication fail" in said:
        return Link(link.REFUSED, None, f"{at} did not accept the login.", "Answer")
    if "connection refused" in said:
        return Link(link.REFUSED, None, f"{at} refuses ssh.")
    return Link(link.LOST, None, f"Cannot reach {at}.")


def unanswered(said, host):
    """What the far side printed instead of its server's status."""
    at = name(host)
    said = said.lower()
    if "channel" in said or "administratively prohibited" in said or "exec request failed" in said:
        return refused(host)
    if "rex: not found" in said or "rex: command not found" in said or "rex: no such file" in said:
        return Link(link.REFUSED, None, f"Rex is not installed on {at}.")
    return Link(link.REFUSED, None, f"Rex is not running on {at}.")


def refused(host):
    return Link(link.REFUSED, None, f"{name(host)} refused the SSH connection type Rex needs.")


# --- the system's ssh ----------------------------------------------------------------------------------------------------


def master(host, ask=False, slot="ssh"):
    """Start a shared connection. It goes to the background once it is signed in, and everything else travels in it."""
    quiet = [] if ask else ["-oBatchMode=yes", "-oLogLevel=ERROR"]                               # nobody is there to answer
    check = "ask" if ask else "yes"
    return ["ssh", *quiet, f"-oStrictHostKeyChecking={check}", "-oUpdateHostKeys=no", "-fN",
            "-oControlMaster=yes", "-oControlPath=" + _file(host, slot), f"-oControlPersist={PERSIST}",
            "-oClearAllForwardings=yes", "-oRemoteCommand=none", "-oStreamLocalBindMask=0177", "-oStreamLocalBindUnlink=yes",
            "--", destination(host)]


def sign_on(host, ask=False, **kw):
    return subprocess.run(master(host, ask), **kw).returncode == 0


def inside(host, *words, command=(), slot="ssh"):
    """An ssh command that travels in it. It never makes a connection of its own, and does not read the person's settings: those are for
    the connection, and `-O forward` would open every forward they have for this machine, on both sides."""
    return ["ssh", "-F", "none", "-oControlPath=" + _file(host, slot), "-oControlMaster=no", "-oProxyCommand=false", "-oBatchMode=yes", "-oRemoteCommand=none",
            *words, "--", "kirx" if paired(host) else host.rstrip("/"), *command]


def hang_up(host):
    if _accepts(_file(host, "ssh")):
        subprocess.run(inside(host, "-O", "exit"), stdin=subprocess.DEVNULL, capture_output=True, timeout=3)
    forget(host, "sock", "ssh", "line", "rows", "rows.new", "names", "names.new")


def sign_in(host):
    """ssh has this terminal to itself: it asks, the person answers. kirX only hears whether it worked."""
    with open("/dev/tty", "w") as screen:
        print(f"Sign in to {name(host)}. These questions come from ssh.", file=screen, flush=True)
        old = termios.tcgetattr(0)
        plain = termios.tcgetattr(0)
        plain[0] |= termios.ICRNL
        plain[1] |= termios.OPOST | termios.ONLCR
        plain[3] |= termios.ICANON | termios.ECHO | termios.ISIG
        for key in (termios.VSUSP, termios.VQUIT):                           # a stopped or killed ssh would keep the terminal for good
            plain[6][key] = os.fpathconf(0, "PC_VDISABLE").to_bytes(1)
        try:
            termios.tcsetattr(0, termios.TCSANOW, plain)                     # a pane that waited reads its keys raw
            if not sign_on(host, True, stdout=screen, stderr=screen):
                raise Unlinked(Link(link.REFUSED, state(host).heard, f"ssh could not sign in to {name(host)}.", "Answer"))
        finally:
            termios.tcsetattr(0, termios.TCSANOW, old)


def stay():
    """Ctrl+Z and Ctrl+\\ do nothing while a pane connects: stopped, its program would wait for good."""
    for sig in (signal.SIGTSTP, signal.SIGQUIT):
        signal.signal(sig, signal.SIG_IGN)


def main(argv):
    """`HOST ask|quiet [NAME]` is open_link for native/rex-attach. One line: the socket's path, and the session and block of that name if
    they are known, or what went wrong."""
    signal.pthread_sigmask(signal.SIG_SETMASK, ())             # native/rex-attach blocks some, and Ctrl+C must reach ssh
    front = os.getpgrp()
    ask = argv[1] == "ask"
    try:
        if ask:                                                # Ctrl+C at a question is for ssh, not for the pane
            signal.signal(signal.SIGTTOU, signal.SIG_IGN)
            stay()
            os.setpgid(0, 0)
            os.tcsetpgrp(0, os.getpgrp())
        path = open_link(argv[0], ask)
        target = find(argv[0], argv[2], partial=argv[3:] == ["partial"]) if argv[2:] else {}
        print(path, target.get("session_id", ""), target.get("block_id", ""), sep="\t")
        return 0
    except Unlinked as err:
        print(err.found.state, err.found.act, err.found.why, sep="\t")
    except ValueError:
        print(link.REFUSED, "", "This ssh:// address cannot be used.", sep="\t")
    except KeyboardInterrupt:
        print(link.LET_GO, "Connect", "Not connected.", sep="\t")
    finally:
        if front != os.getpgrp():
            os.tcsetpgrp(0, front)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
