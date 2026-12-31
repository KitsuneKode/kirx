"""Find in this kitty. Snapshot just the scrollable rows, preserving soft wraps."""
from array import array
from bisect import bisect_right
from collections import deque

MAX_HITS = 200
MAX_ROWS = 120_000
MAX_CHARS = 16_000_000
MAX_QUERY = 128
SCOPES = ("Pane", "Tab", "All")


def lower(text):
    # U+0130 is the one lowercase expansion. Keep offsets in original code points.
    return text.replace("İ", "i").lower().replace("ς", "σ")


def positions(text, needle):
    if needle:
        start = 0
        while (at := text.find(needle, start)) >= 0:
            yield at
            start = at + len(needle)


def line_at(screen, y):
    return screen.historybuf.line(-1 - y) if y < 0 else screen.line(y)


def shift(old, new):
    """Both lists run from the newest line to the oldest. How many lines `new` has in front of `old`, whose oldest ones may be gone; None when
    nothing of it is left. This is a Knuth-Morris-Pratt search, so a log of equal lines is not compared over and over."""
    if not old:
        return None
    back, k = [0], 0
    for line in old[1:]:
        while k and line != old[k]:
            k = back[k - 1]
        k += line == old[k]
        back.append(k)
    k = n = 0
    for n, line in enumerate(new, 1):
        while k and line != old[k]:
            k = back[k - 1]
        k += line == old[k]
        if k == len(old):
            break
    return n - k if k else None


class Page:
    def __init__(self, win, rows=MAX_ROWS, chars=MAX_CHARS):
        s = win.screen
        self.wid, self.tab = win.id, win.tab_id
        self.alt = not s.is_main_linebuf()
        self.history = 0 if self.alt else s.historybuf.count
        self.height, self.width = s.lines, s.columns
        self.scroll = 0 if self.alt else s.scrolled_by
        parts, size = [], 0
        for y in range(s.lines - 1, max(-self.history, s.lines - rows) - 1, -1):
            line = line_at(s, y)
            part = str(line) + ("" if line.last_char_has_wrapped_flag() else "\n")
            size += len(part)
            if size > chars:
                break
            parts.append(part)
        self.top = s.lines - len(parts)
        self.partial = self.top > -self.history
        parts.reverse()
        self.text = "".join(parts)
        self.folded = lower(self.text)
        self.starts = array("I", [0])
        for part in parts:
            self.starts.append(self.starts[-1] + len(part))

    def matches(self, query):
        return positions(self.text, query) if query != query.lower() else positions(self.folded, lower(query))

    def row(self, pos):
        return self.top + bisect_right(self.starts, pos) - 1

    def line(self, row):
        i = row - self.top
        return self.text[self.starts[i]:self.starts[i + 1]].rstrip("\n")

    def snippet(self, pos, width):
        before = self.text[max(0, pos - width // 3):pos].rsplit("\n", 1)[-1]
        return before, self.text[pos:pos + width].split("\n", 1)[0]

    def locate(self, win, pos):
        """Check the row again before scrolling. Output may have moved since capture."""
        s = win.screen
        if self.alt == s.is_main_linebuf() or s.columns != self.width:
            return None
        row = self.row(pos)
        moved = 0 if self.alt else self.moved(s)
        if moved is None:
            return None
        y = row - moved
        history = 0 if self.alt else s.historybuf.count
        if -history <= y < s.lines and str(line_at(s, y)) == self.line(row):
            return y
        return None

    def moved(self, screen):
        """How many lines went into the scrollback since the capture; None when that cannot be told. Until the scrollback is full its
        count says so. A full one drops a line for each new one and its count stands still, so look for the captured history in it."""
        buf = screen.historybuf
        if buf.count < self.history:
            return None                                  # it was cleared
        if buf.count < buf.ynum or not buf.count:
            return buf.count - self.history
        return shift([self.line(y) for y in range(-1, self.top - 1, -1)], (str(buf.line(i)) for i in range(buf.count)))


def search(pages, query):
    """Share the budget among panes, then present results in kitty's tab order."""
    if not query:
        return [], False
    waiting = deque((i, page.matches(query)) for i, page in enumerate(pages))
    hits = []
    while waiting and len(hits) <= MAX_HITS:
        i, matches = waiting.popleft()
        pos = next(matches, None)
        if pos is not None:
            hits.append((i, pos))
            waiting.append((i, matches))
    return [(pages[i], pos) for i, pos in sorted(hits[:MAX_HITS])], len(hits) > MAX_HITS


def match_ink(p, background):
    """Start from the more legible end of the theme on a solid highlight."""
    import kittymux_theme as theme
    ink = max((p.text, p.bg), key=lambda c: theme.contrast(c, background))
    return theme.ensure_contrast(ink, background, 4.5)


def click(bounds, hits, x, y):
    left, top, right, bottom = bounds
    if not (left <= x < right and top <= y < bottom):
        return "close", 0
    for x0, y0, x1, y1, action, index in hits:
        if x0 <= x < x1 and y0 <= y < y1:
            return action, index
    return None
