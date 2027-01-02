"""Keys go out at once and in order, and their answers are taken later: on a far machine every wait is felt.

Only `client.action` keeps the order of two requests on one connection. Two plain `terminal.write` overtake each other. A server
that does not say it has this line (`ordered_after`) gets one write at a time. Twin: native/rex-attach/src/typed.rs."""
import json
import os
import select
import time
from collections import namedtuple

from kittymux_rexapi import TERMINAL_CREATOR, Declined, ProtocolError, refusal
from kittymux_rexendpoint import HANDSHAKE_TIMEOUT
from kittymux_rexinput import PASTE_END, PASTE_START

ACTION = "client.action"
# What may be without an answer. It fits the buffer of a local socket (Endpoint.connect asks for a large one), so sending does not
# block, even when nobody reads.
MANY, MUCH = 64, 32 << 10
END = PASTE_END.decode()
# Closes a paste nobody knows the state of. A shell at its prompt takes an end alone for a key, and an empty paste for nothing.
EITHER = PASTE_START.decode() + END

# `paste` ends the paste the program is inside of after these keys. None: no keys.
Sent = namedtuple("Sent", "method size paste")


def remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError("Rex response timed out")
    return seconds


class Typed:
    def __init__(self):
        self.ordered = False                # the server has said that it keeps the order
        self.sent = {}
        self.bytes = 0
        self.due = None                     # the next answer comes by then, or the line is dead

    def push(self, request_id, sent):
        self.sent[request_id] = sent
        self.bytes += sent.size
        self.due = self.due or time.monotonic() + HANDSHAKE_TIMEOUT

    def take(self, request_id):
        sent = self.sent.pop(request_id, None)
        if sent:
            self.bytes -= sent.size
            self.due = time.monotonic() + HANDSHAKE_TIMEOUT if self.sent else None
        return sent

    def full(self):
        return len(self.sent) >= MANY or self.bytes >= MUCH

    def has_keys(self):
        return any(s.paste is not None for s in self.sent.values())

    def paste(self, now):
        """The program is in the state `now`, or in one that the keys on their way bring."""
        return now if all(s.paste in (None, now) for s in self.sent.values()) else EITHER


class Typing:
    """The part of an Attachment that sends."""

    def action(self, name, args):
        return {**self.target, "action": f"{TERMINAL_CREATOR}.{name}", "args": args}

    def call_in_line(self, name, **args):
        """A call that waits for its answer, but keeps its place behind the keys where the server can do that."""
        try:
            answer = self.control.call(ACTION, self.action(name, args))
        except Declined:                    # an older server, or this answer again
            return self.terminal(name, **args)
        self.control.typed.ordered |= isinstance(answer.get("ordered_after"), str)
        result = answer.get("result")
        if not isinstance(result, dict):
            raise ProtocolError(f"invalid Rex result for {name}")
        return result

    def send(self, name, args, paste=None):
        control, payload = self.control, self.action(name, args)
        typed, method = control.typed, payload["action"]
        if not typed.ordered:
            del payload["action"]
        # From here on it counts as sent, also when sending fails.
        typed.push(str(control.request_id + 1), Sent(method, len(json.dumps(payload)), paste))
        control.request(ACTION if typed.ordered else method, payload)
        if not typed.ordered:
            self.settle()

    def answered(self, message):
        """True if this was the answer to something sent here. An error in it is an error now, though nobody waited."""
        typed = self.control.typed
        sent = typed.take(message.get("id"))
        if sent is None:
            return False
        refusal(message, sent.method)
        if sent.paste is not None:
            self.far_paste = typed.paste(sent.paste)
        return True

    def wait_answers(self, done):
        """Take answers, and draw what the program prints."""
        control = self.control
        control.drain(readable=False)
        while control.typed.due and not done():
            self.draw_meanwhile([control.ws.sock], control.typed.due)
            if select.select([control.ws.sock], [], [], remaining(control.typed.due))[0]:
                control.drain()

    def room(self):
        self.wait_answers(lambda: not self.control.typed.full())

    def settle(self):
        if self.control is not None:
            self.wait_answers(lambda: False)

    def settle_quietly(self):
        """Rex forgets what it has not done yet when the connection closes. The terminal may be gone already, so draw nothing."""
        control, deadline = self.control, time.monotonic() + HANDSHAKE_TIMEOUT
        if control is None:
            return
        control.on_event = None
        while control.typed.due:
            try:
                control.drain(readable=bool(select.select([control.ws.sock], [], [], 0)[0]))
                if control.typed.due:
                    select.select([control.ws.sock], [], [], remaining(deadline))
            except Declined:
                continue
            except (OSError, ProtocolError):
                return

    def draw_meanwhile(self, answer, deadline):
        """Until one of `answer` can be read, draw what the program prints."""
        while not (self.broken or self.ended):
            ready = select.select([*answer, self.data.sock], [], [], remaining(deadline))[0]
            if self.data.sock in ready:
                try:
                    self.data.read()
                    self.ended = self.output()
                except OSError as err:
                    self.broken = err
            if any(sock in ready for sock in answer):
                return

    def last_words(self, err):
        """A key behind the end of the program finds no block. That answer can overtake the end itself, on the other connection."""
        try:
            self.draw_meanwhile([], time.monotonic() + HANDSHAKE_TIMEOUT)
        except TimeoutError:
            raise err from None

    def write_keys(self, data):
        self.room()
        data, self.close_paste = self.close_paste + data, ""
        after = END if self.input.paste and not self.input.discard else ""
        if after != self.far_paste:
            self.far_paste = EITHER         # until the answer, either may be true
        self.send("write", {"data": data}, after)

    def new_size(self):
        size = os.get_terminal_size(self.stdin)
        return size if size != self.size and size.columns and size.lines else None

    def first_size(self):
        """The size in `ask_ahead`. `size_now` takes the answer."""
        size = self.new_size()
        return [(ACTION, self.action("resize", {"columns": size.columns, "rows": size.lines}))] if size else []

    def size_now(self):
        self.resized = False
        if size := self.new_size():
            self.call_in_line("resize", columns=size.columns, rows=size.lines)
            self.size = size

    def resize(self):
        self.resized = False
        if size := self.new_size():
            self.room()
            self.send("resize", {"columns": size.columns, "rows": size.lines})
            self.size = size
