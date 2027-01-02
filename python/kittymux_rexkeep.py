"""The process that keeps one link to another machine. kittymux_rexssh starts it, one per machine.

It owns the SSH connections, or Rex's own connection to a paired machine (kittymux_rexpair), and a single control connection to the Rex server there. Commands share that one (rexssh.Line).
From its events it writes down what is running there, for the sidebar and the palette, and tells the inbox about agents that wait
for you, also when no pane shows them. It notices silence, and lets the machine go when nobody uses it."""
import collections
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

import kittymux_inbox as inbox
import kittymux_layout
import kittymux_rex as rex
import kittymux_rexattach as RA
import kittymux_rexclient as RC
import kittymux_rexlink as link
import kittymux_rexpair as pair
import kittymux_rexssh as ssh
import kittymux_rexstdio as stdio
import kittymux_sockets as sockets
from kittymux_rexhold import read_clock, wake_clock

BEAT = 15                       # the machine is asked this often whether it still answers
SILENT = 20                     # without an answer for this long it is lost
AWOKEN = 5                      # the same, right after this computer slept
IDLE = 300                      # no pane, no forward and no working agent for this long: let the machine sleep
ANSWER = 1 << 16                # bytes. Nothing that the far side says is read or kept without a limit
VIEWS = 1 << 20                 # of all its sessions together. What does not fit is listed without its windows
SESSIONS = 1000
NEWS = 20                       # agents of one machine that the inbox shows as waiting, at most
WRITE = 1.0                     # the picture of the machine is written this often at most
ASKING = 16                     # questions of our own at a time: a far side that is still talking may not be listening
STUCK = 0.5                     # seconds for a command on this computer to take its answer


class Stop(BaseException):
    """Not an Exception: what the inbox ignores must not include this."""


def _stop(*_):
    raise Stop()


def connect(host):
    """The fastest way that works: a machine Rex is paired with needs no sign-in. ssh is for the others, and for when that fails."""
    if not ssh.paired(host):
        return behind_ssh(host)
    try:
        return pair.connect(host)
    except (ssh.Unlinked, RA.ProtocolError) as err:
        if not ssh.destination(host):
            raise
        direct = err
    try:
        return behind_ssh(host)
    except ssh.Unlinked as err:
        # Neither works. What only the person can do about ssh is the way out. Without that, say what is wrong with the better road.
        raise (err if err.found.act else direct) from None


def behind_ssh(host):
    """Sign in unless the person just did, put the far server's socket here, and say hello to it."""
    if not ssh._accepts(ssh._file(host, "ssh")):
        with tempfile.TemporaryFile() as errors:
            done = ssh.sign_on(host, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors, timeout=ssh.PATIENCE)
            errors.seek(0)
            if not done:
                raise ssh.Unlinked(ssh.explain(errors.read(8000).decode("utf-8", "replace"), host))
    known = os.path.join(kittymux_layout.state_dir(), "rex-" + os.path.basename(ssh._file(host, "far")))
    try:
        with open(known, encoding="utf-8") as f:
            cached = f.read(120)
        far = cached.removeprefix("stdio ")
        if stdio.PATH.fullmatch(far):
            return _dial(host, far) if cached != far else _forward(host, far)
    except (OSError, UnicodeError):
        pass
    said = _status(host)
    try:
        listeners = json.JSONDecoder().raw_decode(said[said.index("{"):])[0]["listeners"]      # a login shell may say hello first
    except (ValueError, KeyError, TypeError, RecursionError):
        raise ssh.Unlinked(ssh.unanswered(said, host)) from None
    addresses = (item.get("endpoint") for item in rex._objects(listeners))
    far = next((a[7:] for a in addresses if isinstance(a, str) and a.startswith("unix://") and stdio.PATH.fullmatch(a[7:])), None)
    if not far:
        raise ssh.Unlinked(ssh.Link(link.REFUSED, None, f"Rex on {ssh.name(host)} has no usable Unix socket."))
    try:
        control = _forward(host, far)
    except ssh.Unlinked:
        raise
    except OSError:
        # -O forward only acknowledges the local bind. The server decides when we actually use it.
        try:
            control = _dial(host, far)
        except ssh.Unlinked:
            raise
        except OSError:
            if not ssh._accepts(ssh._file(host, "ssh")):
                raise ssh.Unlinked(ssh.Link(link.LOST, None, "Connection lost.")) from None
            raise ssh.Unlinked(ssh.refused(host)) from None
        far = "stdio " + far
    os.makedirs(os.path.dirname(known), exist_ok=True)
    ssh._write(known, far, raw=True)
    return control


def _status(host):
    """What `rex server status` says there, or why it could not."""
    said, end = b"", time.monotonic() + ssh.PATIENCE
    args = ssh.inside(host, command=stdio.command("--autostart=false server status --json"))
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as out:
        try:
            while len(said) < ANSWER:
                if not select.select([out.stdout], [], [], max(0, end - time.monotonic()))[0]:
                    raise subprocess.TimeoutExpired("rex", ssh.PATIENCE)
                if not (more := os.read(out.stdout.fileno(), ANSWER - len(said))):
                    break
                said += more
        finally:
            out.kill()
    return said.decode("utf-8", "replace")


def _dial(host, far):
    listener = stdio.Listener(host, far)
    try:
        control = RA.RexControl(RA.Endpoint(path=ssh.socket_path(host)), early=True)
    except BaseException as err:
        listener.close()
        if listener.outdated:
            raise ssh.Unlinked(ssh.Link(link.REFUSED, None, f"{ssh.name(host)} refused socket forwarding. Update Rex there.")) from None
        if isinstance(err, RA.ProtocolError):
            raise ssh.Unlinked(ssh.Link(link.REFUSED, None, getattr(err, "short", "The server did not accept kirX."))) from None
        raise
    control.listener = listener
    return control


def _forward(host, far):
    path = ssh.socket_path(host)
    ssh.forget(host, "sock")
    subprocess.run(ssh.inside(host, "-O", "forward", "-L", f"{path}:{far}"), stdin=subprocess.DEVNULL, capture_output=True, timeout=ssh.PATIENCE)
    try:
        return RA.RexControl(RA.Endpoint(path=path), early=True)
    except RA.ProtocolError as err:
        raise ssh.Unlinked(ssh.Link(link.REFUSED, None, getattr(err, "short", "The server did not accept kirX."))) from None
    except OSError:
        subprocess.run(ssh.inside(host, "-O", "cancel", "-L", f"{path}:{far}"), stdin=subprocess.DEVNULL, capture_output=True, timeout=ssh.PATIENCE)
        raise


def complete_view(view):
    """A missing branch of the view cannot prove that its blocks went away."""
    nodes = [view]
    for field in ("windows", "layers", "blocks"):
        children = []
        for node in nodes:
            items = rex._dict(node).get(field)
            if not isinstance(items, list):
                return False
            children.extend(items)
        nodes = children
    return all(isinstance(rex._dict(block).get("block_id"), str) for block in nodes)


class Desk:
    """The control connection, and everybody who waits for an answer from it."""

    def __init__(self, host, control, host_id=None):
        self.host, self.control = host, control
        self.host_id = host_id
        self.waiting = {}                                # request id → what to do with the answer
        self.later, self.asking = collections.deque(), 0         # our own questions about sessions and panes
        self.clients = {}                                # a command that shares the connection → what it has sent so far
        self.model = rex.Model(host)
        self.blocks, self.sizes, self.lag = {}, {}, 0.0          # blocks: new ones, until a view has them
        self.full_list = False
        self.episodes = os.path.join(kittymux_layout.state_dir(), "rex-" + os.path.basename(ssh._file(host, "waiting")))
        self.told = self.load_episodes()
        self.written, self.stale, self.next = "", True, 0.0
        ssh.forget(host, "line")
        self.door = socket.socket(socket.AF_UNIX)
        self.door.bind(ssh._file(host, "line"))          # in a folder only the person can enter
        self.door.listen(16)
        control.on_event = self.event
        scope = {"event_scope": "all"}
        if isinstance(control, RA.RexControl) and ("session.attach_all", json.dumps(scope)) in control.sent:
            self.listed({"payload": control.call("session.attach_all", scope)})
            if self.full_list:
                ssh._write(ssh._file(host, "names"), {"keeper": os.getpid(), "labels": self.model.labels})
            control.drain(readable=False)
        else:
            self.learn("session.attach_all", scope, self.listed)

    def sources(self):
        return [self.control.ws.sock, self.door, *self.clients]

    def ask(self, method, payload, then):
        self.control.request_id += 1
        self.waiting[str(self.control.request_id)] = then
        self.control.send({"type": "request", "id": str(self.control.request_id), "method": method, "payload": payload})

    def learn(self, *question):
        """Ask in the background, a few at a time."""
        self.later.append(question)
        self.more()

    def more(self):
        while self.later and self.asking < ASKING:
            method, payload, then = self.later.popleft()
            self.asking += 1

            def answered(answer, then=then):
                self.asking -= 1
                then(answer)
                self.more()
            self.ask(method, payload, answered)

    def turn(self, ready):
        """Pass on whatever came. An OSError is the far side gone."""
        if self.control.ws.sock in ready:
            self.control.drain()
        if self.door in ready:
            client = self.door.accept()[0]
            client.settimeout(STUCK)                     # one that stops reading must not hide a machine that is gone
            self.clients[client] = b""
        for client in [c for c in self.clients if c in ready]:
            try:
                more = client.recv(65536)
            except OSError:
                more = b""
            *lines, rest = (self.clients[client] + more).split(b"\n")
            self.clients[client] = rest
            try:
                for line in lines:
                    self.request(client, json.loads(line))
            except ValueError:
                more = b""
            if not more or len(rest) > ANSWER:
                self.drop(client)
        self.stale = True

    def close(self):
        for sock in (self.control.ws, self.door, *self.clients):
            sock.close()

    def drop(self, client):
        if self.clients.pop(client, None) is not None:
            client.close()

    def request(self, client, message):
        def reply(answer):
            try:
                client.sendall(json.dumps(answer).encode() + b"\n")
            except OSError:
                self.drop(client)                        # it did not wait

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
            return
        known = len(self.model.labels)
        session = self.model.event(json.dumps(message))
        if len(self.model.labels) < known:               # one has ended
            self.blocks = {block: s for block, s in self.blocks.items() if s in self.model.labels}
        if session and len(self.model.labels) > SESSIONS:
            self.model.remove(session)
        elif session:
            self.look(session)

    def listed(self, answer):
        sessions = rex._dict(answer.get("payload")).get("sessions")
        if answer.get("error") or not isinstance(sessions, list):
            raise RA.ProtocolError("Rex did not send a session list")
        rows = [row for row in rex._objects(sessions)[:SESSIONS] if rex.valid_session_id(row.get("session_id"))]
        self.full_list = len(rows) == len(sessions)
        for row in rows:
            self.model.labels[row["session_id"]] = rex._text(row.get("label")) or "Session"
            self.look(row["session_id"])

    def look(self, session):
        def status(block, answer):
            if not answer.get("error"):
                self.model.set_records(session, block, rex._dict(answer.get("payload")).get("records"))

        def seen(answer):
            view = rex._dict(answer.get("payload"))
            if answer.get("error") or not isinstance(view.get("windows"), list):
                return
            self.sizes = {s: n for s, n in self.sizes.items() if s in self.model.views and s != session}
            if (size := len(json.dumps(view))) + sum(self.sizes.values()) > VIEWS:
                self.model.views.pop(session, None)
                return
            self.sizes[session] = size
            self.blocks = {block: s for block, s in self.blocks.items() if s != session}
            for block in self.model.set_view(session, view):
                target = {"session_id": session, "block_id": block, "args": {}}
                self.learn("com.superlogical.terminal.program_status", target, lambda a, b=block: status(b, a))
        self.learn("session.view", {"session_id": session}, seen)

    @property
    def busy(self):
        return any(state == "working" for records in self.model.blocks.values() for state, _ in records.values())

    def publish(self):
        self.stale, self.next = False, time.monotonic() + WRITE
        complete = not self.asking and not self.later
        if not self.written and not complete:            # the first list, views and terminal statuses are one baseline
            return
        sessions = self.model.sessions()
        if complete:
            self.news(sessions)
        blocks = self.blocks | {block: session for _, session, block in self.model.blocks}
        text = json.dumps({"keeper": os.getpid(), "host_id": self.host_id, "sessions": [asdict(s) for s in sessions],
                           "views": self.model.views, "blocks": blocks, "lag": round(self.lag, 1)})
        if text != self.written:
            self.written = text
            ssh._write(ssh._file(self.host, "rows"), text, raw=True)
            ssh.forget(self.host, "names")

    def load_episodes(self):
        """One bounded record per machine. Reading the notice does not end the wait."""
        try:
            with open(self.episodes, encoding="utf-8") as f:
                rows = json.load(f)
            return {(sid, bid): eid for sid, bid, eid in rows[:NEWS] if all(isinstance(v, str) for v in (sid, bid, eid))}
        except (OSError, ValueError, TypeError):
            return {}

    def news(self, sessions):
        """Only a confirmed end or a working/done report can retire a question."""
        at, sdir, now = ssh.name(self.host), kittymux_layout.state_dir(), time.time()
        states = {(s.id, bid): state for s in sessions for bid, state in s.block_states}
        before = self.told.copy()
        for (sid, bid), eid in before.items():
            session_gone = self.full_list and sid not in self.model.labels
            block_gone = (sid, bid) not in states and complete_view(self.model.views.get(sid))
            if session_gone or block_gone or states.get((sid, bid)) in ("working", "done"):
                if not eid or inbox.ack(sdir, now, ids=[eid], auto=True):
                    del self.told[sid, bid]
        waiting = {(s.id, bid): s for s in sessions for bid, state in s.block_states if state == "waiting"}
        new = sorted(waiting.keys() - self.told.keys())[:NEWS - len(self.told)]
        if new:
            shown = [RC.kitty_rex_map(RC._kitty_ls(sock)) for sock in sockets.discover(sockets.directories())]
            for sid, bid in new:
                if any(bid in panes for panes in shown):
                    self.told[sid, bid] = ""             # a pane here reports its own agent
                    continue
                session = waiting[sid, bid]
                agent = next((app for state, app in self.model.blocks[self.host, sid, bid].values() if state == "waiting" and app), "")
                event = inbox.make_event("question", agent, bid, "agent", now, tab=f"{session.label} · {at}", title=f"Needs you on {at}")
                try:
                    _, notice = inbox.store(sdir, dict(event, rex={"server": self.host, "session": sid}))
                except Exception:                        # a full disk, perhaps: it still waits, so the next look tries again
                    break
                self.told[sid, bid] = notice["id"]
        if self.told != before:
            os.makedirs(sdir, mode=0o700, exist_ok=True)
            ssh._write(self.episodes, [[sid, bid, eid] for (sid, bid), eid in self.told.items()])


def _used(host):
    with open(ssh._file(host, "use"), "a") as use:
        return not ssh._free(use)


def watch(host, desk, clock):
    """Stay while the machine answers and somebody uses the link."""
    now = used = beat = time.monotonic()
    began, asked, heard, limit = now, None, time.time(), SILENT
    last = now

    def answered(_):
        nonlocal asked, limit
        desk.lag, asked, limit = time.monotonic() - asked, None, SILENT

    while True:
        now = time.monotonic()
        if asked is not None and now - max(asked, last) > limit:        # a long answer on a slow line is an answer
            raise ssh.Unlinked(ssh.Link(link.LOST, heard, "Connection lost."))
        try:
            if now >= beat:
                beat = now + BEAT
                if _used(host) or desk.busy:
                    used = now
                elif now - used > IDLE:
                    raise Stop()
                if asked is None:
                    asked = now
                    desk.ask("server.whoami", {}, answered)
            if desk.stale and now >= desk.next:
                desk.publish()
            wait = min(beat, max(asked, last) + limit if asked is not None else beat, desk.next if desk.stale else beat) - now
            ready = select.select([x for x in (clock, *desk.sources()) if x is not None], [], [], max(0, wait))[0]
            if clock in ready:
                read_clock(clock)
                beat, limit = time.monotonic(), AWOKEN   # a line that died in the sleep looks alive until it is used
            if desk.control.ws.sock in ready:
                last = time.monotonic()
            if desk.control.ws.sock in ready and time.time() - heard > 1:
                heard = time.time()
                ssh._write(ssh._file(host, "json"), ssh.Link(link.LINKED, heard, ""))
            desk.turn(ready)
        except OSError:
            if now - began > 5 and ssh._accepts(ssh._file(host, "ssh")):
                return                                   # only the Rex server went away. ssh is still signed in
            raise ssh.Unlinked(ssh.Link(link.LOST, heard, "Connection lost.")) from None


def tell(answer, turn):
    """The one who started us waits for this, and only for this. So does whoever wants this link next."""
    try:
        os.write(1, answer)
    except OSError:
        pass
    null = os.open(os.devnull, os.O_WRONLY)
    os.dup2(null, 1)
    os.close(null)
    os.close(turn)


def saved_machine(host):
    """Bind the list once, before dialing. An address shared by two saved machines identifies neither."""
    if ssh.paired(host):
        return ssh.paired(host)
    client = rex.Client.discover()
    hosts = client.hosts() if client else ()
    owners = {hid for hid, _, addresses in hosts if host.rstrip("/") in (a.rstrip("/") for a in addresses)}
    return owners.pop() if len(owners) == 1 else None


def main(host, turn):
    signal.signal(signal.SIGTERM, _stop)
    signal.pthread_sigmask(signal.SIG_SETMASK, ())       # native/rex-attach blocks it, and we inherit that
    lock = open(ssh._file(host, "lock"), "a+")
    fcntl.flock(lock, fcntl.LOCK_EX)
    lock.truncate(0)
    lock.write(str(os.getpid()))
    lock.flush()
    before, up = ssh.state(host).heard, False
    end = ssh.Link(link.LOST, before, "Connection lost.")
    nobody = ssh.Link(link.LOST, before, f"No answer from {ssh.name(host)}.")
    listener = None
    try:
        host_id, clock = saved_machine(host), wake_clock()
        while True:
            ssh.forget(host, "rows", "names")
            control = connect(host)
            listener = getattr(control, "listener", None)
            desk = Desk(host, control, host_id)
            ssh._write(ssh._file(host, "json"), ssh.Link(link.LINKED, time.time(), ""))
            if not up:
                up = True
                tell(b"ready", turn)
            watch(host, desk, clock)
            desk.close()
            if listener:
                listener.close()
                listener = None
    except ssh.Unlinked as err:
        end = err.found if err.found.heard else err.found._replace(heard=before)
    except RA.ProtocolError:
        end = ssh.Link(link.REFUSED, before, f"Rex on {ssh.name(host)} sent something kirX cannot read.")
    except (subprocess.TimeoutExpired, TimeoutError):
        end = nobody
    except OSError:
        pass
    except Stop:
        end = nobody
        if up:
            end = ssh.Link(link.LET_GO, ssh.state(host).heard, "Link closed.", "Connect")
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        ssh._write(ssh._file(host, "json"), end)         # first, because a pane asks the moment its line drops
        ssh.forget(host, "line")
        if listener:
            listener.close()
        ssh.hang_up(host)
    if not up:
        tell(json.dumps(end).encode(), turn)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]))
