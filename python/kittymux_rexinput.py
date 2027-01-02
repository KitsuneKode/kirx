"""What comes from the keyboard of a Rex pane: keys, pastes, the detach chord, and the terminal's own answers.

The same as native/rex-attach/src/input.rs."""
import codecs
import re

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
        self.paste = False
        self.buffer = bytearray()
        self.pending = b""
        self.detach_by = 0.0
        self.flush_by = 0.0
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

    def feed(self, payload, now):
        out = bytearray()
        if self.pending and now >= self.detach_by:
            out.extend(self.pending)
            self.pending = b""
        if self.buffer and not self.paste and now >= self.flush_by:
            out.extend(self.pending)
            out.extend(self.buffer)
            self.pending = b""
            self.buffer.clear()
        self.buffer.extend(payload)
        if payload:
            self.flush_by = now + 0.05
        pos = 0
        while pos < len(self.buffer):
            markers = (PASTE_END,) if self.paste else (PASTE_START, DETACH, DETACH_CSI, DETACH_PRESS)
            marker = next((m for m in markers if self.buffer.startswith(m, pos)), None)
            if marker is None:
                if self.buffer[pos] == 27 and any(m.startswith(self.buffer[pos:]) for m in markers):
                    break
                out.extend(self.pending)
                self.pending = b""
                out.append(self.buffer[pos])
                pos += 1
            else:
                pos += len(marker)
                if marker in (PASTE_END, PASTE_START):
                    out.extend(self.pending)
                    self.pending = b""
                    out.extend(marker)
                    self.paste = marker == PASTE_START
                elif self.pending:
                    return self.decoder.decode(out), True
                else:
                    self.pending = marker
                    self.detach_by = now + 0.75
        del self.buffer[:pos]
        return self.decoder.decode(out), False
