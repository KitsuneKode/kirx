"""Heuristics over final Rex captures. No interpretation of PTY output."""
import re

from . import screen


BAD = re.compile(r"\b(?:undefined|NaN|Traceback|TypeError|SyntaxError|RangeError|ReferenceError)\b|"
                 r"\[object Object\]|panicked at|panic:|\bat .{0,160}\.[jt]sx?:\d+|segmentation fault", re.I)


def inspect(term, text, moving):
    status = term.exit()
    if status is not None:
        if text.lstrip().startswith("bwrap:"):
            raise ValueError("bwrap setup failed: " + text.strip().splitlines()[0][:180])
        if status.get("signal") or status.get("exit_code", -1) < 0:
            return "signal", status.get("signal", status.get("exit_code", -1))
        if status["exit_code"]:
            return "exit", status["exit_code"]
    if match := BAD.search(text):
        return "trace or invalid value", match.group()[:80]
    if status is not None:
        page, modes = term.modes()
        if page == "alternate" or screen.reporting(modes):
            return "terminal not restored", dict(screen=page, mouse=screen.reporting(modes))
        return "quit", 0
    if not moving:
        # A soft wrap in a full-screen UI can signal overflow. Shell output
        # routinely wraps by design. Rex cannot recover clipped characters.
        cols = term.size[0]
        if term.modes()[0] == "alternate" and any(screen.width(line.rstrip()) > cols
                                                   for line in term.capture(unwrap=True).split("\n")):
            return "overflow", cols
    return None


def overlap(wide, narrow):
    """Two formerly separate labels painted on top of each other.

    Look for a long matching prefix with at least two spaces filled by
    characters from one other row at a consistent horizontal offset.
    """
    sources = [(i, part.strip()) for i, line in enumerate(wide.splitlines())
               for part in re.split("[│┃]| {3,}", line) if len(part.strip()) >= 6 and re.search(r"\w", part)]
    for row, line in enumerate(narrow.splitlines(), 1):
        line = line.strip()
        if len(line) < 14 or not re.search(r"\w", line):
            continue
        for index, label in sources:
            if len(label) < len(line) or label[:4] != line[:4]:
                continue
            changed = [i for i, ch in enumerate(line) if ch != label[i]]
            if len(changed) < 2 or any(label[i] != " " for i in changed):
                continue
            for other, behind in sources:
                if index == other or abs(index - other) > 2:
                    continue
                for offset in range(-changed[0], len(behind) - changed[-1]):
                    if all(behind[i + offset] == line[i] for i in changed):
                        return row


def comparable(line):
    # A new run can show a different elapsed time. Keep surrounding text
    # and whitespace so an actual remnant next to a duration is still seen.
    if re.fullmatch(r"[▀-▟\s]*", line):
        return ""
    return re.sub(r"\b\d+(?:\.\d+)?(?=\s?(?:ms|µs|ns)\b)", "#", line.rstrip())
