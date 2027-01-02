"""Reduce Rex's formatted active screen. Never interpret a live VT stream."""
from collections import Counter, defaultdict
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
    """Rex formats one active grid as nested inline HTML with literal newlines."""
    def __init__(self):
        super().__init__()
        self.rows = [[]]
        self.stack = [{}]

    def handle_starttag(self, tag, attrs):
        style = self.stack[-1].copy()
        for field in dict(attrs).get("style", "").split(";"):
            name, sep, value = field.partition(":")
            if sep:
                style[name.strip()] = value.strip()
        self.stack.append(style)

    def handle_endtag(self, tag):
        if len(self.stack) > 1:
            self.stack.pop()

    def handle_data(self, text):
        for i, part in enumerate(text.split("\n")):
            if i:
                self.rows.append([])
            if part:
                self.rows[-1].append((part, self.stack[-1]))


def spans(html):
    parser = Styles()
    parser.feed(html)
    return parser.rows


def focus(html):
    rows = spans(html)
    selected = set()
    labels = {}
    backgrounds = defaultdict(set)
    for n, runs in enumerate(rows, 1):
        line = "".join(text for text, _ in runs)
        label = re.search(r"\w", line)
        if not label:
            continue
        coverage = Counter()
        for text, style in runs:
            bg = style.get("background-color", style.get("background"))
            if bg:
                coverage[bg] += len(text)
            if not re.search(r"\w", text):
                continue
            if "invert(" in style.get("filter", ""):
                selected.add(n)
            marker = any(ch in line[:label.start()] for ch in "▌▶❯>")
            labels.setdefault(n, (label.start(), marker,
                                  style.get("font-weight") == "bold", style.get("color")))
        # A single accented column (htop sorts this way) does not make
        # another row with that colour across its full width unselected.
        for bg, count in coverage.items():
            if count >= len(line):
                backgrounds[bg].add(n)
    for group in backgrounds.values():
        for n in group:
            if (n-1 in labels or n+1 in labels) and not any(0 < abs(i - n) <= 2 for i in group):
                selected.add(n)
    for n, (indent, marker, bold, color) in labels.items():
        peers = [props for i, props in labels.items()
                 if i != n and abs(i - n) <= 2 and abs(props[0] - indent) <= (5 if marker else 1)]
        if peers and ((marker and not any(p[1] for p in peers)) or (bold and not any(p[2] for p in peers))):
            selected.add(n)
        if color and len(peers) > 1 and len({p[3] for p in peers}) == 1 and color != peers[0][3]:
            selected.add(n)
    return sorted(selected)


def compact(line):
    line = line.strip()
    if re.fullmatch(r"~?[─-╿▀-▟╲╱\s]*", line):
        return ""
    # A single left bar is often a selection marker. Preserve it beside text.
    line = re.sub(r"^(?:[▀-▋▍-▟]\s*)+", "", line)
    line = re.sub(r"[▀-▟\s]+$", "", line)
    return re.sub("[─-╿▀-▟]{5,}", "…", line)


def styles(html):
    return html.partition(">")[2].removesuffix("</div>").split("\n")


def cursor(vt):
    positions = re.findall(r"\x1b\[(\d+);(\d+)H", vt)
    return list(map(int, reversed(positions[-1]))) if positions else None


def snapshot(term, vt):
    page, modes = term.modes()
    html = term.capture("html")
    return dict(size=term.size, lines=term.capture().split("\n"), styles=styles(html),
                focus=focus(html), cursor=cursor(vt) if 25 in modes else None,
                visible=25 in modes, mouse=reporting(modes), screen=page, **term.pictures.info())


def diff(old, new, moving, full=False, colors=False):
    result = {k: v for k, v in new.items() if k not in ("lines", "styles")}
    changes = result["changes"] = []
    result["moving"] = moving
    if old.get("size") != new.get("size"):
        old = {}
    count = max(len(old.get("lines", [])), len(new["lines"]))
    for i in range(min(count, new.get("size", [0, count])[1])):
        raw = new["lines"][i] if i < len(new["lines"]) else ""
        text = raw if full else compact(raw)
        before = compact(old["lines"][i]) if i < len(old.get("lines", [])) else ""
        selected = (i + 1 in old.get("focus", [])) != (i + 1 in new["focus"])
        if not full and before == text and not (text and selected):
            continue
        if not full and not text and changes and not changes[-1]["text"]:
            if changes[-1].get("through", changes[-1]["line"]) == i:
                changes[-1]["through"] = i + 1
                continue
        change = dict(line=i + 1, text=text)
        if colors:
            change["html"] = new["styles"][i] if i < len(new["styles"]) else ""
        changes.append(change)
    return result


def display(data):
    flags = [data["screen"], "moving" if data["moving"] else "idle"]
    if data["mouse"]:
        flags.append("mouse")
    if data.get("pictures", 0) is None:
        flags.append("pictures ?")
    elif data.get("pictures"):
        flags.append(f"pictures {data['pictures']}")
        flags.extend("@%d,%d %dx%d" % tuple(box) for box in data["placements"][:3])
    if data.get("cursor"):
        flags.append("cursor %d,%d" % tuple(data["cursor"]))
    if not data["changes"]:
        flags.append("no text change")
    yield "%dx%d" % tuple(data["size"]) + " " + " ".join(flags)
    for change in data["changes"]:
        n = change["line"]
        mark = ">" if n in data["focus"] else " "
        if "through" in change:
            yield f" {n}-{change['through']} cleared"
        else:
            yield f"{mark}{n} " + change.get("html", change["text"])
    if timing := data.get("timing"):
        first = timing["first_ms"]
        settled = timing["settled_ms"]
        yield (f"first {first} ms" if first is not None else "no visible change") + (
            f", settled {settled} ms" if settled is not None else ", still moving") + f", {timing['changes']} changes"


def regions(frame):
    boxes = frame.get("placements", [])
    if not (isinstance(boxes, list) and len(boxes) <= 128 and
            all(isinstance(box, list) and len(box) == 4 and
                all(type(v) is int and 0 < v <= 99999 for v in box) for box in boxes)):
        raise ValueError("invalid picture placements")
    return boxes


def mask(line, row, boxes):
    spans = [(x, x+w) for x, y, w, h in boxes if y <= row < y+h]
    if not spans:
        return line
    result = []
    col = 1
    for char in line:
        advance = max(0, width(char))
        result.append(" " * advance if any(a <= col < b for a, b in spans) else char)
        col += advance
    return "".join(result).rstrip()


def comparable(frame, boxes):
    if not boxes:
        return frame
    lines = [mask(line, i, boxes) for i, line in enumerate(frame["lines"], 1)]
    styles = ["" if any(y <= i < y+h for _, y, _, h in boxes) else style
              for i, style in enumerate(frame["styles"], 1)]
    while lines and not lines[-1]:
        lines.pop()
    while styles and not styles[-1]:
        styles.pop()
    return dict(frame, lines=lines, styles=styles, pictures=0, placements=[])
