"""One transient Find per kitty. All terminal data stays in this process."""
import sys
import time
from types import SimpleNamespace

from kitty.fast_data_types import get_options, wcswidth
from kitty.marks import marker_from_function
from kitty.rgb import color_as_int
from kitty.tab_bar import as_rgb

import kittymux_barsize
import kittymux_find as F
import kittymux_theme as T
import kittymux_timers
from kittymux_place import clean, clean_line
from kittymux_ui import Kit, S, line_cells

FIELD = 46
LIST = 72
MARK_DELAY = .065

# A config reload re-executes this module. Retire the old object with its own
# cleanup code, even if the reader has not processed a key since the upgrade.
_rt = sys.modules.setdefault("_kittymux_find_rt", SimpleNamespace(active=None))
if _rt.active is not None:
    _rt.active.cancel()


def start(boss, wid, reader):
    if _rt.active:
        _rt.active.cancel()
        return
    origin = boss.window_id_map.get(wid)
    if origin and origin.overlay_parent is None:
        overlay = boss.run_kitten_with_metadata(reader, window=origin)
        if overlay:
            _rt.active = Find(boss, origin, overlay)


def scroll(win, amount):
    s = win.screen
    delta = amount - s.scrolled_by
    if delta and s.is_main_linebuf():
        s.scroll(abs(delta), delta > 0)
        win.refresh()


def marker(query):
    needle = F.lower(query)
    sensitive = query != query.lower()

    def marks(line):
        for i in F.positions(line if sensitive else F.lower(line), query if sensitive else needle):
            yield i, i + len(query) - 1, 1
    return marker_from_function(marks)


def mark_next(timer_id):
    session = _rt.active
    if session and timer_id == session.timer:
        session.timer = None
        try:
            session.mark_peer()
        except Exception:
            session.cancel()


class Find:
    def __init__(self, boss, origin, overlay):
        self.boss, self.origin, self.overlay = boss, origin.id, overlay.id
        self.scope, self.query, self.index = 0, "", 0
        self.pages, self.hits, self.marked = {}, [], set()
        self.partial = self.more = False
        self.jump = self.timer = None
        self.pending = []
        self.moved = set()
        self.rows, self.chars = F.MAX_ROWS, F.MAX_CHARS
        o = get_options()
        colors = T.colors_from_options(o, color_as_int(o.background), color_as_int)
        self.ui = Kit(T.from_colors(colors), wcswidth)
        self.highlight_bg = colors.get("color11", self.ui.p.waiting)
        # Some kitty versions clear their tab-bar module cache *after* the
        # first load-config. The transient overlay still receives apply_options.
        def on_config(original):
            def apply(is_active):
                original(is_active)
                self.cancel()
            return apply
        kittymux_barsize._hook(overlay, "apply_options", on_config)
        overlay.add_kitten_result_processor(self.event)
        overlay.actions_on_removal.append(self.finish)

    def cancel(self, *args):
        self.jump = None
        self.finish()
        if overlay := self.boss.window_id_map.get(self.overlay):
            self.boss.mark_window_for_close(overlay)

    def finish(self, *args):
        if _rt.active is not self:
            return
        _rt.active = None
        self.release()
        if self.jump:
            page, pos = self.jump
            win = self.boss.window_id_map.get(page.wid)
            if win and (row := page.locate(win, pos)) is not None:
                self.boss.set_active_window(win, switch_os_window_if_needed=True)
                scroll(win, max(0, win.screen.lines // 2 - row))
        self.jump = None
        self.query = ""

    def release(self):
        self.restore()
        for wid in self.pages:
            win = self.boss.window_id_map.get(wid)
            if win and self.cancel in win.watchers.on_close:
                win.watchers.on_close.remove(self.cancel)
        self.pages.clear()
        self.hits.clear()
        self.rows, self.chars = F.MAX_ROWS, F.MAX_CHARS

    def restore(self):
        self.pending.clear()
        for wid in self.marked:
            win = self.boss.window_id_map.get(wid)
            if win and win.current_marker_spec is None:
                win.screen.set_marker()
                win.refresh()
        self.marked.clear()
        for wid in self.moved:
            if win := self.boss.window_id_map.get(wid):
                scroll(win, self.pages[wid].scroll)
        self.moved.clear()

    def capture(self, origin):
        pages = []
        self.partial = False
        windows = ([origin], origin.tabref(), self.boss.all_windows)[self.scope]
        for win in windows:
            if win.id == self.overlay or win.overlay_parent is not None:
                continue
            if win.id not in self.pages:
                if self.rows <= 0 or self.chars <= 0:
                    self.partial = True
                    continue
                page = F.Page(win, self.rows, self.chars)
                self.pages[win.id] = page
                self.rows -= len(page.starts) - 1
                self.chars -= len(page.text)
                win.watchers.on_close.append(self.cancel)
            page = self.pages[win.id]
            self.partial |= page.partial
            pages.append(page)
        return pages

    def update(self, origin):
        self.restore()
        pages = self.capture(origin)
        self.hits, self.more = F.search(pages, self.query)
        self.index = 0
        # Installing a native marker walks the entire history synchronously.
        # Coalesce typing and give kitty the event loop back between peers.
        if self.scope == 1 and self.hits:
            self.pending = [p.wid for p in pages if p.wid != self.origin and not p.partial]
            self.due = time.monotonic() + MARK_DELAY
            if self.pending and self.timer is None:
                self.timer = kittymux_timers.add(__name__, "mark_next", MARK_DELAY, False)

    def mark_peer(self):
        if not self.pending:
            return
        left = self.due - time.monotonic()
        if left <= 0:
            wid = self.pending.pop()
            win = self.boss.window_id_map.get(wid)
            # kitty drops flags from current_marker_spec. Preserve the original
            # by leaving it installed. Do not touch enormous truncated buffers.
            if win and win.current_marker_spec is None and next(self.pages[wid].matches(self.query), None) is not None:
                self.marked.add(wid)
                win.screen.set_marker(marker(self.query))
                win.refresh()
        if self.pending:
            self.timer = kittymux_timers.add(__name__, "mark_next", max(.005, left), False)

    def event(self, overlay, message):
        overlay.kitten_result = None
        if _rt.active is not self:
            return
        try:
            self.key(overlay, *message)
        except Exception:
            # A failed draw or a closing pane must never strand marks or log text.
            self.cancel()

    def key(self, overlay, key, text):
        origin = self.boss.window_id_map.get(self.origin)
        if not origin:
            return self.cancel()
        if key == "enter" and self.scope == 2:
            if self.hits:
                self.jump = self.hits[self.index]
                self.boss.mark_window_for_close(overlay)
            return
        if key in ("tab", "shift+tab"):
            self.scope = (self.scope + (1 if key == "tab" else -1)) % 3
        elif key == "type":
            self.query = (self.query + clean_line(text))[:F.MAX_QUERY]
        elif key == "backspace":
            self.query = self.query[:-1]
        elif key == "clear":
            self.query = ""
        elif key in ("enter", "down", "right", "shift+enter", "up", "left"):
            if self.hits:
                self.index = (self.index + (1 if key in ("enter", "down", "right") else -1)) % len(self.hits)
            return self.draw(overlay)
        elif key == "resize":
            self.release()
        self.update(origin)
        self.draw(overlay)

    def field(self, width):
        ui, p = self.ui, self.ui.p
        bg = p.surface
        count = f"{self.index+1} of {len(self.hits)}{'+' if self.more else ''}" if self.hits else ("No match" if self.query else "")
        if self.partial:
            count += " · limited"
        modes = [S(" " + name + " ", p.text if i == self.scope else ui.ink(p.muted, p.track),
                   p.bg if i == self.scope else p.track, i == self.scope) for i, name in enumerate(F.SCOPES)]
        right = [S(" " + count + " ", ui.ink(p.muted, bg), bg)] + modes
        if line_cells(right) > width - 10:
            right = [right[0], modes[self.scope]]
        if line_cells(right) > width - 5:
            right = [modes[self.scope]]
        if width < 24:
            count = f"{self.index+1}/{len(self.hits)}{'+' if self.more else ''}" if self.hits else ("0" if self.query else "")
            right = [S(" " + count + " ", p.muted, bg), modes[self.scope]]
        room = max(1, width - line_cells(right) - 5)
        text = self.query or "Find"
        while text and wcswidth(text) > room:
            text = text[1:]
        return ui.spread([S(" ⌕ ", p.text, bg), S(text, p.text if self.query else ui.ink(p.muted, bg), bg),
                          S(" ", bg, p.text)], right, width, bg)

    def highlight(self, text, at, length, selected):
        p = self.ui.p
        bg = self.highlight_bg if selected else T.blend(self.highlight_bg, p.bg, .32)
        fg = T.ensure_contrast(p.bg if selected else p.text, bg, 4.5)
        return S(text[at:at+length], fg, bg, selected)

    def preview(self, screen):
        page = self.pages[self.origin]
        top = max(page.top, -page.scroll)
        chosen = self.hits[self.index] if self.hits else None
        if chosen:
            target, at = chosen
            row = target.row(at)
            if target is page:
                if not top <= row < top + screen.lines:
                    top = max(page.top, min(0, row - screen.lines // 2))
            elif (win := self.boss.window_id_map.get(target.wid)) and not target.alt:
                self.moved.add(win.id)
                scroll(win, max(0, win.screen.lines // 2 - row))
        if not page.alt:
            self.moved.add(self.origin)
            scroll(self.boss.window_id_map[self.origin], -top)
        for y in range(screen.lines):
            row = top + y
            if row >= page.height:
                break
            text = page.line(row)
            start = page.starts[row-page.top]
            spans, last = [], 0
            for hit, pos in self.hits:
                if hit is page and pos < start + len(text) and pos + len(self.query) > start:
                    left, end = max(0, pos-start), min(len(text), pos-start+len(self.query))
                    spans.extend([S(text[last:left]), self.highlight(text, left, end-left, (hit, pos) == chosen)])
                    last = end
            put(screen, 0, y, spans + [S(text[last:])])
        return bool(chosen and chosen[0] is page and chosen[0].row(chosen[1]) == top)

    def results(self, screen):
        ui, p = self.ui, self.ui.p
        width = min(screen.columns, LIST)
        x = (screen.columns - width) // 2
        start = max(0, self.index - max(0, (screen.lines - 4) // 2))
        tab, y = None, 2
        for i in range(start, len(self.hits)):
            page, pos = self.hits[i]
            win = self.boss.window_id_map.get(page.wid)
            if not win:
                continue
            if tab != page.tab:
                tab = page.tab
                label = win.tabref().name or win.title
                put(screen, x, y, ui.fit_line([S("  " + clean(label), p.muted, p.bg, True)], width, p.bg))
                y += 1
            if y >= screen.lines:
                break
            selected = i == self.index
            bg = p.surface_hi if selected else p.bg
            before, after = page.snippet(pos, width)
            n = len(self.query)
            spans = [S("› " if selected else "  ", p.text, bg), S(before, p.text, bg),
                     self.highlight(after, 0, n, selected), S(after[n:], p.text, bg)]
            put(screen, x, y, ui.fit_line(spans, width, bg))
            y += 1

    def draw(self, overlay):
        s = overlay.screen
        s.cursor.bg = s.cursor.fg = 0
        s.cursor.bold = False
        s.erase_in_display(2)
        y = 0
        if self.scope == 2:
            self.results(s)
        elif self.preview(s):
            y = s.lines - 1
        width = min(s.columns, FIELD)
        put(s, s.columns - width, y, self.field(width))
        overlay.refresh()


def put(screen, x, y, spans):
    if y >= screen.lines:
        return
    c = screen.cursor
    c.x, c.y = x, y
    for span in spans:
        c.fg = as_rgb(span.fg) if span.fg is not None else 0
        c.bg = as_rgb(span.bg) if span.bg is not None else 0
        c.bold = span.bold
        screen.draw(clean_line(span.text))
