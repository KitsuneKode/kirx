"""Attach a local tty to a Rex terminal block over its control and data WebSockets."""

import argparse
import base64
import hashlib
import json
import os
import select
import signal
import struct
import sys
import termios
import threading
import time
import tty
from contextlib import contextmanager
from dataclasses import dataclass

import kittymux_kept
import kittymux_psp as psp
import kittymux_ports as ports
import kittymux_rexapi as rexapi
import kittymux_rexhold as rexhold
import kittymux_rexlink as rexlink
import kittymux_rexssh as rexssh
from kittymux_rexapi import API_MAX, API_MIN, ProtocolError, RevisionMismatch
from kittymux_rexendpoint import HANDSHAKE_TIMEOUT, Endpoint
from kittymux_rexinput import ANSWER_WAIT, TerminalInput, answer_start, from_a_person

CONTROL = "rex.control.v1"
TERMINAL = "rex.data.terminal.v1"
TERMINAL_CREATOR = "com.superlogical.terminal"
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 1024 * 1024
QUIET, ANSWER = 20, 10         # a server on TCP is asked after this many silent seconds, and has this many to answer
APC = b"\x1b_rex1;"
ST = b"\x1b\\"


class ResumeRejected(ProtocolError):
    pass


class Declined(ProtocolError):
    """The server answered a request with an error."""

    def __init__(self, method, error):
        super().__init__(f"Rex declined {method}")
        status = error.get("status") if isinstance(error, dict) else None
        # Asked about a block that left its session, own_block answers 400 where the others answer 404.
        self.gone = status == 404 or (method, status) == ("session.own_block", 400)


class Gone(Exception):
    """The server answers again, but this session or block is no longer there."""


class Disconnected(OSError):
    def __init__(self, status=None, reason=b""):
        super().__init__("Rex connection closed")
        self.status, self.reason = status, reason


def validate_upgrade(head, key, protocol):
    status, *headers = head.decode("iso-8859-1").split("\r\n")
    if status.split()[:2] != ["HTTP/1.1", "101"]:
        raise ProtocolError("Rex refused the WebSocket upgrade")
    fields = {}
    for line in headers:
        name, sep, value = line.partition(":")
        if not sep:
            raise ProtocolError("invalid WebSocket upgrade header")
        name = name.lower()
        fields[name] = f"{fields[name]},{value.strip()}" if name in fields else value.strip()
    expected = base64.b64encode(hashlib.sha1((key + WS_GUID).encode(), usedforsecurity=False).digest()).decode()
    connection = fields.get("connection", "").lower().split(",")
    if (fields.get("upgrade", "").lower() != "websocket"
            or "upgrade" not in {part.strip() for part in connection}
            or fields.get("sec-websocket-accept") != expected
            or fields.get("sec-websocket-protocol") != protocol
            or "sec-websocket-extensions" in fields):
        raise ProtocolError("invalid WebSocket upgrade from Rex")


def client_frame(opcode, payload):
    size = len(payload)
    if size < 126:
        length = bytes([size | 0x80])
    elif size < 65536:
        length = b"\xfe" + struct.pack(">H", size)
    else:
        length = b"\xff" + struct.pack(">Q", size)
    mask = os.urandom(4)
    return bytes([0x80 | opcode]) + length + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))


class WebSocket:
    def __init__(self, sock, buffered=b""):
        self.sock = sock
        self.hold = None
        self.buffer = bytearray(buffered)
        self.fragment = bytearray()
        self.fragment_opcode = None

    @classmethod
    def open(cls, endpoint, path, protocol, first=()):
        """`first` travels with the upgrade, not after its answer: on a far machine every wait is felt."""
        sock = endpoint.connect()
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {endpoint.authority}\r\n"
                          f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                          f"Sec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: {protocol}\r\n\r\n").encode()
                         + b"".join(client_frame(1, text) for text in first))
            head = bytearray()
            deadline = time.monotonic() + HANDSHAKE_TIMEOUT
            while True:
                sock.settimeout(remaining(deadline))
                chunk = sock.recv(4096)
                if not chunk:
                    raise Disconnected()
                head.extend(chunk)
                end = head.find(b"\r\n\r\n")
                if end >= 0 and end < 16384:
                    validate_upgrade(head[:end], key, protocol)
                    sock.settimeout(HANDSHAKE_TIMEOUT)
                    return cls(sock, head[end + 4:])
                if len(head) >= 16384:
                    raise ProtocolError("WebSocket upgrade headers are too large")
        except BaseException:
            sock.close()
            raise

    def send(self, opcode, payload):
        self.sock.sendall(client_frame(opcode, payload))

    def read(self):
        chunk = self.sock.recv(65536)
        if not chunk:
            raise Disconnected()
        self.buffer.extend(chunk)

    def frame(self):
        if len(self.buffer) < 2:
            return None
        first, size = self.buffer[:2]
        fin, opcode = bool(first & 0x80), first & 0x0f
        if first & 0x70 or size & 0x80:
            raise ProtocolError("invalid WebSocket frame flags")
        if opcode >= 8 and (not fin or size > 125):
            raise ProtocolError("invalid WebSocket control frame")
        offset = 2
        if size >= 126:
            width = 2 if size == 126 else 8
            offset += width
            if len(self.buffer) < offset:
                return None
            size = int.from_bytes(self.buffer[2:offset], "big")
            if size < (126 if width == 2 else 65536):
                raise ProtocolError("non-minimal WebSocket frame length")
        if size > MAX_MESSAGE:
            raise ProtocolError("Rex WebSocket frame is too large")
        if len(self.buffer) < offset + size:
            return None
        payload = bytes(self.buffer[offset:offset + size])
        del self.buffer[:offset + size]
        return fin, opcode, payload

    def message(self):
        while (frame := self.frame()) is not None:
            fin, opcode, payload = frame
            if opcode == 8:
                if len(payload) == 1:
                    raise ProtocolError("invalid WebSocket close frame")
                try:
                    self.send(8, payload)
                except OSError:
                    pass
                raise Disconnected(int.from_bytes(payload[:2], "big") if payload else None, payload[2:])
            if opcode == 9:
                self.send(10, payload)
            elif opcode == 10:
                continue
            elif opcode == 0 and self.fragment_opcode is not None:
                self.fragment.extend(payload)
                if len(self.fragment) > MAX_MESSAGE:
                    raise ProtocolError("Rex WebSocket message is too large")
                if fin:
                    message = self.fragment_opcode, bytes(self.fragment)
                    self.fragment_opcode = None
                    self.fragment.clear()
                    return message
            elif opcode in (1, 2) and self.fragment_opcode is None:
                if fin:
                    return opcode, payload
                self.fragment_opcode = opcode
                self.fragment.extend(payload)
            else:
                raise ProtocolError("unexpected WebSocket opcode")

    def receive(self, deadline, beside=None):
        """`beside` is called before each wait, with the deadline, and returns when there is something to read here."""
        try:
            while (message := self.message()) is None:
                if self.hold:
                    self.hold.wait(self.sock, deadline)
                elif beside:
                    beside(deadline)
                self.sock.settimeout(remaining(deadline))
                self.read()
            return message
        finally:
            self.sock.settimeout(HANDSHAKE_TIMEOUT)

    def close(self, *, graceful=False):
        try:
            if graceful:
                self.sock.settimeout(0.1)
                self.send(8, struct.pack(">H", 1000))
        except OSError:
            pass
        finally:
            self.sock.close()


def remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError("Rex response timed out")
    return seconds


@dataclass(frozen=True)
class DataWelcome:
    token: bytes
    keep_ms: int
    nonce: int


def parse_welcome(payload):
    if len(payload) == 2 and payload[0] == 0x82:
        raise ResumeRejected(f"Rex refused the data handshake (reason {payload[1]})")
    if len(payload) != 32 or payload[0] != 0x81 or payload[17:20] != bytes(3):
        raise ProtocolError("invalid Rex data welcome")
    _, token, keep_ms, nonce = struct.unpack("<B16s3xIQ", payload)
    if not nonce:
        raise ProtocolError("Rex data welcome has no channel nonce")
    return DataWelcome(token, keep_ms, nonce)


def prefix_tail(buf, marker):
    """Length of the suffix that may start a marker in the next read."""
    return next((n for n in range(min(len(buf), len(marker) - 1), 0, -1)
                 if buf[-n:] == marker[:n]), 0)


class TerminalStream:
    def __init__(self, nonce):
        self.nonce = str(nonce).encode()
        self.received = 0
        self.snapshot = True
        self.buffer = bytearray()

    def resume(self, welcome):
        return b"\x02" + welcome.token + struct.pack("<Q", self.received)

    def feed(self, payload):
        self.received += len(payload)
        self.buffer.extend(payload)
        vt, events = bytearray(), []
        pos = 0
        while True:
            start = self.buffer.find(APC, pos)
            if start < 0:
                end = len(self.buffer) - prefix_tail(self.buffer[pos:], APC)
                if not self.snapshot:
                    vt.extend(self.buffer[pos:end])
                pos = end
                break
            if not self.snapshot:
                vt.extend(self.buffer[pos:start])
            pos = start
            end = self.buffer.find(ST, start + len(APC))
            next_start = self.buffer.find(APC, start + len(APC), end if end >= 0 else len(self.buffer))
            if next_start >= 0:
                pos = next_start
                continue
            if end < 0:
                if len(self.buffer) - start > MAX_MESSAGE:
                    raise ProtocolError("Rex terminal message is too large")
                break
            nonce, _, body = self.buffer[start + len(APC):end].partition(b";")
            pos = end + len(ST)
            if nonce != self.nonce:
                continue
            try:
                message = json.loads(body)
            except (ValueError, UnicodeError, RecursionError):
                continue
            if not isinstance(message, dict):
                continue
            if self.snapshot and message.get("type") != "resize":
                continue
            self.snapshot = False
            events.append(message)
        del self.buffer[:pos]
        return bytes(vt), events


class RexControl:
    def __init__(self, endpoint, reconnect_token=None, ws=None, *, attach=None, early=False):
        """A link's commands share its connection. `attach`: a pane needs its own, for this session if it is known, because the server
        keeps a terminal's size and owner per connection. `early`: say hello together with the upgrade, which saves a far machine one answer.
        A pane on a link also asks its first question then."""
        self.shared = False
        self.request_id = 0
        self.sent, self.answers = {}, {}     # requests sent before anybody waits for the answer, and answers nobody has taken yet
        self.on_event = None
        hello = {"type": "hello", "api_revision": API_MAX, "api_min_revision": API_MIN,
                 "client": {"kind": "cli", "name": "kirx"}}
        if reconnect_token:
            hello["reconnect_token"] = reconnect_token
        if ws is None and endpoint.link and attach is None:
            ws, self.shared = rexssh.Line(endpoint.link, rexssh.at_prompt()), True
        if ws is None:
            first = []
            if endpoint.link or early:
                first, hello = [hello], None
                if endpoint.link:
                    method, self.request_id = "session.attach" if attach else "session.list", 1
                    self.sent[method, json.dumps(attach)] = "1"
                    first.append({"type": "request", "id": "1", "method": method, "payload": attach})
            ws = WebSocket.open(endpoint, "/api/control", CONTROL, [json.dumps(m).encode() for m in first])
        self.ws = ws
        try:
            if hello:
                self.send(hello)
            try:
                welcome = self.receive(time.monotonic() + HANDSHAKE_TIMEOUT)
            except Disconnected as err:
                if err.status == 1008:
                    raise RevisionMismatch.told(err.reason) from None
                raise
            if welcome.get("type") != "welcome" or welcome.get("protocol") != CONTROL:
                raise ProtocolError("invalid Rex control welcome")
            self.revision = welcome.get("api_revision", 0)      # Rex leaves it out for revision 0
            if type(self.revision) is not int or not API_MIN <= self.revision <= API_MAX:
                raise RevisionMismatch(self.revision, self.revision)
            client = welcome.get("client") or {}
            self.token, self.client_id = client.get("reconnect_token"), client.get("id")
        except BaseException:
            self.ws.close()
            raise

    def send(self, message):
        self.ws.send(1, json.dumps(message, ensure_ascii=False).encode("utf-8"))

    def receive(self, deadline, *beside):
        opcode, data = self.ws.receive(deadline, *beside)
        if opcode == 1:
            try:
                message = json.loads(data.decode("utf-8"))
                if isinstance(message, dict):
                    return message
            except (ValueError, RecursionError):
                pass
        raise ProtocolError("invalid Rex control message")

    def request(self, method, payload):
        self.request_id += 1
        self.send({"type": "request", "id": str(self.request_id), "method": method, "payload": payload})
        return str(self.request_id)

    def ahead(self, *requests):
        """Send these now. `call` with the same words takes the answer: one round trip for all of them."""
        for method, payload in requests:
            self.sent[method, json.dumps(payload)] = self.request(method, payload)

    def call(self, method, payload, *beside):
        request_id = self.sent.pop((method, json.dumps(payload)), None) or self.request(method, payload)
        deadline = time.monotonic() + HANDSHAKE_TIMEOUT
        while True:
            reply = self.answers.pop(request_id, None)
            if reply is None:
                reply = self.receive(deadline, *beside)
                if self.on_event and reply.get("type") == "event":
                    self.on_event(reply)
                elif reply.get("type") == "response":
                    self.answers[reply.get("id")] = reply
            else:
                if reply.get("error"):
                    raise Declined(method, reply["error"])
                result = reply.get("payload")
                if not isinstance(result, dict):
                    raise ProtocolError(f"invalid Rex result for {method}")
                return result

    def undoable(self, seconds):
        return rexapi.undoable(self.revision, seconds)

    def drain(self, *, readable=True):
        if readable:
            self.ws.read()
        while (message := self.ws.message()) is not None:
            if self.on_event and message[0] == 1:
                try:
                    event = json.loads(message[1])
                except (ValueError, RecursionError):
                    continue
                if isinstance(event, dict):
                    self.on_event(event)


def attach_to(control, session, *then):
    """Methods of a session need this first, except on the connection a link shares: that one is attached to all of them, so there the
    requests `then` can go at once."""
    if control.shared:
        control.ahead(*then)
    else:
        control.call("session.attach", {"session_id": session})


def match_id(item, key, query):
    identifier = item[key]
    return query in (identifier, identifier.partition(":")[2], item.get("label"))


def resolve_block(control, query):
    sessions = control.call("session.list", {}).get("sessions") or []
    matches = [row for row in sessions if match_id(row, "session_id", query)]
    if len(matches) > 1:
        raise ProtocolError("Rex session name is ambiguous. Use its full session ID.")
    if matches:
        sid = matches[0]["session_id"]
        view = control.call("session.attach", {"session_id": sid})["view"]
        windows = view.get("windows") or []
        active = next((w for w in windows if w["window_id"] == view.get("active_window_id")), {})
        focused = active.get("focused_block_id")
        terminals = [b["block_id"] for w in windows for layer in w.get("layers") or []
                     for b in layer.get("blocks") or [] if b.get("creator_name") == TERMINAL_CREATOR]
        if focused in terminals:
            return sid, focused
        if len(terminals) == 1:
            return sid, terminals[0]
        raise ProtocolError("Rex session has no focused terminal. Use a terminal block ID.")

    control.call("session.attach_all", {"event_scope": "session"})
    blocks = []
    for session in sessions:
        sid = session["session_id"]
        for block in control.call("session.list_blocks", {"session_id": sid}).get("blocks") or []:
            if block.get("creator_name") == TERMINAL_CREATOR and match_id(block, "block_id", query):
                blocks.append((sid, block["block_id"]))
    if len(blocks) != 1:
        raise ProtocolError("Rex terminal block name is ambiguous. Use its full block ID." if blocks
                            else "No Rex session or terminal block matches that name or ID.")
    sid, bid = blocks[0]
    control.call("session.attach", {"session_id": sid})
    return sid, bid


def open_data(endpoint, hello, ws=None, meanwhile=None):
    ws = ws or WebSocket.open(endpoint, "/api/data", TERMINAL)
    try:
        ws.send(2, hello)
        if meanwhile:
            meanwhile()
        opcode, payload = ws.receive(time.monotonic() + HANDSHAKE_TIMEOUT)
        if opcode != 2:
            raise ProtocolError("expected a binary Rex data welcome")
        return ws, parse_welcome(payload)
    except BaseException:
        ws.close()
        raise


class Detach(Exception):
    pass


def on_termination(*_):
    raise Detach()


@contextmanager
def raw_terminal(fd):
    attrs = termios.tcgetattr(fd)
    hup = signal.signal(signal.SIGHUP, on_termination)
    terminate = signal.signal(signal.SIGTERM, on_termination)
    try:
        tty.setraw(fd, termios.TCSANOW)
        yield
    finally:
        signal.signal(signal.SIGTERM, terminate)
        signal.signal(signal.SIGHUP, hup)
        try:
            termios.tcsetattr(fd, termios.TCSANOW, attrs)
        except termios.error:
            pass  # Kitty may already have closed the pty.


class Attachment:
    def __init__(self, endpoint, stdin, stdout):
        self.endpoint = endpoint
        self.stdin = stdin
        self.stdout = stdout
        self.target = None
        self.control = None
        self.data = None
        self.spare = None          # waits for the second connection, opened while the first is still talking
        self.control_token = None
        self.welcome = None
        self.stream = None
        self.size = None
        self.resized = True
        self.input = TerminalInput()
        self.painted = False
        self.status = psp.Records()
        self.boundary = psp.Boundary()
        self.ports = self.published_ports = None
        self.dropped = False         # a lost connection kitty has not been told about: its forwards must stop
        self.status_pending = False
        self.owned = True
        self.held = ""             # input not sent yet: half an answer, or a key whose "take" failed
        self.held_by = 0.0
        self.take_failed = False
        self.ended = self.broken = None                  # how the program or its stream ended, seen while a key waited for its answer
        self.doubt = False                               # the line dropped with keys on it: nobody knows whether they arrived
        self.far_paste = self.close_paste = ""           # what ends the paste the program there is inside of; and that, when it is time
        self.link = ""             # the state kitty was told, one of kittymux_rexlink
        self.clock = None          # readable after the computer slept
        self.answer_by = None      # the line must carry something by then
        self.ask_at = time.monotonic() + QUIET           # when a server behind a tunnel is asked whether it is still there

    def own_request(self, mode):
        return "session.own_block", {"session_id": self.target["session_id"], "block_ids": [self.target["block_id"]], "mode": mode}

    def ticket_request(self):
        return "data.connect", {**self.target, "data_ref_id": "terminal", "subprotocol": TERMINAL}

    def ask_ahead(self):
        """What follows does not depend on each other's answers, so ask for all of it at once."""
        ask = lambda name, **args: (f"{TERMINAL_CREATOR}.{name}", {**self.target, "args": args})      # noqa: E731
        size = os.get_terminal_size(self.stdin)
        fresh = [self.ticket_request(), ask("process")] if self.data is None else []
        self.control.ahead(self.own_request("request"), *([ask("resize", columns=size.columns, rows=size.lines)] if size.columns and size.lines else []),
                           ask("ports"), ask("program_status"), *fresh)

    def open_ahead(self):
        found = []

        def dial():
            try:
                found.append(WebSocket.open(self.endpoint, "/api/data", TERMINAL))
            except (OSError, ProtocolError):
                pass                                # fresh_stream tries again, and says what is wrong
        opening = threading.Thread(target=dial, daemon=True)
        opening.start()

        def wait():
            opening.join(2 * HANDSHAKE_TIMEOUT)
            return found[0] if found else None
        self.spare = wait

    def own(self, mode):
        """The terminal has the size its owner asked for. "request" waits in line, "take" gets it now."""
        block = self.target["block_id"]
        result = self.control.call(*self.own_request(mode))
        for item in result.get("blocks") or []:
            if isinstance(item, dict) and item.get("block_id") == block:
                self.owned = item.get("owner") in (None, self.control.client_id)

    def _record_status(self, record):
        if not isinstance(record, dict) or record.get("state") not in psp.STATES or not isinstance(record.get("id", ""), str):
            return
        clean = {k: record[k][:limit] for k, limit in (("id", 128), ("app", 32), ("kind", 32), ("title", 192), ("msg", 2048))
                 if isinstance(record.get(k), str) and record[k].isprintable()}
        self.status.apply(dict(clean, state=record["state"]), time.monotonic())

    def publish_status(self):
        self.dropped = self.dropped or self.ports is None
        # Never splice an OSC into a split UTF-8 character or escape sequence.
        if self.boundary.feed(b""):
            self.status_pending = False
            self.write(psp.user_var(self.status.summary()) + ports.marker(self))
        else:
            self.status_pending = True

    def publish_link(self, state):
        if state != self.link:
            self.link = state
            self.write(f"\x1b]1337;SetUserVar={rexlink.VAR}={base64.b64encode(state.encode()).decode()}\x07".encode())

    def status_event(self, event):
        """Follow only this attachment's block on the existing control connection."""
        if event.get("type") == "event":
            event = event.get("payload")
        if not isinstance(event, dict) or event.get("type") != "session_event":
            return
        data = event.get("payload")
        if not isinstance(data, dict) or data.get("session_id") != self.target["session_id"]:
            return
        inner = data.get("event")
        if not isinstance(inner, dict):
            return
        block = inner.get("payload")
        if (inner.get("type") == "block_owner_changed" and isinstance(block, dict)
                and block.get("block_id") == self.target["block_id"]):
            self.owned = block.get("owner") in (None, self.control.client_id)
            return
        if inner.get("type") != "block_event":
            return
        if not isinstance(block, dict) or block.get("creator_name") != TERMINAL_CREATOR or block.get("block_id") != self.target["block_id"]:
            return
        payload = block.get("payload")
        if not isinstance(payload, dict):
            return
        if block.get("name") == "ports_changed":
            self.ports = ports.numbers(payload)
        elif block.get("name") == "program_status_changed":
            self._record_status(payload.get("record"))
        elif block.get("name") == "program_status_removed" and isinstance(payload.get("ids"), list):
            for key in payload["ids"]:
                if isinstance(key, str):
                    self.status.by_id.pop(key, None)
        else:
            return
        self.publish_status()

    def connect_control(self, query=None, ws=None):
        session = {"session_id": self.target["session_id"]} if self.target else {}
        if self.endpoint.link and self.data is None and ws is None:
            self.open_ahead()
        self.control = RexControl(self.endpoint, self.control_token, ws, attach=session)
        self.control_token = self.control.token
        try:
            if self.target is None:
                self.target = dict(zip(("session_id", "block_id"), resolve_block(self.control, query)))
                self.claim = kittymux_kept.hold(self.target["block_id"])
            else:
                self.control.call("session.attach", session)
            self.control.on_event = self.status_event
            if not self.endpoint.near:
                self.ask_ahead()
            self.own("request")
            self.size = None
            self.resize()
            self.status = psp.Records()
            self.ports = ports.initial(self)
            try:
                records = self.terminal("program_status").get("records")
            except ProtocolError:
                records = None  # older servers may decline this optional method
            if isinstance(records, list):
                for record in records:
                    self._record_status(record)
            self.publish_status()
            if self.data is not None:
                self.control.sent.clear()
        except BaseException:
            self.drop_control()
            raise

    def terminal(self, name, **args):
        return self.control.call(f"{TERMINAL_CREATOR}.{name}", {**self.target, "args": args})

    def winch(self, *_):
        self.resized = True

    def resize(self):
        self.resized = False
        size = os.get_terminal_size(self.stdin)
        if size != self.size and size.columns and size.lines:
            self.terminal("resize", columns=size.columns, rows=size.lines)
            self.size = size

    def write(self, data):
        clean = self.boundary.feed(data)
        view = memoryview(data)
        try:
            while view:
                view = view[os.write(self.stdout, view):]
        except OSError as err:
            raise Detach() from err
        if clean and self.status_pending:
            self.publish_status()

    def fresh_stream(self, hold=None):
        result = self.control.call(*self.ticket_request())
        try:
            ticket = base64.b64decode(result["ticket"] + "==", altchars=b"-_", validate=True)
            if len(ticket) != 16:
                raise ValueError
        except (KeyError, ValueError, TypeError):
            raise ProtocolError("invalid Rex data ticket") from None
        last_exit = self.terminal("process").get("last_exit")
        screen = self.terminal("format", format="vt", extra_cursor=True, extra_modes=True,
                               extra_style=True, extra_scrolling_region=True, max_bytes=49152)
        content = bytearray(screen["content"], "utf-8")

        def paint():
            self.painted = True
            if hold:
                hold.leave()
                # Rex sends the history again. Drop ours where the pane is only this client, or it would be there twice.
                self.write(b"\x1b[?1049l" + (b"\x1b[3J" if os.getsid(0) == os.getpid() else b""))
            self.write(b"\x1b[!p\x1b[2J\x1b[H" + content)
        ws = hold.dial(TERMINAL) if hold else self.spare and self.spare()
        self.data, self.welcome = open_data(self.endpoint, b"\x01" + ticket, ws, None if hold else paint)
        self.control.sent.clear()
        self.spare = None
        self.stream = TerminalStream(self.welcome.nonce)
        offset = len(content)
        while "id" in screen and not screen.get("eof"):
            blob = self.terminal("blob_read", id=screen["id"], offset=offset, max_bytes=49152)
            part = blob["data"].encode("utf-8")
            if not part and not blob["eof"]:
                raise ProtocolError("Rex terminal format returned an empty part")
            if hold:                                    # keep the warning and its controls until the last part
                if offset + len(part) > 64 * MAX_MESSAGE:
                    raise ProtocolError("Rex terminal picture is too large")
                content.extend(part)
            else:
                self.write(part)
            offset += len(part)
            if blob["eof"]:
                break
        if hold:
            hold.drain()
            paint()
        return last_exit

    def drop_data(self, *, graceful=False):
        if self.data is not None:
            self.data.close(graceful=graceful)
            self.data = None

    def drop_control(self, *, graceful=False):
        if self.control is not None:
            self.control.ws.close(graceful=graceful)
            self.control = None

    def recover(self, *, fresh=False):
        """Back to the same program, however long it takes. Ends only with Detach or Gone."""
        self.ports = self.broken = None
        self.publish_status()
        self.drop_data()
        deadline = time.monotonic() + self.welcome.keep_ms / 1000
        with rexhold.Hold(self) as hold:
            while True:
                try:
                    if not fresh and not hold.shown and time.monotonic() < deadline:
                        ws = hold.dial(TERMINAL)
                        if hold.shown:                  # our line is on the screen now, so only a new picture will do
                            ws.close()
                            continue
                        try:
                            self.data, welcome = open_data(self.endpoint, self.stream.resume(self.welcome), ws)
                        except ResumeRejected:
                            fresh = True
                            continue
                        if welcome.nonce != self.welcome.nonce:
                            raise ProtocolError("Rex changed the terminal channel during resume")
                        self.welcome = welcome
                        if not hold.shown:
                            if self.control is None:
                                self.connect_control(ws=hold.dial(CONTROL))
                            ports.resumed(self)
                            hold.drain()
                        if not hold.shown:
                            return None
                        self.drop_data()                 # a warning covered the old picture
                    fresh = True
                    if hold.shown:
                        self.drop_control()
                    if self.control is None:
                        self.connect_control(ws=hold.dial(CONTROL))
                    ports.resumed(self)
                    hold.settle()
                    return self.fresh_stream(hold)
                except (OSError, ProtocolError) as err:
                    self.drop_data()
                    if isinstance(err, Declined) and err.gone:
                        raise Gone() from None
                    if fresh or self.control is None or not isinstance(err, OSError):
                        self.drop_control()
                    hold.failed(err)

    def output(self):
        if self.broken:
            err, self.broken = self.broken, None
            raise err
        if self.ended:
            return self.ended
        while (message := self.data.message()) is not None:
            opcode, payload = message
            if opcode != 2:
                raise ProtocolError("expected binary stream data from Rex")
            vt, events = self.stream.feed(payload)
            self.write(vt)
            for event in events:
                if event.get("type") == "child_exited":
                    return event
        return None

    def draw_meanwhile(self, deadline):
        """Until the control connection has something, draw what the program prints."""
        control = self.control.ws.sock
        while not (self.broken or self.ended):
            ready = select.select([control, self.data.sock], [], [], remaining(deadline))[0]
            if self.data.sock in ready:
                try:
                    self.data.read()
                    self.ended = self.output()
                except OSError as err:
                    self.broken = err
            if control in ready:
                return

    def write_keys(self, data):
        """One write at a time: Rex does not keep the order of two. Once sent, it is never sent again."""
        data, self.close_paste = self.close_paste + data, ""
        opens, closes = rexhold.PASTE.decode(), rexhold.PASTE_END.decode()
        after = closes if self.input.paste and not self.input.discard else ""
        if after != self.far_paste:                      # without an answer either may be true. A shell at its prompt takes an end alone
            self.far_paste = opens + closes              # for a key, and an empty paste for nothing
        try:
            self.control.call(f"{TERMINAL_CREATOR}.write", {**self.target, "args": {"data": data}}, self.draw_meanwhile)
        except OSError:
            self.doubt = True
            raise
        self.far_paste = after

    def write_input(self, payload):
        now = time.monotonic()
        data, detach = self.input.feed(payload, now)
        waited = bool(self.held)
        data, self.held = self.held + data, ""
        if data and not self.owned and not self.take_failed:
            start = "" if detach else answer_start(data)
            # With no new payload the start already had its wait, here or in TerminalInput (a lone Esc).
            if start and (now < self.held_by if waited else payload):
                self.held_by = self.held_by if waited else now + ANSWER_WAIT
                data, self.held = data[:-len(start)], start
            elif from_a_person(data):
                # Another client, such as a phone, had it: whoever types gets their size. Nothing is written yet, so if
                # this fails the key is kept, and goes out after recovery without asking again.
                self.held, self.take_failed = data, True
                self.own("take")
                self.held = ""
        self.take_failed = False
        if data:
            self.write_keys(data)
        if detach:
            raise Detach()

    def wait_for_key(self, notice):
        self.ports = None
        self.status = psp.Records()
        self.publish_status()
        self.write(b"\x1b[0m\x1b[?25h\r\n" + notice.encode("ascii") + b" Press Enter to close.\r\n")
        self.input.wait_for_key(self.stdin)

    def run(self, query):
        try:
            self.follow(query)
        except Gone:
            self.wait_for_key("This session has ended.")

    def follow(self, query):
        self.clock = rexhold.wake_clock()
        self.connect_control(query)
        exit_event = self.fresh_stream()
        while exit_event is None:
            # Process messages read ahead with WELCOME before waiting for socket readiness.
            try:
                exit_event = self.output()
                if exit_event is not None:
                    break
                control, data = self.control.ws.sock, self.data.sock
                clock = [] if self.clock is None else [self.clock]
                ready, _, _ = select.select([self.stdin, control, data, *clock], [], [], 0.05)
                if data in ready:
                    self.data.read()
            except OSError as err:
                status = err.status if isinstance(err, Disconnected) else None
                if status in (1000, 4000):
                    self.wait_for_key("Rex terminal block closed.")
                    return
                exit_event = self.recover(fresh=status == 1013)
                continue

            try:
                # A response and the next status event may share one socket read.
                self.control.drain(readable=control in ready)
                now = time.monotonic()
                if control in ready or data in ready:
                    self.answer_by, self.ask_at = None, now + QUIET
                if woke := self.clock in ready:
                    rexhold.read_clock(self.clock)
                # A line that died, in the sleep or behind a tunnel, looks alive until it is used.
                if woke or not (self.endpoint.path or self.answer_by or now < self.ask_at):
                    self.control.ws.send(9, b"")
                    self.answer_by = now + (HANDSHAKE_TIMEOUT if woke else ANSWER)
                if self.answer_by and now > self.answer_by:
                    raise TimeoutError("the server does not answer")
                if self.resized:
                    self.resize()
                stdin = os.read(self.stdin, 4096) if self.stdin in ready else b""
                if self.stdin in ready and not stdin:
                    return
                self.write_input(stdin)
                if self.input.cut:                       # the line is back, and what it cut came only now: the same words, and a new picture
                    exit_event = self.recover()
            except OSError:
                # A write may have reached Rex before the reply dropped. Never replay it.
                self.answer_by = None
                self.drop_control()
                exit_event = self.ended or self.recover()

        code = exit_event.get("exit_code")
        detail = f" (exit {code})" if type(code) is int and code >= 0 else ""
        self.wait_for_key(f"Rex terminal exited{detail}.")

    def close(self):
        if self.clock is not None:
            os.close(self.clock)
        self.drop_data(graceful=True)
        self.drop_control(graceful=True)
        if self.painted:
            self.ports = None
            self.status = psp.Records()
            self.publish_status()
            self.write(b"\x1b[?1049l\x1b[!p\x1b[?1000;1002;1003;1004;1006;2004l\x1b[=0u\x1b[0m\x1b[?25h")


def attach(endpoint, query):
    stdin, stdout = sys.stdin.fileno(), sys.stdout.fileno()
    if not (os.isatty(stdin) and os.isatty(stdout)):
        raise ProtocolError("run rex attach in a terminal pane")
    if endpoint.link:
        rexssh.stay()
        rexssh.open_link(endpoint.link, ask=True)       # before the keys are ours: ssh may have a question
        in_use = rexssh.use(endpoint.link)              # noqa: F841 (held until this process ends)
    attachment = Attachment(endpoint, stdin, stdout)
    attachment.target = rexssh.find(endpoint.link, query) or None if endpoint.link else None
    winch = signal.signal(signal.SIGWINCH, attachment.winch)
    try:
        with raw_terminal(stdin):
            try:
                attachment.run(query)
            except Detach:
                pass
            finally:
                try:
                    attachment.close()
                except Detach:
                    pass  # The pane can be closed externally.
    finally:
        signal.signal(signal.SIGWINCH, winch)


def default_socket() -> str:
    """Default local Rex Unix socket: REX_SERVER, else $XDG_RUNTIME_DIR/rex/server.sock (falling back to legacy .../rex)."""
    if env := os.environ.get("REX_SERVER"):
        return env
    rt = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    modern = os.path.join(rt, "rex", "server.sock")
    legacy = os.path.join(rt, "rex")
    try:
        import stat
        if not os.path.exists(modern) and stat.S_ISSOCK(os.stat(legacy).st_mode):
            return legacy
    except OSError:
        pass
    return modern


def parse_args(argv):
    command_name = "kirx" if os.path.basename(sys.argv[0]) == "kirx" else "kittymux"
    parser = argparse.ArgumentParser(prog=f"{command_name} rex")
    server_help = "Rex Unix socket, loopback host:port or ssh://HOST (default: REX_SERVER or the local Rex socket)"
    parser.add_argument("-S", "--server", help=server_help)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("attach", "open"):
        command = commands.add_parser(name)
        command.add_argument("target", metavar="SESSION_OR_BLOCK")
        command.add_argument("-S", "--server", default=argparse.SUPPRESS, help=server_help)
        if name == "open":
            modes = command.add_mutually_exclusive_group()
            modes.add_argument("--tab", action="store_true", help="open a new tab (default)")
            modes.add_argument("--split", action="store_true", help="split the current tab")
    args = parser.parse_args(argv)
    if args.server is None:
        args.server = default_socket()
    try:
        args.endpoint = Endpoint.parse(args.server)
    except ValueError as err:
        parser.error(str(err))
    return args
