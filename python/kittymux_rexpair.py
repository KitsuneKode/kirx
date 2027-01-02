"""The way to a machine that Rex is paired with: Rex's own encrypted connection, direct or through its relay, without ssh.

`rex` makes it, and is given the name the machine has in the person's own `rex hosts`. What Rex stores to reach it is a secret: it is never
parsed, printed or kept here, and since Rex puts it in its error messages, what Rex says is read for a few known words and dropped.

`rex __internal dial-stdio` only reaches servers on this computer, so a forward carries the link: a Unix socket here that leads to the
server's own socket there. The forward needs a session on that server, whose windows never show it."""
import contextlib
import ctypes
import json
import os
import signal
import subprocess
import sys
import threading
import time

import kittymux_layout
import kittymux_rex as rex
import kittymux_rexattach as RA
import kittymux_rexlink as link
import kittymux_rexssh as ssh
import kittymux_rexstdio as stdio

PATIENCE = 12                   # seconds. The first try goes through a relay and may have to look for one
GONE = 3                        # the exit status of `rex` for a session that is not there
NO_SSH = "no-ssh"               # a folder whose `ssh` always fails: Rex must not sign in behind our back when its own connection fails
_UNPAIRED = ("hasn't paired", "has not paired")


def unlinked(why, state=link.REFUSED):
    return ssh.Unlinked(ssh.Link(state, None, why))


def label(host):
    """The name `rex -S` finds this machine by, and only this one."""
    client = rex.Client.discover()
    if client is None:
        raise unlinked("Install Rex on this computer first.")
    hosts, host_id = client.hosts(), ssh.paired(host)
    found = next((name for hid, name, _ in hosts if hid == host_id), None)
    if found is None:
        raise unlinked(f"{ssh.name(host)} is not in your Rex hosts any more.")
    if sum(name.casefold() == found.casefold() for _, name, _ in hosts) > 1:
        raise unlinked(f"Two machines are called {ssh.name(host)}. Rename one in Rex.")
    if not plain(found):
        raise unlinked(f"Rex reads the name {ssh.name(host)} as an address. Rename it in Rex.")
    return found


def plain(name):
    """Rex takes a value with a port or a scheme for an address, and a path for a socket."""
    return ":" not in name and not name.startswith("/") and name.isprintable()


def environment(host):
    """Rex with no ssh to fall back on: kirX has its own way there, which signs in once and can ask the person."""
    folder = os.path.join(os.path.dirname(ssh.socket_path(host)), NO_SSH)
    os.makedirs(folder, 0o700, exist_ok=True)
    with contextlib.suppress(FileExistsError):
        os.symlink("/bin/false", os.path.join(folder, "ssh"))
    env = rex.Client.env()
    return dict(env, PATH=folder + os.pathsep + env.get("PATH", os.defpath))


def command(name, *words):
    return [rex.Client.discover().binary, "--autostart=false", f"--timeout={PATIENCE}s", f"--server={name}", *words]


def failed(said, host):
    """Why Rex could not reach it, from its error message, which itself goes no further."""
    at = ssh.name(host)
    if any(words in said for words in _UNPAIRED):
        return unlinked(f"This computer is not paired with {at} any more. Run rex pair there.")
    return unlinked(f"Cannot reach {at}.", link.LOST)


def ask(host, name, method, payload=None):
    """One question to the server there, through a connection of its own."""
    try:
        done = subprocess.run(command(name, "api", "call", method, json.dumps(payload or {})), env=environment(host), stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=PATIENCE + 3, start_new_session=True)
    except subprocess.TimeoutExpired:
        raise unlinked(f"No answer from {ssh.name(host)}.", link.LOST) from None
    if done.returncode:
        raise failed(done.stderr.decode("utf-8", "replace"), host)
    try:
        answer = json.loads(done.stdout)
    except (ValueError, RecursionError):
        answer = None
    if not isinstance(answer, dict):
        raise unlinked(f"Rex on {ssh.name(host)} sent something kirX cannot read.")
    return answer


def server_socket(host, name):
    """The server's own socket on that machine."""
    for item in rex._objects(ask(host, name, "server.status").get("listeners")):
        found = item.get("endpoint")
        if isinstance(found, str) and found.startswith("unix://") and stdio.PATH.fullmatch(found[7:]):
            return found[7:]
    raise unlinked(f"Rex on {ssh.name(host)} has no usable Unix socket.")


def some_session(host, name):
    """A session for the forward to be in. A server without one gets the session that opening it would make anyway."""
    for item in rex._objects(ask(host, name, "session.list").get("sessions")):
        if rex.valid_session_id(item.get("session_id")):
            return item["session_id"]
    import kittymux_rexclient as RC
    made = ask(host, name, "session.create", {"initial_windows": [{"layout": RC._shell_layout("")}]}).get("session_id")
    if not rex.valid_session_id(made):
        raise unlinked(f"Rex on {ssh.name(host)} sent something kirX cannot read.")
    return made


def _with_us():
    """In the new process: when the keeper is killed, the forward ends too and takes its block away."""
    if sys.platform == "linux":
        ctypes.CDLL(None).prctl(1, signal.SIGTERM, 0, 0, 0)


class Forward:
    """`rex forward new`, for as long as the link lives."""

    def __init__(self, host, name, far, session):
        self.path = ssh.socket_path(host)
        ssh.forget(host, "sock")
        args = command(name, "forward", "new", "-s", session, "-L", f"{self.path}:{far}")
        self.process = subprocess.Popen(args, env=environment(host), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                        preexec_fn=_with_us)
        end = time.monotonic() + PATIENCE + 3
        try:
            while not os.path.exists(self.path):          # Rex says nothing when it is ready. This lasts as long as connecting does
                if self.process.poll() is not None:
                    said = self.process.stderr.read().decode("utf-8", "replace")
                    raise SessionGone() if self.process.returncode == GONE else failed(said, host)
                if time.monotonic() > end:
                    raise unlinked(f"No answer from {ssh.name(host)}.", link.LOST)
                time.sleep(.01)
        except BaseException:
            self.close()
            raise
        threading.Thread(target=self._discard, daemon=True).start()

    def _discard(self):
        """What it says later would fill the pipe, and then it would stop."""
        with contextlib.suppress(OSError, ValueError):
            while self.process.stderr.read(4096):
                pass

    @property
    def moved(self):
        """It ended because its session did, and the machine is still there."""
        return self.process.poll() == GONE

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()


class SessionGone(Exception):
    pass


def open_road(host, path, session):
    """Is the forward on a connection anybody on the network could read? Rex tries every address it has for the machine, one after the other,
    and the person may have saved a plain one next to the pairing. Only then is there something to ask."""
    saved = next((entry for entry in rex.Client.discover().saved() if entry[0] == ssh.paired(host)), None)
    if not saved or not any(map(rex._plain, saved[2])):
        return False
    control = RA.RexControl(RA.Endpoint(path=path))
    try:
        blocks = rex._objects(control.call("session.list_blocks", {"session_id": session}).get("blocks"))
        owners = {b.get("owner") for b in blocks if f"{path}:" in str(b.get("label"))}
        clients = rex._objects(control.call("client.list", {}).get("clients"))
        return any(rex._dict(c.get("principal")).get("transport") == "tcp" for c in clients if c.get("client_id") in owners)
    finally:
        control.ws.close()


def connect(host):
    """The control connection to the server there. What was learned the last time saves the questions: then one connection is enough."""
    name = label(host)
    known = os.path.join(kittymux_layout.state_dir(), "rex-" + os.path.basename(ssh._file(host, "pair")))
    try:
        with open(known, encoding="utf-8") as f:
            far, session = json.loads(f.read(400))
        if not (stdio.PATH.fullmatch(far) and rex.valid_session_id(session)):
            raise ValueError
        return _through(host, name, far, session)
    except (ssh.Unlinked, RA.ProtocolError):
        raise
    except (OSError, ValueError, TypeError, SessionGone):
        pass                                             # never connected, or its server or session is another one now
    far, session = server_socket(host, name), some_session(host, name)
    try:
        control = _through(host, name, far, session)
    except (OSError, SessionGone) as err:
        if isinstance(err, ssh.Unlinked):
            raise
        raise unlinked(f"Connection to {ssh.name(host)} lost.", link.LOST) from None
    os.makedirs(os.path.dirname(known), exist_ok=True)
    ssh._write(known, [far, session])
    return control


def _through(host, name, far, session):
    forward = Forward(host, name, far, session)
    try:
        control = RA.RexControl(RA.Endpoint(path=forward.path), early=True)
        if open_road(host, forward.path, session):
            control.ws.close()
            raise unlinked(rex.only_plain(ssh.name(host)))
    except BaseException as err:
        forward.close()
        if isinstance(err, RA.ProtocolError):
            raise unlinked(getattr(err, "short", "The server did not accept kirX.")) from None
        raise
    control.listener = forward
    return control
