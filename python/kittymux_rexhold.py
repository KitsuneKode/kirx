"""A lost connection keeps its pane: the last screen, dimmed, one quiet line, and growing pauses between tries.

Keys typed meanwhile are refused in plain sight, never kept for later. native/rex-attach/src/hold.rs is the same in Rust,
word for word: tests/conformance_rexattach.py holds both to it."""
import errno
import os
import random
import re
import select
import signal
import socket
import subprocess
import threading
import time

import kittymux_rexlink as link
import kittymux_rexssh as rexssh
from kittymux_psp import Boundary

QUIET = 1.0                                             # a shorter gap is never mentioned, unless keys were on their way
READ = 2.0                                              # then the line stays at least this long
DOUBT = "Your last keys may not have arrived."
PAUSES = (.25, .5, 1, 2, 4, 8, 15, 30, 60)
SLOW = PAUSES.index(30)                                 # a server that answers and says no is not asked every second
LOCAL = PAUSES.index(15)                                # a socket on this computer costs nothing to try
PASTE, PASTE_END = b"\x1b[200~", b"\x1b[201~"
RETRY, PAUSE, CLOSE = "retry", "pause", "close"
_MOUSE = re.compile(rb"\x1b\[<(\d+);(\d+);(\d+)([Mm])")
_MOUSE_START = re.compile(rb"\x1b\[<[\d;]*$")
# Ends a sequence the line dropped in the middle of, so that ours is not read as the rest of it.
_FINISH = {Boundary.ESC: b"\\", Boundary.CSI: b"\x18", Boundary.STR: b"\x1b\\", Boundary.STR_ESC: b"\\", Boundary.ONE: b"B"}
_ENTER = b"\x1b[?2026l\x1b[>0u\x1b[?25;6;7;1004l\x1b[r\x1b[?1000;1006;2004h"
_ASK, _ASKED = b"\x1b[?1049h\x1b[2J\x1b[H", b"\x1b[?1049l"      # a question from ssh gets a clean screen. Ours waits beneath
_LEAVE = b"\r\x1b[0m\x1b[2K\x1b[<u\x1b[?1000;1006;2004l\x1b[?7;25h"


def reason(err):
    """(state, one sentence) for a failed try."""
    if isinstance(err, rexssh.Unlinked):
        return err.found.state, err.found.why
    code = getattr(err, "errno", None)
    if not isinstance(err, OSError):
        return link.REFUSED, getattr(err, "short", "The server did not accept kirX.")
    if code in (errno.ECONNREFUSED, errno.ENOENT):
        return link.REFUSED, "The Rex server is not running."
    return link.LOST, "Connection lost."


def notice(why, step, typed, paused, cols, ask="Retry now", doubt=False):
    """The line for this width: (text, actions from column, to column, action). Plain ASCII, so a letter is a column."""
    left = " ".join(filter(None, (why, DOUBT if doubt else "", "Typing is not sent." if typed else "", step)))
    middle = f"{why} Not sent." if typed else why
    short = "Not sent." if typed else why
    if doubt:
        middle, short = DOUBT, "Check keys"
    full = [(RETRY, ask, "Enter"), (PAUSE, "Pause", "Ctrl+P"), (CLOSE, "Close", "Ctrl+Q")]
    if paused:
        del full[1]
    small = [(action, name.split()[0], key.replace("Ctrl+", "^")) for action, name, key in full]
    bare = [(action, name, "") for action, name, _ in small]
    for text, actions, gap in ((left, full, 3), (left, small, 2), (middle, small, 2), (short, small, 2), (short, bare, 2), ("", bare, 2)):
        if doubt and not text:
            return short[:max(0, cols - 1)], []
        words = [f"{name} {key}".strip() for _, name, key in actions]
        width = sum(map(len, words)) + gap * (len(words) - 1)
        if len(text) + width + 4 <= cols:
            break
    col = max(1, cols - width)                          # one free column on the right, like the one on the left
    line, spots = (f" {text}" if text else "").ljust(col - 1), []
    for (action, name, key), word in zip(actions, words):
        spots.append((col, col + len(word) - 1, action))
        line += f"{name} \x1b[2m{key}\x1b[22m" if key else name
        line += " " * gap
        col += len(word) + gap
    line = line.rstrip()
    return (line if cols > width else ""), spots


def wake_clock():
    """Readable after the computer slept: the kernel cancels this timer when the wall clock jumps. Nothing ticks."""
    try:
        fd = os.timerfd_create(time.CLOCK_REALTIME, flags=os.TFD_NONBLOCK | os.TFD_CLOEXEC)
        os.timerfd_settime(fd, flags=os.TFD_TIMER_ABSTIME | os.TFD_TIMER_CANCEL_ON_SET, initial=2.0 ** 32)
        return fd
    except (AttributeError, OSError):                   # before Python 3.13: the next pause finds out
        return None


def read_clock(fd):
    try:
        os.read(fd, 8)
    except OSError:
        pass                                            # ECANCELED is the answer we wait for


def network_events():
    """Readable when an IPv4 address or any route comes or goes. Open only while a remote pane is without its server."""
    try:
        sock = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW | socket.SOCK_NONBLOCK | socket.SOCK_CLOEXEC, 0)
        sock.bind((0, 0x10 | 0x40 | 0x400))             # RTMGRP_IPV4_IFADDR, IPV4_ROUTE, IPV6_ROUTE
        return sock
    except (AttributeError, OSError):
        return None


class Hold:
    """One lost connection, from the moment it drops to the moment the pane shows its program again."""

    def __init__(self, pane):
        self.pane = pane
        self.since = time.monotonic()
        self.shown = self.paused = self.typed = self.asked = self.changed = self.met = False
        self.person = None                              # what ssh needs a person for, a kittymux_rexssh.Link
        self.why, self.state = "Connection lost.", link.LOST
        self.tries = 0
        self.at = self.tried = self.since
        self.paste = pane.input.paste
        self.tail = bytes(pane.input.buffer) if self.paste else b""
        self.detach_by = 0.0
        self.doubt = pane.doubt
        self.line, self.spots = None, []

    def __enter__(self):
        self.signal, self.bell = socket.socketpair()
        self.signal.setblocking(False)
        self.bell.setblocking(False)
        self.old = signal.set_wakeup_fd(self.bell.fileno(), warn_on_full_buffer=False)
        self.net = None if self.pane.endpoint.near else network_events()
        if self.pane.control:
            self.pane.control.ws.hold = self
        if self.doubt:
            self.show()
        return self

    def __exit__(self, *_):
        if self.pane.control:
            self.pane.control.ws.hold = None
        if self.pane.data:
            self.pane.data.hold = None
        signal.set_wakeup_fd(self.old)
        self.signal.close()
        self.bell.close()
        if self.net:
            self.net.close()
        self.leave()

    # --- the line ---------------------------------------------------------------------------------------------------

    def step(self):
        if self.paused:
            return "Not trying again."
        if self.asked:
            return "Trying now."
        if self.person:
            return "Its work is paused too." if self.state == link.ASLEEP else ""
        pause = PAUSES[max(0, min(self.tries, len(PAUSES)) - 1)]
        return "Trying again." if pause < 15 else "Trying again every minute." if pause == 60 else f"Trying again every {pause} s."

    def draw(self, resized=False):
        cols, rows = os.get_terminal_size(self.pane.stdin)
        ask = self.person and self.person.act or "Retry now"
        line, self.spots = notice(self.why, self.step(), self.typed, self.paused or bool(self.person), cols, ask, self.doubt)
        if resized or line != self.line:
            self.line = line
            # kitty kept the cursor on our line, wherever the new size put it.
            move = f"\r\x1b[J\x1b[{rows};1H" if resized else ""
            self.pane.write(f"{move}\x1b[0m\r\x1b[2K{line}\r".encode())

    def show(self):
        pane = self.pane
        if not self.shown:
            self.shown = True
            cols, rows = os.get_terminal_size(pane.stdin)
            pane.write(_FINISH.get(pane.boundary.state, b"") + f"\x1b[2*x\x1b[1;1;{rows};{cols};2$r\x1b[*x".encode() + _ENTER
                       + f"\x1b[{rows};1H".encode())
            pane.held, pane.take_failed = "", False     # what was not sent by now is not sent at all
            self.line = None
        self.draw()
        pane.publish_link(link.PAUSED if self.paused else self.state)

    def leave(self):
        """The program is about to be painted again, or the pane closes."""
        if not self.shown:
            return
        self.shown = False
        self.pane.input = type(self.pane.input)()
        self.pane.close_paste, self.pane.doubt = self.pane.far_paste, False
        self.pane.write(_LEAVE)
        self.pane.publish_link("")

    # --- keys and the pointer ---------------------------------------------------------------------------------------

    def follow_paste(self, data):
        """Is any of this inside a paste? Remembers whether one is still open."""
        data, self.tail = self.tail + data, b""
        start, end, before = data.rfind(PASTE), data.rfind(PASTE_END), self.paste
        if max(start, end) >= 0:
            self.paste = start > end
        if self.paste:
            self.tail = data[-5:]
        return before or max(start, end) >= 0

    def keys(self, data):
        from kittymux_rexattach import from_a_person
        now = time.monotonic()
        whole = self.tail + data
        if not self.follow_paste(data):
            data, self.tail = whole, b""
            if part := _MOUSE_START.search(data):
                data, self.tail = data[:part.start()], part[0]
            row = os.get_terminal_size(self.pane.stdin).lines
            for button, x, y, up in _MOUSE.findall(data):
                if self.shown and up == b"M" and int(button) == 0 and int(y) == row:
                    for first, last, action in self.spots:
                        if first <= int(x) <= last:
                            self.act(action)
            data = _MOUSE.sub(b"", data)
            action = {b"\r": RETRY, b"\n": RETRY, b"\x10": PAUSE, b"\x11": CLOSE}.get(data)
            if action and (self.shown or action != RETRY):
                return self.act(action)
            if data == b"\x1c\x1c" or data == b"\x1c" and now < self.detach_by:
                self.act(CLOSE)
            self.detach_by = now + .75 if data == b"\x1c" else 0.0
            if data == b"\x1c" or not from_a_person(data.decode("utf-8", "replace")):
                return None
        self.typed = True
        return self.show()

    def act(self, action):
        if action == CLOSE:
            from kittymux_rexattach import Detach
            raise Detach()
        if action == PAUSE and self.person:
            return
        if action == PAUSE and not self.paused:
            self.paused, self.asked, self.at = True, False, None
        else:
            self.paused, self.asked, self.at, self.tries = False, True, time.monotonic(), 0
        self.typed = False
        self.show()
        if action == RETRY and self.person:
            self.ask()

    def ask(self):
        """The person is here and wants it back: let ssh ask them, and wake the machine."""
        self.pane.write(_LEAVE + _ASK)
        try:                                            # the next try says how it went
            subprocess.run(["python3", rexssh.__file__, self.pane.endpoint.link, "ask"], stdout=subprocess.DEVNULL)
        finally:
            self.met = True
            self.pane.write(_ASKED + _ENTER)
            self.draw(resized=True)

    # --- waiting ----------------------------------------------------------------------------------------------------

    def soon(self, now):
        """The computer woke, or its network changed: now is a better time than the one we picked."""
        if not self.paused and not self.person:
            self.changed = True
            self.tries = min(self.tries, 3)
            self.at = min(self.at, max(now + .3, self.tried + 2))

    def wait(self, done=None, deadline=None):
        """Until `done` is readable, or without one until the next try. Keys, resizes and signals work meanwhile."""
        clock = self.pane.clock
        while True:
            now = time.monotonic()
            if not self.shown and now >= self.since + QUIET:
                self.show()
            if done is None and self.at is not None and now >= self.at:
                return
            if deadline is not None and now >= deadline:
                raise TimeoutError()
            times = [t for t in (self.at if done is None else deadline, None if self.shown else self.since + QUIET) if t is not None]
            watch = [self.pane.stdin, self.signal, *(x for x in (clock, self.net, done) if x is not None)]
            ready = select.select(watch, [], [], max(0, min(times) - now) if times else None)[0]
            if self.signal in ready:
                self.signal.recv(64)
            if self.pane.resized and self.shown:
                self.pane.resized = False
                self.draw(resized=True)
            if clock in ready:
                read_clock(clock)
                self.soon(time.monotonic())
            if self.net in ready:
                try:
                    while self.net.recv(65536):
                        pass
                except OSError:
                    pass
                self.soon(time.monotonic())
            if self.pane.stdin in ready:
                data = os.read(self.pane.stdin, 4096)
                if not data:
                    self.act(CLOSE)
                self.keys(data)
            if deadline is not None and self.paused:
                raise InterruptedError()                 # abandon this attempt, failed() waits for Retry
            if done in ready:
                return

    def drain(self):
        """Keys queued with the last reply still belong to the lost screen."""
        while select.select([self.pane.stdin], [], [], 1 if self.paste else 0)[0]:
            data = os.read(self.pane.stdin, 4096)
            if not data:
                self.act(CLOSE)
            self.keys(data)
            if self.paused:
                raise InterruptedError()

    def settle(self):
        """The server is back. Somebody who just lost keys reads that first."""
        if self.doubt and not self.paused:
            self.at = max(self.since + READ, time.monotonic())
            self.wait()

    def dial(self, protocol):
        """Connect in a thread: a name lookup or a silent network must not take the keys away."""
        from kittymux_rexattach import CONTROL, WebSocket
        self.met = False
        ours, theirs = socket.socketpair()
        result = []

        def connect():
            try:
                result.append(WebSocket.open(self.pane.endpoint, "/api/control" if protocol == CONTROL else "/api/data", protocol))
            except Exception as err:
                result.append(err)
            theirs.close()

        threading.Thread(target=connect, daemon=True).start()
        with ours:
            self.wait(ours)
        if self.met and isinstance(result[0], Exception):       # the person signed in meanwhile, and this try began before
            return self.dial(protocol)
        if isinstance(result[0], Exception):
            raise result[0]
        if self.paused:
            result[0].close()
            raise InterruptedError()
        result[0].hold = self
        return result[0]

    def failed(self, err):
        """Say why, and wait for the next try."""
        self.state, self.why = reason(err)
        self.person = err.found if isinstance(err, rexssh.Unlinked) and err.found.waits else None
        self.tries += 1
        if self.state == link.REFUSED and not isinstance(err, OSError):
            self.tries = max(self.tries, SLOW + 1)
        last = LOCAL if self.pane.endpoint.near else len(PAUSES) - 1
        if self.person:
            self.tries = len(PAUSES)                    # only looks whether another pane brought it back
        self.tries = min(self.tries, 3 if self.changed else last + 1)
        self.asked = self.changed = False
        self.tried = time.monotonic()
        if not self.paused:
            self.at = self.tried + PAUSES[self.tries - 1] * random.uniform(.9, 1.1)
        if self.shown:
            self.show()
        self.wait()
