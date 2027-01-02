"""The way to a Rex server over ssh: one ssh connection per machine, for every pane, list, command and forward.

The system's ssh carries it, signed in once: it asks its questions itself, in the person's own terminal. kirX never sees an answer,
never turns the host key check off and writes nothing in ~/.ssh. Rex has the list of machines. Rex's own way, `rex -S ssh://...`,
signs in again for every command, which takes seconds on a far machine.

For other code: `open_link` (the local socket), `state` (how the link is, and when it was last heard), `configure` (a command to run
before every connection, a command that wakes the machine, and ssh options), `let_go`. The process that keeps a link is
kittymux_rexkeep.py."""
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
from typing import NamedTuple

import kittymux_rexlink as link

FAR = 0.15                      # seconds there and back. From here on a person notices
PATIENCE = 30                   # for a try that cannot ask anybody anything
# Nothing here can switch the host key check off.
OPTIONS = frozenset({"CertificateFile", "ConnectTimeout", "HostKeyAlias", "HostName", "IdentitiesOnly", "IdentityAgent",
                     "IdentityFile", "Port", "ProxyCommand", "ProxyJump", "User"})
_ADDRESS = re.compile(r"ssh://(?:[\w.+~-]+@)?([a-z0-9][\w.-]*)(?::\d{1,5})?/?", re.ASCII | re.IGNORECASE)


class Link(NamedTuple):
    state: str                  # one of kittymux_rexlink
    heard: float | None         # the time.time() of the last answer. Rex itself needs up to 90 s to notice silence, so count from here
    why: str                    # one sentence for the person. Plain ASCII
    act: str = ""               # what only the person can do about it: Wake, Answer or Connect

    @property
    def waits(self):
        """Trying again without the person is useless, or would wake a machine that may sleep."""
        return bool(self.act) or self.state == link.RESTING


class Unlinked(OSError):
    def __init__(self, found):
        super().__init__(found.why)
        self.found = found


def is_address(server):
    return isinstance(server, str) and bool(_ADDRESS.fullmatch(server))


def name(host):
    return _ADDRESS.fullmatch(host)[1][:24]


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
    return os.path.join(base, "kirx-rex", hashlib.sha256(host.rstrip("/").encode()).hexdigest()[:24] + "." + kind)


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
    if there:
        return path
    _private_folder(host)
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
        wake = settings(host).get("wake")
        if wake and found.state == link.ASLEEP:
            run(wake, 120)
        try:
            _start(host)
        except Unlinked as err:
            if not (ask and err.found.act):
                raise
            sign_in(host)
            _start(host)
    return path


def rows(host):
    """What is running there, as the link's process last wrote it: {"sessions", "views", "blocks", "lag"}."""
    try:
        with open(_file(host, "rows"), encoding="utf-8") as f:
            found = json.load(f)
        return found if isinstance(found, dict) and os.path.exists(socket_path(host)) else {}
    except (OSError, ValueError):
        return {}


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


def let_go(host, to=link.LET_GO, why="Link closed."):
    """End the link, so that the machine may sleep. Panes stay, and connect again when the person asks."""
    with open(_file(host, "lock"), "a+") as lock:
        lock.seek(0)
        pid = lock.read().strip()
        end = Link(to, state(host).heard, why, "" if to == link.RESTING else "Connect")
        if _free(lock):
            _write(_file(host, "json"), end)
            return hang_up(host)                                             # its keeper was killed, but ssh stayed
        _write(_file(host, "bye"), end)
        os.kill(int(pid), signal.SIGTERM)
        end = time.monotonic() + 5
        while os.path.exists(f"/proc/{pid}") and time.monotonic() < end:
            time.sleep(.02)


def settings_file():
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "kittymux", "rex-ssh.json")


def settings(host):
    """{"options": {...}, "before": [...], "wake": [...]} for this machine. The file runs commands, so only its owner may write it."""
    try:
        with open(settings_file(), encoding="utf-8") as f:
            about = os.fstat(f.fileno())
            if about.st_uid != os.getuid() or about.st_mode & 0o022:
                raise ValueError("others can change it")
            found = json.load(f).get(host.rstrip("/"), {})
        return _checked(**found)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError, AttributeError) as err:
        raise Unlinked(Link(link.REFUSED, None, "Check kirX's rex-ssh.json.", "Answer")) from err


def _checked(options=None, before=None, wake=None):
    for key, value in (options or {}).items():
        if key not in OPTIONS or not isinstance(value, str) or not value.isprintable() or '"' in value:
            raise ValueError(f"{key} cannot be set here")
    for command in (before, wake):
        if command is not None and not (isinstance(command, list) and command and all(isinstance(a, str) for a in command)):
            raise ValueError("a command is a list of words")
    return {k: v for k, v in (("options", options), ("before", before), ("wake", wake)) if v}


def configure(host, **values):
    """Set options, before and wake for one machine. Without any, forget it. Never touches ~/.ssh."""
    values, path = _checked(**values), settings_file()
    settings(host)                                                           # refuses a file that is not ours to trust
    os.makedirs(os.path.dirname(path), 0o700, exist_ok=True)
    try:
        with open(path, encoding="utf-8") as f:
            every = json.load(f)
    except FileNotFoundError:
        every = {}
    every.pop(host.rstrip("/"), None)
    _write(path, {**every, **({host.rstrip("/"): values} if values else {})})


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


def _held(host):
    try:
        with open(_file(host, "lock")) as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return False
    except BlockingIOError:
        return True
    except OSError:
        return False


def run(argv, limit):
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, timeout=limit).returncode
    except (OSError, subprocess.SubprocessError):
        return 127


def at_prompt():
    """Somebody typed this command in a terminal and waits for it. A program that draws its own screen reads keys raw."""
    try:
        return os.tcgetpgrp(0) == os.getpgrp() and bool(termios.tcgetattr(0)[3] & termios.ICANON)
    except (OSError, termios.error):
        return False


def _start(host):
    """Start the process that keeps the link, and stay until it is up or has failed."""
    keeper = subprocess.Popen(["python3", os.path.join(os.path.dirname(os.path.realpath(__file__)), "kittymux_rexkeep.py"), host],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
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
        return Link(link.REFUSED, None, f"{at} has another host key now. Check why.", "Answer")
    if "host key verification failed" in said:
        return Link(link.REFUSED, None, f"{at} has a host key to check.", "Answer")
    if "permission denied" in said or "authentication fail" in said:
        return Link(link.REFUSED, None, f"{at} did not accept the login.", "Answer")
    if "connection refused" in said:
        return Link(link.REFUSED, None, f"{at} refuses ssh.")
    return Link(link.LOST, None, f"Cannot reach {at}.")


def unanswered(said, host):
    """What the far side printed instead of its server's status."""
    at = name(host)
    if "not found" in said or "no such file" in said.lower():
        return Link(link.REFUSED, None, f"Rex is not installed on {at}.")
    return Link(link.REFUSED, None, f"Rex is not running on {at}.")


# --- the system's ssh ----------------------------------------------------------------------------------------------------


def sign_on(host, ask=False, **kw):
    """Start the one connection. It goes to the background once it is signed in, and everything else travels in it."""
    mine = settings(host)
    if (first := mine.get("before")) and run(first, PATIENCE):
        raise Unlinked(Link(link.REFUSED, state(host).heard, f"The command before {name(host)} failed."))
    options = [f'-o{key}="{value}"' if "File" in key else f"-o{key}={value}" for key, value in mine.get("options", {}).items()]
    if not ask:                                                              # nobody is there to answer
        options.append("-oBatchMode=yes")
    return subprocess.run(["ssh", *options, "-fN", "-oControlMaster=yes", "-oControlPath=" + _file(host, "ssh"), "-oControlPersist=no",
                           "-oClearAllForwardings=yes", "-oRemoteCommand=none", "-oStreamLocalBindMask=0177", "-oStreamLocalBindUnlink=yes",
                           "--", host.rstrip("/")], **kw).returncode == 0


def inside(host, *words, command=()):
    """An ssh command that travels in it. It never makes a connection of its own."""
    return ["ssh", "-oControlPath=" + _file(host, "ssh"), "-oControlMaster=no", "-oProxyCommand=false", "-oBatchMode=yes", "-oRemoteCommand=none",
            *words, "--", host.rstrip("/"), *command]


def hang_up(host):
    if _accepts(_file(host, "ssh")):
        subprocess.run(inside(host, "-O", "exit"), stdin=subprocess.DEVNULL, capture_output=True, timeout=3)
    forget(host, "sock", "ssh", "line", "rows", "rows.new", "bye")


def sign_in(host):
    """ssh has this terminal to itself: it asks, the person answers. kirX only hears whether it worked."""
    with open("/dev/tty", "w") as screen:
        print(f"Sign in to {name(host)}. These questions come from ssh.", file=screen, flush=True)
        old = termios.tcgetattr(0)
        plain = termios.tcgetattr(0)
        plain[0] |= termios.ICRNL
        plain[1] |= termios.OPOST | termios.ONLCR
        plain[3] |= termios.ICANON | termios.ECHO | termios.ISIG
        try:
            termios.tcsetattr(0, termios.TCSANOW, plain)                     # a pane that waited reads its keys raw
            if not sign_on(host, True, stdout=screen, stderr=screen):
                raise Unlinked(Link(link.REFUSED, state(host).heard, f"ssh could not sign in to {name(host)}.", "Answer"))
        finally:
            termios.tcsetattr(0, termios.TCSANOW, old)


def main(argv):
    """`HOST ask|quiet [BLOCK]` is open_link for native/rex-attach. One line: the socket's path and the block's session, if it is known,
    or what went wrong."""
    signal.pthread_sigmask(signal.SIG_SETMASK, ())             # native/rex-attach blocks some, and Ctrl+C must reach ssh
    front = os.getpgrp()
    ask = argv[1] == "ask"
    try:
        if ask:                                                # Ctrl+C at a question is for ssh, not for the pane
            signal.signal(signal.SIGTTOU, signal.SIG_IGN)
            os.setpgid(0, 0)
            os.tcsetpgrp(0, os.getpgrp())
        print(open_link(argv[0], ask), rows(argv[0]).get("blocks", {}).get(argv[2], "") if argv[2:] else "", sep="\t")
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
