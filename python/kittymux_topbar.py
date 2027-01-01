"""Horizontal tabs. Kitty owns the drag and the cell row, we own its picture and pixel spans."""
from __future__ import annotations

import os
from typing import NamedTuple

MIN_TAB, MAX_TAB = 42, 240
BUTTON, PAD, PAGE = 30, 6, 21
PROJECT, PROJECT_MAX = 0.14, 144
TILE, PILL, FONT = 18, 30, 13
CROSS, CLOSE_WIDTH = 12, 20
FADE, BADGE = 10, 6
PIPE = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "assets", "shaders", "kittymux-topbar.pipeline")


def config(gated, font_size, hide_single):
    """Only reserve the extra space when this kitty can draw the strip."""
    import kittymux_cards as cards
    import kittymux_layout as layout
    if not cards.available() or not os.path.isfile(PIPE):
        return gated
    import kittymux_barpx  # noqa: F401
    # Terminal metrics vary with the font. Aim for 29 pt including
    # kitty's one cell (about 1.3 em), using equal outer and inner pads.
    margin = max(0, (29 - 1.3 * float(font_size or 11)) / 2)
    if "custom_shaders " in gated:
        gated = gated.replace(layout.PXBAR_PIPELINE, PIPE).replace(cards.PIPE, PIPE)
    else:
        gated += f"custom_shaders {PIPE}\n"
    return gated + f"tab_bar_margin_height {margin:g} {margin:g}\ntab_bar_min_tabs {2 if hide_single else 1}\n"


class Strip(NamedTuple):
    left: float
    widths: tuple
    start: int
    overflow: bool
    limit: float

    @property
    def shown(self):
        return len(self.widths)

    @property
    def end(self):
        return self.left + sum(self.widths)

    def bounds(self):
        x = self.left
        for width in self.widths:
            yield x, x + width
            x += width


CHROME = 56  # tile, gaps and the close button
READABLE = 64


def plan(width, natural, important, active, start=None, project=PROJECT_MAX):
    """Reserve the active title first. Grant whole short names or at least 64 px of ink."""
    left = PAD + BUTTON + min(project, width * PROJECT)
    limit = width - PAD - 3 * BUTTON
    count = len(natural)
    overflow = max(natural) + MIN_TAB * (count - 1) > limit - left
    if overflow:
        left += PAGE
        limit -= PAGE
    room = limit - left
    # Keep the same number of visible neighbours when the selection changes.
    cap = min(max(natural), max(MIN_TAB, room - 2 * MIN_TAB))
    shown = min(count, max(1, 1 + int((room - cap) // MIN_TAB)))
    if start is None:
        start = active - shown + 1
    first = max(0, min(start, count - shown))
    desired = natural[first:first + shown]
    widths = [MIN_TAB] * shown
    remaining = room - MIN_TAB * shown
    chosen = active - first
    if 0 <= chosen < shown:
        widths[chosen] = min(desired[chosen], MIN_TAB + remaining)
        remaining -= widths[chosen] - MIN_TAB
    others = [i for i in range(shown) if i != chosen]
    for priority in (True, False):
        labelled = []
        for i in others:
            if important[first + i] != priority:
                continue
            minimum = min(desired[i], CHROME + READABLE)
            if minimum - MIN_TAB <= remaining:
                widths[i] = minimum
                remaining -= minimum - MIN_TAB
                labelled.append(i)
        # Share leftover space between labels, stopping each at its measured width.
        for n, i in enumerate(sorted(labelled, key=lambda i: desired[i])):
            extra = min(desired[i] - widths[i], remaining / (len(labelled) - n))
            widths[i] += extra
            remaining -= extra
    return Strip(left, tuple(widths), first, overflow, limit)


def layout(bar, rows, active, width, scale, pal, resources, dragging=False):
    """Freeze measurements and priority until a structural change or selection."""
    key = (tuple(r.tab_id for r in rows), active, width, scale)
    old = getattr(bar, "_kirx_strip", None)
    # Kitty activates a tab after hovering it during a native drag. A shorter
    # preview must not move the drop target out from under the pointer.
    if old and old.width == width and old.total == len(rows) and dragging:
        return old.strip
    if getattr(bar, "_kirx_view", None) != key:
        import kittymux_barpx as b
        cr = b.cairo.Context(b.cairo.ImageSurface(b.cairo.FORMAT_ARGB32, 1, 1))
        pt = b.dp.Painter(cr, scale, pal, resources)
        natural = tuple(min(MAX_TAB, CHROME + pt.text_w(r.title, FONT, family=b.UI) + 2) for r in rows)
        important = tuple(not r.muted and r.state in (*b.SPOKEN, "done", "unread") for r in rows)
        project = min(PROJECT_MAX, 16 + max(len(r.project) for r in rows) * 8)
        first = old.strip.start if old else 0
        params = width / scale, natural, important, active
        candidate = plan(*params, first, project)
        bar._kirx_page = max(active - candidate.shown + 1, min(active, candidate.start))
        bar._kirx_metrics = params, project
        bar._kirx_view = key
    params, project = bar._kirx_metrics
    return plan(*params, bar._kirx_page, project)


class Item(NamedTuple):
    tab_id: int
    title: str
    project: str
    mark: str
    state: str
    active: bool
    ask: str
    muted: bool = False


def _tab(pt, row, x, width, cy, alpha):
    import kittymux_barpx as b
    p = pt.p
    if row.active:
        b._surface(pt, x + 1, cy - PILL / 2, width - 2, PILL, p.bar, alpha)
    left = x + min(10, max(3, (width - TILE - CLOSE_WIDTH) / 2))
    pt.tile(left, cy - TILE / 2, row.mark, TILE)
    if not row.muted and row.state in (*b.SPOKEN, "working", "done", "unread"):
        bx, by = left + TILE - 1, cy - TILE / 2 + 1
        half = b.STEP if row.state == "working" else BADGE
        fill = b.row_fill(p.bar, pt.dark, alpha) if row.active else (p.bar, float(alpha >= 1))
        pt.cr.save()
        pt.cr.set_operator(b.cairo.OPERATOR_SOURCE)
        pt.fill_rrect(bx - half, by - BADGE, 2 * half, 2 * BADGE, BADGE, *fill)
        pt.cr.restore()
        if row.state == "done":
            pt.dot(bx, by, 3, p.ok)
        else:
            b.state_mark(pt, bx, by, row, p)
    start = left + TILE + b.STEP
    room = x + width - CLOSE_WIDTH - start
    # A title can grow while the geometry is frozen. Omit it rather than
    # replacing a short name with two letters of a much longer one.
    title = row.ask or row.title
    labelled = room >= READABLE or (room > 0 and pt.text_w(title, FONT, family=b.UI) <= room)
    if labelled:
        b._faded(pt, start, cy, title, FONT, p.alert if row.ask else p.text if row.active else p.muted,
                 room, family=b.UI)
    if row.active or row.ask:
        b.cross(pt, x + width - CROSS, cy, p.alert if row.ask else p.muted)
    return "" if labelled else title


def render(rows, strip, pal, width, y, height, scale, alpha, resources, insert=None):
    """One clamped PNG. Bottom bars leave transparent pixels above the strip."""
    import kittymux_barpx as b
    import kittymux_cards as cards
    import kittymux_tabhover as hover
    cairo = b.cairo
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, y + height)
    cr = cairo.Context(surface)
    cr.translate(0, y)
    if alpha < 1:
        pal = b.th.glass_ink(pal, alpha)
    else:
        cr.set_source_rgba(*b.dp.rgb(pal.bar))
        cr.rectangle(0, 0, width, height)
        cr.fill()
    pt = b.dp.Painter(cr, scale, pal, resources)
    w, cy = width / scale, height / scale / 2
    active = next((r for r in rows if r.active), rows[0])
    b._sidebar_icon(pt, PAD + BUTTON / 2, cy, pal.muted)
    b._faded(pt, PAD + BUTTON + 3, cy, active.project, FONT, pal.text,
             strip.left - (PAGE if strip.overflow else 0) - PAD - BUTTON - 10, weight=b.SEMIBOLD, family=b.UI)
    right = w - PAD - BUTTON / 2
    b._search_icon(pt, right - BUTTON * 2, cy, pal.muted)
    b._activity_icon(pt, right - BUTTON, cy, pal.muted)
    if any(not r.muted and r.state in b.NEEDS for r in rows):
        pt.dot(right - BUTTON + b.STEP, cy - b.STEP, 3, pal.accent)
    b._stroke(pt, pal.muted, 1.4, ((right - 5, cy), (right + 5, cy)), ((right, cy - 5), (right, cy + 5)))
    visible = rows[strip.start:strip.start + strip.shown]
    tips = [_tab(pt, row, x, end - x, cy, alpha) for row, (x, end) in zip(visible, strip.bounds())]
    if strip.overflow:
        for side, edge, more in ((-1, strip.left, strip.start > 0), (1, strip.limit, strip.start + strip.shown < len(rows))):
            cx = edge + side * PAGE / 2
            b._stroke(pt, pal.muted if more else pal.faint, 1.4,
                      ((cx - side * 2, cy - 4), (cx + side * 2, cy), (cx - side * 2, cy + 4)))
            if more:
                grad = cairo.LinearGradient(edge * scale, 0, (edge - side * FADE) * scale, 0)
                grad.add_color_stop_rgba(0, *b.dp.rgb(pal.bar, .85))
                grad.add_color_stop_rgba(1, *b.dp.rgb(pal.bar, 0))
                cr.set_source(grad)
                cr.rectangle(edge * scale, 0, -side * FADE * scale, height)
                cr.fill()
    if insert is not None:
        pos = next((i for i, r in enumerate(visible) if r.tab_id == insert), strip.shown)
        pt.fill_rrect(strip.left + sum(strip.widths[:pos]) - 1, cy - 12, 2, 24, 1, pal.accent)
    hover.store(surface, y, height, scale, strip, visible, tips, pt)
    return cards.png(surface)


class Frame(NamedTuple):
    strip: Strip
    spans: tuple
    width: int
    y: int
    height: int
    scale: float
    total: int
    following: int = 0

    def drop_spans(self, x):
        # Kitty treats the final insertion boundary as EOF. The last visible
        # tab can still have a neighbour on the next page.
        end = self.spans[-1][2]
        if self.following and x < end:
            return (*self.spans, (self.following, end, end + 1))
        return self.spans

    def at(self, x, y):
        if not self.y <= y < self.y + self.height:
            return "", 0
        pos = x / self.scale
        if PAD <= pos < PAD + BUTTON:
            return "sidebar", 0
        i = int((pos - self.width / self.scale + PAD + 3 * BUTTON) // BUTTON)
        if 0 <= i < 3:
            return ("search", "activity", "new")[i], 0
        if self.strip.overflow:
            if self.strip.left - PAGE <= pos < self.strip.left:
                return "previous", 0
            if self.strip.limit <= pos < self.strip.limit + PAGE:
                return "next", 0
        for tid, left, right in self.spans:
            if left <= x < right:
                close = x >= right - CLOSE_WIDTH * self.scale and abs(y - self.y - self.height / 2) <= 10 * self.scale
                return ("close" if close else "tab"), tid
        return "", 0


def clear(bar):
    if getattr(bar, "_kirx_strip", None):
        import kittymux_pxbar as px
        bar._kirx_strip = bar._kirx_signature = bar._kirx_down = bar._kirx_view = None
        px.restore_background(bar.os_window_id)


def publish(bar, data, collect):
    from kitty.constants import version
    from kitty.fast_data_types import get_boss, get_options, mark_os_window_dirty, pt_to_px, viewport_for_window, wakeup_main_loop
    import kittymux_barsize as bs
    import kittymux_pxbar as px
    import kittymux_start
    if tuple(version)[:3] not in ((0, 49, 1), (0, 51, 1)) or not kittymux_start.pictures_ready():
        return False
    if PIPE not in get_options().custom_shaders or getattr(get_options(), "background_tint", 0):
        return False
    from kitty.shaders.slang import CUSTOM_END_PROGRAM, load_shader_programs as loader
    if PIPE not in loader.custom_shaders or loader.custom_shader_errors or CUSTOM_END_PROGRAM not in loader.last_built_custom_shaders:
        return False
    osw = bar.os_window_id
    boss = get_boss()
    tm = boss.os_window_map.get(osw)
    if tm is None or not bs.bar_shown(tm):
        return False
    area, rect, width, h, _, _ = viewport_for_window(osw)
    scale = pt_to_px(72, osw) / 96
    y = area.bottom if rect.top >= area.bottom else 0
    height = h - y if y else area.top
    if not (300 * scale <= width <= px.PIC_MAX_PX and 30 * scale <= height and y + height <= px.PIC_MAX_PX
            and width * (y + height) <= 16_777_216):  # encoder's input limit
        return False
    rows, pal = collect(bar.draw_data, data)
    if not rows:
        return False
    active = next((i for i, r in enumerate(rows) if r.active), 0)
    dragging = bool(getattr(tm, "tab_being_dropped", None) or getattr(tm, "window_drag_over_me", False))
    strip = layout(bar, rows, active, width, scale, pal, px._resources(), dragging)
    insert = getattr(bar, "tab_drop_insert_before", None)
    if insert is None:
        insert = getattr(bar, "window_drop_insert_before", None)
    alpha = px.material_alpha(osw)
    visible = rows[strip.start:strip.start + strip.shown]
    # A hidden tab's activity only affects the toolbar dot. In particular
    # don't re-encode a bottom picture for a change outside the page.
    next_i = strip.start + strip.shown
    following = rows[next_i].tab_id if next_i < len(rows) else 0
    sig = (visible, following, len(rows), rows[active].project, any(not r.muted and r.state in ("waiting", "limited") for r in rows),
           strip, pal, width, y, height, scale, alpha, insert)
    if sig != getattr(bar, "_kirx_signature", None):
        px.hook_exit(boss)
        png = render(rows, strip, pal, width, y, height, scale, alpha, px._resources(), insert)
        if px.active(osw):
            px.clear(osw)
        boss.set_background_image(px.PLACEHOLDER, (osw,), False, "clamped", png_data=png)
        mark_os_window_dirty(osw)
        wakeup_main_loop()
        spans = tuple((row.tab_id, round(x * scale), round(end * scale))
                      for row, (x, end) in zip(visible, strip.bounds()))
        bar._kirx_strip = Frame(strip, spans, width, y, height, scale, len(rows), following)
        bar._kirx_signature = sig
    return True


def install(new_pass, palette, px_row, question, log, dump=None):
    """Hook the entire pass. Kitty truncates the list before the last draw_tab call."""
    from kitty.tab_bar import TabBar
    import kittymux_barsize as bs

    def collect(draw_data, data):
        import kittymux_scan
        kittymux_scan.ensure_started()
        new_pass()
        pal = palette(draw_data)
        rows = (px_row(tab, pal) for tab in data if tab.tab_id > 0)
        return tuple(Item(r.tab_id, r.title, r.project, r.mark, r.state, r.active, question(r.tab_id), r.muted)
                     for r in rows), pal

    def make(original):
        def update(bar, data):
            try:
                if not bar.is_vertical and bar.laid_out_once and data and publish(bar, data, collect):
                    if dump:
                        for row in bar._kirx_signature[0]:
                            dump(row.tab_id, title=row.title, alert=row.ask)
                    bar.last_laid_out_tabs, bar.tab_extents = data, ()
                    s = bar.screen
                    s.cursor.x = s.cursor.y = s.cursor.bg = s.cursor.fg = 0
                    s.erase_in_display(2, False)
                    return bar._update_edge_defaults(False)
            except Exception:
                log(data[0] if data else None, 1)
            clear(bar)
            return original(bar, data)
        return update
    bs._hook(TabBar, "update", make)
    from kitty.fast_data_types import get_options
    from kitty.window import Window
    import sys
    pending = getattr(sys.modules.get("_kittymux_start_rt"), "shaders", ())
    if PIPE in pending or PIPE in get_options().custom_shaders:
        import kittymux_cards
        bs._hook(Window, "update_effective_padding", kittymux_cards.padding)


def mouse(tm, frame, x, y, button, action):
    """Leave ordinary left presses and motion to kitty's native DND path."""
    from kitty.fast_data_types import GLFW_MOUSE_BUTTON_LEFT as left, GLFW_MOUSE_BUTTON_MIDDLE as middle
    from kitty.fast_data_types import GLFW_MOUSE_BUTTON_RIGHT as right, GLFW_PRESS, GLFW_RELEASE, get_boss
    import kittymux_barsize as bs
    bar = tm.tab_bar
    kind, tid = frame.at(x, y)
    if button not in (left, middle, right):
        return False
    if button != left:
        kind = ("close" if button == middle else "menu") if tid else ""
    if action == GLFW_PRESS:
        bar._kirx_down = None
        if kind == "tab":
            return False
        bar._kirx_down = button, kind, tid
        return True
    down = getattr(bar, "_kirx_down", None)
    if action != GLFW_RELEASE:
        return False
    if not down or down[0] != button:
        # Kitty clears its click history when the first click switches tabs.
        # Activate just before dispatching that release, using kitty's own
        # click test, so the next click can still complete a double-click.
        if button == left and tid and tm.active_tab is not tm.tab_for_id(tid):
            from kitty.fast_data_types import get_tab_being_dragged
            clicks = tm.recent_tab_bar_mouse_events.copy()
            clicks.add(button, 0, action, x, y, tid)
            target = tm.tab_for_id(tid)
            if target and clicks.click_count() == 1 and not get_tab_being_dragged()[1]:
                tm.set_active_tab(target)
        return False
    bar._kirx_down = None
    if down != (button, kind, tid):
        return True
    if kind == "menu":
        bs._open_tab_menu(tm, tid, x, y)
    elif kind == "close":
        close(get_boss(), frame, tid)
    elif kind == "sidebar":
        import kittymux_layout as layout
        layout.save(layout.state_dir(), os.getpid(), layout.Layout("left", "full"))
        bs._timers().add(bs.__name__, "_reload_config", 0.01, False)
    elif kind in ("previous", "next"):
        import kittymux_scan
        step = frame.strip.shown * (1 if kind == "next" else -1)
        bar._kirx_page = frame.strip.start + step
        kittymux_scan.refresh_bar(tm)
    elif kind == "activity":
        kit = os.path.join(os.path.dirname(os.path.realpath(__file__)), "modal-kit.py")
        anchor = frame.y if frame.y else frame.height
        get_boss().run_kitten_with_metadata(kit, args=("activity", "--pointer", str(int(x)), str(anchor)),
                                           window=tm.active_tab.active_window)
    elif kind:
        bs._px_action(tm, kind)
    return True

def close(boss, frame, tid):
    """Use the shared question and its Cancel policy as soon as it is installed."""
    try:
        import kittymux_ask
    except ModuleNotFoundError as exc:
        if exc.name != "kittymux_ask":
            raise
        import kittymux_pxbar
        return kittymux_pxbar.close_tab(boss, tid)
    box = next(((x, frame.y, end, frame.y + frame.height) for tab, x, end in frame.spans if tab == tid), None)
    kittymux_ask.ask_close(boss, [tid], anchor_rect=box)
