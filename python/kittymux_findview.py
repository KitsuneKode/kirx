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
import kittymux_logos as logos
import kittymux_switches as switches
import kittymux_barsize
import kittymux_find as F
import kittymux_kept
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
        argv = cmdline_of_pid(kittymux_kept.front(win.child))
        name = agents.agent_in(argv, win.user_vars)
        return logos.key_for_agent(name) if name else logos.key_for_tool(agents.tool_in([argv]))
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
        self.frame = self.pressed = None
        self.bounds, self.targets = (0, 0, 0, 0), []
        self.row_indices = []
        self.partial = self.more = False
        self.jump = self.timer = None
        self.pending = []
        self.moved = {}                 # pane: [the offset to go back to, the offset Find left it at]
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
        overlay._kirx_find = True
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
        overlay.actions_on_focus_change.append(self.focus)
        self.focus(overlay, overlay.is_focused)

    def focus(self, overlay, focused):
        # As in kitty's visual select, take the whole click including release.
        # A peer may be running a mouse-aware editor. Do not send it either half.
        from kitty.fast_data_types import redirect_mouse_handling
        if (focused and _rt.active in (None, self) and not self.boss.current_visual_select
                and self.boss.mouse_handler in (None, self.boss.visual_window_select_mouse_handler)):
            self.previous_handler = self.boss.mouse_handler
            self.boss.mouse_handler = self.mouse
            redirect_mouse_handling(True)
        elif not focused and self.boss.mouse_handler == self.mouse:
            redirect_mouse_handling(False)
            self.boss.mouse_handler = self.previous_handler
            self.pressed = None

    def mouse(self, event):
        from kitty.fast_data_types import GLFW_MOUSE_BUTTON_LEFT, GLFW_PRESS, GLFW_RELEASE
        if event.button != GLFW_MOUSE_BUTTON_LEFT or _rt.active is not self:
            return
        try:
            overlay = self.boss.window_id_map[self.overlay]
            g = overlay.geometry
            top = g.bottom - overlay.screen.lines * cell_size_for_window(overlay.os_window_id)[1]
            hit = F.click(self.bounds, self.targets, event.x - g.left, event.y - top)
            if event.window_id != self.overlay:
                hit = ("close", 0)
            if event.action == GLFW_PRESS:
                self.pressed = hit
            elif event.action == GLFW_RELEASE:
                pressed, self.pressed = self.pressed, None
                if hit and hit == pressed:
                    op, index = hit
                    if op == "scope":
                        overlay.write_to_child("\x1bP@kitty-cmd" + json.dumps({"scope": index}) + "\x1b\\")
                    elif op == "result":
                        self.jump = self.hits[index]
                        self.boss.mark_window_for_close(overlay)
                    else:
                        self.cancel()
        except Exception:
            self.cancel()

    def cancel(self, *args):
        self.jump = None
        self.finish()
        if overlay := self.boss.window_id_map.get(self.overlay):
            self.boss.mark_window_for_close(overlay)

    def finish(self, *args):
        if _rt.active is not self:
            return
        _rt.active = None
        self.focus(None, False)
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
        self.frame = None
        self.restore()
        for wid in self.pages:
            win = self.boss.window_id_map.get(wid)
            if win and self.cancel in win.watchers.on_close:
                win.watchers.on_close.remove(self.cancel)
        self.pages.clear()
        self.hits.clear()
        self.rows, self.chars = F.MAX_ROWS, F.MAX_CHARS

    def restore(self, *, keep_origin=False):
        self.pending.clear()
        for wid in self.marked:
            win = self.boss.window_id_map.get(wid)
            if win and win.current_marker_spec is None:
                win.screen.set_marker()
                win.refresh()
        self.marked.clear()
        for wid in list(self.moved):
            if keep_origin and wid == self.origin:
                continue
            if win := self.boss.window_id_map.get(wid):
                self.place(win)
            self.moved.pop(wid, None)

    def place(self, win, amount=None):
        """Scroll a pane for the preview, or with no amount back to what it showed. kitty raises the offset of a scrolled pane with every new
        line to hold its text still. The offset to go back to has to grow with it, except at the bottom: that one follows the output."""
        at = win.screen.scrolled_by
        saved = self.moved.setdefault(win.id, [at, at])
        if saved[0]:
            saved[0] += max(0, at - saved[1])
        scroll(win, saved[0] if amount is None else amount)
        saved[1] = win.screen.scrolled_by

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
        # The preview sets the viewport itself. Avoid scrolling home and
        # invalidating it twice for every keystroke in a long history.
        self.restore(keep_origin=self.scope != 2)
        pages = self.capture(origin)
        self.hits, self.more = F.search(pages, self.query)
        self.index = 0
        self.row_indices = []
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
        if key == "scope" and text in (0, 1, 2):
            self.scope = text
        elif key in ("tab", "shift+tab"):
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
        line = ui.spread([S(" ⌕ ", p.text, bg), S(text, p.text if self.query else ui.ink(p.muted, bg), bg),
                          S(" ", bg, p.text)], right, width, bg)
        # Locate the actual spans after the narrow field has dropped labels.
        buttons = []
        offset = 0
        for span in line:
            end = offset + wcswidth(span.text)
            for i, button in enumerate(modes):
                if span is button:
                    buttons.append((offset, end, i if len(right) == 4 else (self.scope + 1) % 3))
            offset = end
        return line, buttons

    def highlight(self, text, at, length, selected):
        p = self.ui.p
        bg = self.strong if selected else self.quiet
        fg = F.match_ink(p, bg) if selected else T.ensure_contrast(p.text, bg, 4.5)
        return S(text[at:at+length], fg, bg, selected)

    def preview(self, screen, cw, ch):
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
                self.place(win, max(0, win.screen.lines // 2 - row))
        if not page.alt:
            self.place(self.boss.window_id_map[self.origin], -top)
        src = self.boss.window_id_map[self.origin].screen
        shift = 0 if page.alt else page.history - src.historybuf.count
        bottom = False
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
                    if y < 3 and (hit, pos) == chosen:
                        # Leave the field still if the top hit is to its left.
                        cover = (self.px.FIELD + 2*self.px.SHADOW) * self.px.card.scale_for(ch) if self.px else FIELD*cw
                        bottom |= (screen.columns - wcswidth(text[:end])) * cw < cover
        return bottom

    def results(self, width, room):
        start = max(0, self.index - max(0, room // 2 - 1))
        tab, rows = None, []
        self.row_indices = []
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
                self.row_indices.append(None)
                rows.append((label, page.mark, "", "", "", False))
            before, after = page.snippet(pos, width)
            n = len(self.query)
            self.row_indices.append(i)
            rows.append(("", "", before, after[:n], after[n:], i == self.index))
            if len(rows) >= room:
                break
        return rows[:room]

    def cells(self, screen, bottom, cw, ch):
        self.frame, self.targets = None, []
        ui, p = self.ui, self.ui.p
        width = min(screen.columns, FIELD)
        col, row = screen.columns - width, screen.lines - 1 if bottom else 0
        self.bounds = (col*cw, row*ch, screen.columns*cw, (row+1)*ch)
        field, buttons = self.field(width)
        put(screen, col, row, field)
        for left, right, i in buttons:
            self.targets.append(((col+left)*cw, row*ch, (col+right)*cw, (row+1)*ch, "scope", i))
        if self.scope == 2:
            width = min(screen.columns, LIST)
            x = (screen.columns - width) // 2
            for y, (heading, _, before, match, after, selected) in enumerate(self.results(width, max(0, screen.lines-2)), 2):
                self.bounds = (min(col, x)*cw, 0, screen.columns*cw, (y+1)*ch)
                if not heading:
                    self.targets.append((x*cw, y*ch, (x+width)*cw, (y+1)*ch, "result", self.row_indices[y-2]))
                bg = p.surface_hi if selected else p.bg
                spans = [S("  " + heading, p.muted, bg, True)] if heading else [
                    S("› " if selected else "  ", p.text, bg), S(before, p.text, bg),
                    self.highlight(match, 0, len(match), selected), S(after, p.text, bg)]
                put(screen, x, y, ui.fit_line(spans, width, bg))

    def pixels(self, overlay, bottom):
        px, s = self.px, overlay.screen
        cw, ch = cell_size_for_window(overlay.os_window_id)
        width, height = cw * s.columns, ch * s.lines
        scale = px.card.scale_for(ch)
        if width / scale < 200 or height / scale < 110:
            return False
        room = min(px.MAX_ROWS, int((height/scale - px.HEIGHT - px.PAD - 2*px.SHADOW) / px.ROW))
        rows = self.results(min(s.columns, LIST), room) if self.scope == 2 else []
        signature = (width, height, scale, bottom, self.scope, rows, tuple(self.row_indices))
        edit_only = self.frame == signature
        pic = px.render(self.ui.p, width, height, scale, self.query, self.scope, self.count(), rows,
                        self.strong, self.quiet, self.resources, self.mono, edit_only)
        x, y = width - pic.width, height - pic.height if bottom else 0
        if not edit_only:
            self.bounds = (x, y, x + pic.width, y + pic.height)
            self.targets = [(x+l, y+t, x+r, y+b, op, self.row_indices[i] if op == "result" else i)
                            for l, t, r, b, op, i in pic.hits]
        self.frame = signature
        # Send only a picture to our own raw-mode reader. It returns a
        # transient graphics placement above the cells, without a disk cache.
        frame = dict(x=x+pic.offset[0], y=y+pic.offset[1], edit=edit_only,
                     png=base64.b64encode(pic.png).decode("ascii"))
        overlay.write_to_child("\x1bP@kitty-cmd" + json.dumps(frame) + "\x1b\\")
        return True

    def draw(self, overlay):
        s = overlay.screen
        s.cursor.reset_display_attrs()
        # ED2 deletes graphics too. Clear only text between field updates.
        if self.frame is None:
            s.erase_in_display(2)
        elif self.scope != 2 or self.frame[4] != 2:
            for y in range(s.lines):
                s.cursor.y = y
                s.erase_in_line(2, False)
        cell = cell_size_for_window(overlay.os_window_id)
        bottom = self.scope != 2 and self.preview(s, *cell)
        self.drawn = False
        if self.px:
            try:
                self.drawn = self.pixels(overlay, bottom)
            except Exception:
                self.px = None
        if not self.drawn:
            if self.frame is not None:
                s.erase_in_display(2)
                if self.scope != 2:
                    self.preview(s, *cell)
            self.cells(s, bottom, *cell)
            overlay.write_to_child('\x1bP@kitty-cmd{"cells":true}\x1b\\')
        src = self.boss.window_id_map[self.origin].screen
        s.cursor_visible = not self.query and self.scope != 2 and src.cursor_visible and not src.scrolled_by
        if s.cursor_visible:
            s.cursor.x, s.cursor.y = src.cursor.x, src.cursor.y
            s.cursor.shape, s.cursor.blink = src.cursor.shape, False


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
