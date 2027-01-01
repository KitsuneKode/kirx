"""The process that keeps one link to a machine behind ssh. kittymux_rexssh starts it, one per machine.

It has one ssh connection and, inside it, one control connection to the Rex server there. Commands share that one (rexssh.Line).
From its events it writes down what is running there, for the sidebar and the palette, and tells the inbox about agents that wait
for you, also when no pane shows them. It notices silence, and lets the machine go when nobody uses it."""
import fcntl
import json
import os
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict

import kittymux_rex as rex
import kittymux_rexattach as RA
import kittymux_rexlink as link
import kittymux_rexssh as ssh
from kittymux_rexhold import read_clock, wake_clock

BEAT = 15                       # the machine is asked this often whether it still answers
SILENT = 20                     # without an answer for this long it is lost
AWOKEN = 5                      # the same, right after this computer slept
IDLE = 300                      # no pane, no forward and no working agent for this long: let the machine sleep
STATUS = 'exec "$SHELL" -lc "rex --autostart=false server status --json"'


class Stop(BaseException):
    """Not an Exception: what the inbox ignores must not include this."""


def _stop(*_):
    raise Stop()


def connect(host):
    """Sign in unless the person just did, put the far server's socket here, and say hello to it."""
    if not ssh._accepts(ssh._file(host, "ssh")):
        with tempfile.TemporaryFile() as errors:
            done = ssh.sign_on(host, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors, timeout=ssh.PATIENCE)
            errors.seek(0)
            if not done:
                raise ssh.Unlinked(ssh.explain(errors.read(8000).decode("utf-8", "replace"), host))
    known = ssh._file(host, "far")
    try:
        with open(known, encoding="utf-8") as f:
            return _forward(host, f.read())                                  # where it was last time: saves starting a shell there
    except OSError:
        pass
    out = subprocess.run(ssh.inside(host, command=[STATUS]), stdin=subprocess.DEVNULL, capture_output=True, timeout=ssh.PATIENCE)
    try:
        listeners = json.loads(out.stdout[out.stdout.index(b"{"):])["listeners"]      # a login shell may say hello first
        far = next(e["endpoint"][7:] for e in listeners if e["endpoint"].startswith("unix:///"))
    except (ValueError, KeyError, TypeError, StopIteration):
        raise ssh.Unlinked(ssh.unanswered(out.stderr.decode("utf-8", "replace"), host)) from None
    try:
        control = _forward(host, far)
    except OSError:
        raise ssh.Unlinked(ssh.Link(link.REFUSED, None, f"Rex is not running on {ssh.name(host)}.")) from None
    with open(known, "w", encoding="utf-8") as f:
        f.write(far)
    return control


def _forward(host, far):
    path = ssh.socket_path(host)
    ssh.forget(host, "sock")
    subprocess.run(ssh.inside(host, "-O", "forward", "-L", f"{path}:{far}"), stdin=subprocess.DEVNULL, capture_output=True, timeout=ssh.PATIENCE)
    try:
        return RA.RexControl(RA.Endpoint(path=path))
    except RA.ProtocolError as err:
        raise ssh.Unlinked(ssh.Link(link.REFUSED, None, getattr(err, "short", "The server did not accept kirX."))) from None
    except OSError:
        subprocess.run(ssh.inside(host, "-O", "cancel", "-L", f"{path}:{far}"), stdin=subprocess.DEVNULL, capture_output=True, timeout=ssh.PATIENCE)
        raise


class Desk:
    """The control connection, and everybody who waits for an answer from it."""

    def __init__(self, host, control):
        self.host, self.control = host, control
        self.waiting = {}                                # request id → what to do with the answer
        self.clients = {}                                # a command that shares the connection → what it has sent so far
        self.model = rex.Model(host)
        self.blocks, self.lag, self.written, self.told = {}, 0.0, "", None
        ssh.forget(host, "line")
        self.door = socket.socket(socket.AF_UNIX)
        self.door.bind(ssh._file(host, "line"))          # in a folder only the person can enter
        self.door.listen(16)
        control.on_event = self.event
        self.ask("session.attach_all", {"event_scope": "all"}, self.listed)

    def sources(self):
        return [self.control.ws.sock, self.door, *self.clients]

    def ask(self, method, payload, then):
        self.control.request_id += 1
        self.waiting[str(self.control.request_id)] = then
        self.control.send({"type": "request", "id": str(self.control.request_id), "method": method, "payload": payload})

    def turn(self, ready):
        """Pass on whatever came. An OSError is the far side gone."""
        if self.control.ws.sock in ready:
            self.control.drain()
        if self.door in ready:
            self.clients[self.door.accept()[0]] = b""
        for client in [c for c in self.clients if c in ready]:
            try:
                more = client.recv(65536)
            except OSError:
                more = b""
            if not more:
                del self.clients[client]
                client.close()
                continue
            *lines, self.clients[client] = (self.clients[client] + more).split(b"\n")
            for line in lines:
                self.request(client, json.loads(line))
        self.publish()

    def request(self, client, message):
        def reply(answer):
            try:
                client.sendall(json.dumps(answer).encode() + b"\n")
            except OSError:
                pass                                     # the command did not wait

        if message.get("type") == "hello":
            return reply({"type": "welcome", "protocol": RA.CONTROL, "api_revision": self.control.revision,
                          "client": {"id": self.control.client_id, "reconnect_token": self.control.client_id}})
        session = (message.get("payload") or {}).get("session_id")

        def answered(answer):
            found = answer.get("payload") or {}
            if isinstance(found.get("block_ids"), list):  # a pane for it may ask in a moment, before the next view comes
                self.blocks.update(dict.fromkeys(found["block_ids"], session or found.get("session_id")))
                self.publish()
            reply({**answer, "id": message.get("id")})
        self.ask(message.get("method"), message.get("payload") or {}, answered)

    def event(self, message):
        if message.get("type") == "response":
            if then := self.waiting.pop(message.get("id"), None):
                then(message)
        elif session := self.model.event(json.dumps(message)):
            self.look(session)

    def listed(self, answer):
        for row in rex._objects((answer.get("payload") or {}).get("sessions")):
            if rex.valid_session_id(row.get("session_id")):
                self.model.labels[row["session_id"]] = rex._text(row.get("label")) or "Session"
                self.look(row["session_id"])

    def look(self, session):
        def seen(answer):
            for block in self.model.set_view(session, answer.get("payload") or {}):
                target = {"session_id": session, "block_id": block, "args": {}}
                self.ask("com.superlogical.terminal.program_status", target,
                         lambda a, b=block: self.model.set_records(session, b, (a.get("payload") or {}).get("records")))
        self.ask("session.view", {"session_id": session}, seen)

    @property
    def busy(self):
        return any(state == "working" for records in self.model.blocks.values() for state, _ in records.values())

    def publish(self):
        sessions = self.model.sessions()
        self.blocks.update({block: session for _, session, block in self.model.blocks})
        text = json.dumps({"sessions": [asdict(s) for s in sessions], "views": self.model.views, "blocks": self.blocks, "lag": round(self.lag, 1)})
        if text != self.written:
            self.written = text
            ssh._write(ssh._file(self.host, "rows"), text, raw=True)
            self.news(sessions)

    def news(self, sessions):
        """Agents there that wait for you, in the inbox with their machine's name. A pane that shows one reports it itself."""
        if any(s.windows is None for s in sessions):
            return                                       # still reading
        import kittymux_inbox as inbox
        import kittymux_layout
        sdir, now = kittymux_layout.state_dir(), time.time()
        waiting = {bid: s for s in sessions for bid, state in s.block_states if state == "waiting"}
        if self.told is None:                            # a new link: what the inbox still asks is known already
            self.told = {e["w"] for e in inbox.load(sdir) if e.get("status") == "unread" and e.get("rex", {}).get("server") == self.host}
        for bid in self.told - waiting.keys():
            inbox.settle(sdir, now, window=bid, pid=0)
        for bid in waiting.keys() - self.told:
            if not _shown(bid):
                session = waiting[bid]
                agent = next((app for app in (a for st, a in self.model.blocks[(self.host, session.id, bid)].values() if st == "waiting") if app), "")
                event = inbox.make_event("question", agent, bid, "agent", now, tab=f"{session.label} · {ssh.name(self.host)}",
                                         title=f"Needs you on {ssh.name(self.host)}")
                inbox.add(sdir, dict(event, rex={"server": self.host, "session": session.id}))
        self.told = set(waiting)


def _shown(block):
    """Does a pane of any kitty here show this block?"""
    import kittymux_rexclient as RC
    import kittymux_sockets as sockets
    return any(block in RC.kitty_rex_map(RC._kitty_ls(sock)) for sock in sockets.discover(sockets.directories()))


def _used(host):
    with open(ssh._file(host, "use"), "a") as use:
        return not ssh._free(use)


def watch(host, desk):
    """Stay while the machine answers and somebody uses the link."""
    clock = wake_clock()
    now = used = beat = time.monotonic()
    began, asked, heard, limit = now, None, time.time(), SILENT

    def answered(_):
        nonlocal asked, limit
        desk.lag, asked, limit = time.monotonic() - asked, None, SILENT

    while True:
        now = time.monotonic()
        if asked is not None and now - asked > limit:
            raise ssh.Unlinked(ssh.Link(link.LOST, heard, "Connection lost."))
        try:
            if now >= beat:
                beat = now + BEAT
                if desk.busy or _used(host):
                    used = now
                elif now - used > IDLE:
                    raise Stop()
                if asked is None:
                    asked = now
                    desk.ask("server.whoami", {}, answered)
            wait = beat - now if asked is None else min(beat, asked + limit) - now
            ready = select.select([x for x in (clock, *desk.sources()) if x is not None], [], [], max(0, wait))[0]
            if clock in ready:
                read_clock(clock)
                beat, limit = time.monotonic(), AWOKEN   # a line that died in the sleep looks alive until it is used
            if desk.control.ws.sock in ready and time.time() - heard > 1:
                heard = time.time()
                ssh._write(ssh._file(host, "json"), ssh.Link(link.LINKED, heard, ""))
            desk.turn(ready)
        except OSError:
            if now - began > 5 and ssh._accepts(ssh._file(host, "ssh")):
                return                                   # only the Rex server went away. ssh is still signed in
            raise ssh.Unlinked(ssh.Link(link.LOST, heard, "Connection lost.")) from None


def tell(answer):
    """The one who started us waits for this, and only for this."""
    try:
        os.write(1, answer)
    except OSError:
        pass
    null = os.open(os.devnull, os.O_WRONLY)
    os.dup2(null, 1)


def main(host):
    signal.signal(signal.SIGTERM, _stop)
    signal.pthread_sigmask(signal.SIG_SETMASK, ())       # native/rex-attach blocks it, and we inherit that
    lock = open(ssh._file(host, "lock"), "a+")
    fcntl.flock(lock, fcntl.LOCK_EX)
    lock.truncate(0)
    lock.write(str(os.getpid()))
    lock.flush()
    ssh.forget(host, "bye", "rows")
    before, up = ssh.state(host).heard, False
    end = ssh.Link(link.LOST, before, "Connection lost.")
    nobody = ssh.Link(link.LOST, before, f"No answer from {ssh.name(host)}.")
    try:
        while True:
            desk = Desk(host, connect(host))
            ssh._write(ssh._file(host, "json"), ssh.Link(link.LINKED, time.time(), ""))
            if not up:
                up = True
                tell(b"ready")
            watch(host, desk)
    except ssh.Unlinked as err:
        end = err.found if err.found.heard else err.found._replace(heard=before)
    except subprocess.TimeoutExpired:
        end = nobody
    except Stop:
        end = nobody
        if up:
            end = ssh.Link(link.LET_GO, ssh.state(host).heard, "Link closed.", "Connect")
            try:
                with open(ssh._file(host, "bye"), encoding="utf-8") as f:
                    end = ssh.Link(*json.load(f))._replace(heard=end.heard)
            except (OSError, ValueError, TypeError):
                pass
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        ssh._write(ssh._file(host, "json"), end)         # first, because a pane asks the moment its line drops
        ssh.forget(host, "line")
        ssh.hang_up(host)
    if not up:
        tell(json.dumps(end).encode())


if __name__ == "__main__":
    main(sys.argv[1])
