"""What comes from the keyboard of a Rex pane: keys, pastes, the detach chord, and the terminal's own answers.

The same as native/rex-attach/src/input.rs."""
import codecs
import os
import re
import time

PASTE_START = b"\x1b[200~"
PASTE_END = b"\x1b[201~"
DETACH = b"\x1c"
DETACH_CSI = b"\x1b[92;5u"
DETACH_PRESS = b"\x1b[92;5:1u"

# What a terminal sends by itself: answers to a program's questions, and focus coming or going. Nobody typed these.
_ANSWERS = re.compile(r"\x1b(?:\[(?:[IO]|\d+;\d+R|[?>=][\d;:]*[cRnu]|\??[\d;]*\$y|[\d;]+[nt])|[\]P_][^\x07\x1b]*(?:\x07|\x1b\\))")
# The start of such an answer, when the rest has not been read yet.
_ANSWER_START = re.compile(r"\x1b(?:\[[?>=]?[\d;:]*\$?|[\]P_][^\x07\x1b]*\x1b?)?")
ANSWER_WAIT = 0.1              # seconds the rest may take; after that it was a key, such as Alt+[


def answer_start(data):
    """Input that holds only the terminal's answers and the start of one more: that start. Otherwise "". """
    rest = _ANSWERS.sub("", data)
    return rest if rest and data.endswith(rest) and _ANSWER_START.fullmatch(rest) else ""


def from_a_person(data):
    """Is there a key, a paste or a click in this input, or only the terminal's own answers?"""
    return bool(_ANSWERS.sub("", data))


class TerminalInput:
    """Recognize local detach outside bracketed paste and decode UTF-8 across reads."""

    def __init__(self):
        self.paste = self.discard = False
        self.passed = 0             # a possible opener already delivered as an Escape key, or refused offline
        self.cut = False            # part of a paste was discarded, and nobody has been told
        self.buffer = bytearray()
        self.pending = b""
        self.detach_by = 0.0
        self.flush_by = 0.0
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

    def forget_keys(self):
        self.pending = b""
        self.decoder.reset()

    def interrupt(self):
        """The link broke. Keep matching even a single byte of an opener across the gap."""
        self.forget_keys()
        self.discard = self.paste or bool(self.buffer)
        self.passed = len(self.buffer)
        self.cut |= self.paste or len(self.buffer) > 1    # one byte of it is the Escape key

    def wait_for_key(self, stdin):
        """Consume a cut paste here too, before returning the terminal to the shell."""
        self.interrupt()
        while data := os.read(stdin, 4096):
            text, detach = self.feed(data, time.monotonic(), offline=True)
            if text or detach:
                break

    def feed(self, payload, now, *, offline=False):
        out = bytearray()
        if self.pending and now >= self.detach_by:
            out.extend(self.pending)
            self.pending = b""
        if not payload and self.buffer and not self.paste and not self.discard and now >= self.flush_by:
            # Escape must work on its own. Release it once, but keep matching the prefix.
            out.extend(self.pending)
            self.pending = b""
            out.extend(self.buffer[self.passed:])
            self.passed = len(self.buffer)
        self.buffer.extend(payload)
        pos = 0
        while pos < len(self.buffer):
            if self.paste:
                # Everything except ESC is literal, including the detach chord.
                stop = self.buffer.find(27, pos)
                if stop < 0:
                    stop = len(self.buffer)
                if not self.discard:
                    out.extend(self.buffer[pos:stop])
                pos = stop
                if pos == len(self.buffer):
                    break
            markers = (PASTE_END,) if self.paste else (PASTE_START, PASTE_END, DETACH, DETACH_CSI, DETACH_PRESS)
            marker = next((m for m in markers if self.buffer.startswith(m, pos)), None)
            if marker is None and self.buffer[pos] == 27 and any(m.startswith(self.buffer[pos:]) for m in markers):
                break
            end = pos + (len(marker) if marker else 1)
            if marker in (DETACH, DETACH_CSI, DETACH_PRESS):
                if self.pending:
                    return self.decoder.decode(out), True
                self.pending = marker
                self.detach_by = now + 0.75
            else:
                out.extend(self.pending)
                self.pending = b""
                if marker == PASTE_START:
                    self.paste = True
                    self.discard |= offline
                    self.cut |= self.discard
                if not self.discard and (marker != PASTE_END or self.paste):
                    out.extend(self.buffer[max(pos, self.passed):end])
                if marker == PASTE_END:
                    self.paste = False
            pos = end
            if not self.paste:
                self.discard = False
        del self.buffer[:pos]
        self.passed = max(0, self.passed - pos)
        if self.buffer and not self.paste:
            if offline:
                self.discard = True
                self.cut |= len(self.buffer) > 1
                self.passed = len(self.buffer)
            elif payload:
                self.flush_by = now + 0.05
        return self.decoder.decode(out), False
