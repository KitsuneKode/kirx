"""One transient Find per kitty. All terminal data stays in this process."""
import base64
import colorsys
import json
import os
import sys
import time
from types import SimpleNamespace

from kitty.fast_data_types import cell_size_for_window, get_options, wcswidth
from kitty.marks import marker_from_function
from kitty.rgb import color_as_int
from kitty.tab_bar import as_rgb

import kittymux_agents as agents
import kittymux_switches as switches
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


def app_mark(win):
    # foreground_processes scans all of /proc per call. We only need the
    # foreground leader, once per visible group in the snapshot.
    try:
        from kitty.child import cmdline_of_pid
        argv = cmdline_of_pid(os.tcgetpgrp(win.child.child_fd))
        name = agents.agent_in(argv, win.user_vars)
        return agents.brand_of(name) if name else agents.TOOL_MARKS.get(agents.tool_in([argv]), "")
    except (OSError, TypeError, ValueError, ImportError):
        return ""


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
        # Stock kitty cannot remove just one override without disturbing other
        # colour layers. Match its native mark instead of mutating the profile.
        profile = origin.screen.color_profile.as_dict()
        self.quiet = profile.get("mark1_background", color_as_int(o.mark1_background))
        # Keep the native hue. Increase saturation for the current occurrence.
        h, sat, val = colorsys.rgb_to_hsv(*self.quiet.to_bytes(3, "big"))
        value = 255 if T.luminance(self.ui.p.bg) < .4 else 190
        if abs(value - val) < 36 and sat > .65:
            value = 150
        self.strong = int.from_bytes(bytes(round(x) for x in colorsys.hsv_to_rgb(h, min(1., sat * 3), value)), "big")
        self.mono = getattr(o.font_family, "family", None) or getattr(o.font_family, "system", None) or "monospace"
        self.px, self.resources = None, None
        if os.environ.get("KITTYMUX_NO_PIXELS") != "1" and switches.enabled("pxbar"):
            try:
                import kittymux_findpx as px
                import kittymux_pxbar
                kittymux_pxbar.hook_exit(boss)
                self.resources = px.dp.Resources()
                self.px = px
            except (ImportError, ValueError):
                pass
        overlay.set_title(origin.title)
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
        self.resources = None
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
        if key == "enter" and self.scope == 2 and self.hits:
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

    def count(self):
        count = f"{self.index+1} of {len(self.hits)}{'+' if self.more else ''}" if self.hits else ("No match" if self.query else "")
        if self.partial:
            count += " · limited"
        return count

    def field(self, width):
        ui, p = self.ui, self.ui.p
        bg, count = p.surface, self.count()
        modes = [S(" " + name + " ", p.text if i == self.scope else ui.ink(p.muted, p.track),
                   p.surface_hi if i == self.scope else bg, i == self.scope) for i, name in enumerate(F.SCOPES)]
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
        bg = self.strong if selected else self.quiet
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
        src = self.boss.window_id_map[self.origin].screen
        shift = 0 if page.alt else page.history - src.historybuf.count
        for y in range(min(screen.lines, page.height - top)):
            row = top + y
            text = page.line(row)
            start = page.starts[row - page.top]
            put(screen, 0, y, [S(text)])
            dest = screen.line(y)
            # Never copy raw cells across screens: combining text and hyperlink
            # indices belong to their original screen. Only copy display attrs.
            if page.alt != src.is_main_linebuf() and -page.history <= row < page.height and row + shift < src.lines:
                source = F.line_at(src, row + shift)
                if str(source) == text:
                    for x in range(min(screen.columns, src.columns)):
                        dest.apply_cursor(source.cursor_from(x), x)
            for hit, pos in self.hits:
                if hit is page and pos < start + len(text) and pos + len(self.query) > start:
                    left, end = max(0, pos-start), min(len(text), pos-start+len(self.query))
                    style = self.highlight(text, left, end-left, (hit, pos) == chosen)
                    x = wcswidth(text[:left])
                    c = screen.cursor.copy()
                    c.fg, c.bg, c.bold = as_rgb(style.fg), as_rgb(style.bg), style.bold
                    dest.apply_cursor(c, x, max(1, wcswidth(text[:end]) - x))
        return bool(chosen and chosen[0] is page and chosen[0].row(chosen[1]) < top + 3)

    def results(self, width, room):
        start = max(0, self.index - max(0, room // 2 - 1))
        tab, rows = None, []
        for i in range(start, len(self.hits)):
            page, pos = self.hits[i]
            win = self.boss.window_id_map.get(page.wid)
            if not win:
                continue
            if tab != page.tab:
                tab = page.tab
                label = clean(win.tabref().name or win.title) or "Terminal"
                if not hasattr(page, "mark"):
                    page.mark = app_mark(win)
                rows.append((label, page.mark, "", "", "", False))
            before, after = page.snippet(pos, width)
            n = len(self.query)
            rows.append(("", "", before, after[:n], after[n:], i == self.index))
            if len(rows) >= room:
                break
        return rows[:room]

    def cells(self, screen, bottom):
        ui, p = self.ui, self.ui.p
        if self.scope == 2:
            width = min(screen.columns, LIST)
            x = (screen.columns - width) // 2
            for y, (heading, _, before, match, after, selected) in enumerate(self.results(width, max(0, screen.lines-2)), 2):
                bg = p.surface_hi if selected else p.bg
                spans = [S("  " + heading, p.muted, bg, True)] if heading else [
                    S("› " if selected else "  ", p.text, bg), S(before, p.text, bg),
                    self.highlight(match, 0, len(match), selected), S(after, p.text, bg)]
                put(screen, x, y, ui.fit_line(spans, width, bg))
        width = min(screen.columns, FIELD)
        put(screen, screen.columns - width, screen.lines - 1 if bottom else 0, self.field(width))

    def pixels(self, overlay, bottom):
        px, s = self.px, overlay.screen
        cw, ch = cell_size_for_window(overlay.os_window_id)
        width, height = cw * s.columns, ch * s.lines
        scale = px.card.scale_for(ch)
        if width / scale < 200 or height / scale < 110:
            return False
        room = min(px.MAX_ROWS, int((height/scale - px.HEIGHT - px.PAD - 2*px.SHADOW) / px.ROW))
        rows = self.results(min(s.columns, LIST), room) if self.scope == 2 else []
        pic = px.render(self.ui.p, width, height, scale, self.query, self.scope, self.count(), rows,
                        self.strong, self.quiet, self.resources, self.mono)
        # Send only a picture to our own raw-mode reader. It returns a
        # transient graphics placement above the cells, without a disk cache.
        frame = dict(x=width-pic.width, y=height-pic.height if bottom else 0,
                     png=base64.b64encode(pic.png).decode("ascii"))
        overlay.write_to_child("\x1bP@kitty-cmd" + json.dumps(frame) + "\x1b\\")
        return True

    def draw(self, overlay):
        s = overlay.screen
        s.cursor.reset_display_attrs()
        s.erase_in_display(2)
        bottom = self.scope != 2 and self.preview(s)
        self.drawn = False
        if self.px:
            try:
                self.drawn = self.pixels(overlay, bottom)
            except Exception:
                self.px = None
        if not self.drawn:
            self.cells(s, bottom)
            overlay.write_to_child('\x1bP@kitty-cmd{"cells":true}\x1b\\')
        src = self.boss.window_id_map[self.origin].screen
        s.cursor_visible = not self.query and self.scope != 2 and src.cursor_visible and not src.scrolled_by
        if s.cursor_visible:
            s.cursor.x, s.cursor.y = src.cursor.x, src.cursor.y
            s.cursor.shape, s.cursor.blink = src.cursor.shape, False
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
