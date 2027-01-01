"""Reduce Rex's formatted active screen. Never interpret a live VT stream."""
from collections import defaultdict
from html.parser import HTMLParser
import re
import unicodedata

def width(text):
    try:
        from wcwidth import wcswidth
        return wcswidth(text)
    except ImportError:
        return sum(0 if unicodedata.combining(c) else 1 + (unicodedata.east_asian_width(c) in "WF")
                   for c in text)


def locate(lines, label):
    for y, line in enumerate(lines, 1):
        if label and label in line:
            return width(line[:line.index(label)]) + 1, y
    raise ValueError("text not visible")


def reporting(modes):
    return bool({9, 1000, 1002, 1003} & modes)


def mouse(modes, x, y, button):
    if not reporting(modes):
        raise ValueError("app has not enabled mouse reporting")
    if 1016 in modes:
        raise ValueError("pixel mouse mode is unsupported")
    if 1006 in modes:
        pos = f"\033[<{button};{x};{y}"
        return pos + "M" + ("" if button else pos + "m")
    if 1015 in modes:
        return f"\033[{button+32};{x};{y}M" + ("" if button else f"\033[35;{x};{y}M")
    if max(x, y) > 95 and 1005 not in modes:
        raise ValueError("coordinate exceeds legacy mouse encoding")
    pos = chr(x + 32) + chr(y + 32)
    return "\033[M" + chr(button + 32) + pos + ("" if button or 9 in modes else "\033[M#" + pos)


class Styles(HTMLParser):
    def __init__(self):
        super().__init__()
        self.line = 1
        self.reverse = set()
        self.background = defaultdict(set)
        self.stack = []

    def handle_starttag(self, tag, attrs):
        self.stack.append(dict(attrs).get("style", ""))

    def handle_endtag(self, tag):
        if self.stack:
            self.stack.pop()

    def handle_data(self, text):
        for i, part in enumerate(text.split("\n")):
            self.line += bool(i)
            if re.search(r"\w", part):
                for style in self.stack:
                    if "invert(" in style:
                        self.reverse.add(self.line)
                    if color := re.search(r"background(?:-color)?:\s*([^;]+)", style):
                        self.background[color[1]].add(self.line)


def focus(html):
    styles = Styles()
    styles.feed(html)
    selected = styles.reverse
    for rows in styles.background.values():
        if len(rows) == 1 and styles.line > 1:
            selected.update(rows)
    return sorted(selected)


def compact(line):
    if len(re.findall("[▀-▟]", line)) >= 4:
        if not re.search(r"\w", line):
            return "[art]"
        line = re.sub(r"[▀-▟][▀-▟ ]{3,}", "[art]", line)
    return re.sub("[─-╿▀-▟]{5,}", "…", line)


def styles(html):
    # The outer HTML container ends on the last occupied row. Keep its
    # closing tag out of diffs when only the number of rows changes.
    body = html.partition(">")[2].removesuffix("</div>")
    return body.split("\n")


def snapshot(term, vt):
    # Rex can restore the character under the cursor after the final CUP.
    cursors = re.findall(r"\x1b\[(\d+);(\d+)H", vt)
    cursor = list(map(int, reversed(cursors[-1]))) if cursors else None
    page, modes = term.modes()
    html = term.capture("html")
    return dict(size=term.size, lines=term.capture().split("\n"), styles=styles(html),
                focus=focus(html), cursor=cursor,
                visible=25 in modes, mouse=reporting(modes), screen=page)


def diff(old, new, moving, full=False, colors=False):
    result = {k: v for k, v in new.items() if k not in ("lines", "styles")}
    changes = result["changes"] = []
    result["moving"] = moving

    def row(frame, i):
        return tuple(frame[k][i] if i < len(frame.get(k, [])) else "" for k in ("lines", "styles"))

    for i in range(max(len(old.get("lines", [])), len(new["lines"]))):
        text, html = row(new, i)
        if not full and row(old, i) == (text, html) and ((i + 1 in old.get("focus", [])) == (i + 1 in new["focus"])):
            continue
        if not full and not old and not text.strip():
            continue
        if not full and not colors and changes and changes[-1]["text"] == "[art]" and compact(text) == "[art]":
            if changes[-1].get("through", changes[-1]["line"]) == i:
                changes[-1]["through"] = i + 1
                continue
        if not full or i < len(new["lines"]):
            change = dict(line=i + 1, text=text if full else compact(text.rstrip()))
            if colors:
                change["html"] = html
            changes.append(change)
    return result


def display(data):
    x, y = data["cursor"] or ("?", "?")
    state = "moving" if data["moving"] else "idle"
    flags = [data["screen"], state]
    if data["mouse"]:
        flags.append("mouse")
    if not data["visible"]:
        flags.append("hidden")
    yield "%dx%d" % tuple(data["size"]) + f" cursor {x},{y} " + " ".join(flags)
    for change in data["changes"]:
        n = change["line"]
        mark = ">" if n in data["focus"] else " "
        end = "-" + str(change["through"]) if "through" in change else ""
        yield f"{mark}{n}{end} " + change.get("html", change["text"])
