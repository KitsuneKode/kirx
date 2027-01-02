"""The sidebar as a picture (docs/design/PARITY.md). kitty shows it as the OS window's background image through blank
tab-bar cells (kittymux_pxbar). Pure: no kitty imports. Needs a painter (kittymux_paint).

One visual system: an 8 px step, 18 px text lines, one radius, two text sizes, one accent. A row is its agent's or
program's mark in one ink, its title, and at most one state mark: an accent dot (needs you), three dots (working), a green
tick (finished, not seen yet), a red exclamation mark (failed). Tiles keep their own colours.

Two orders of the same rows: by project, one line each, with room for a short question beside the title; and by
activity (needs you, failed, working, done, the rest), where a row also says its project, its age and what it is doing.

Column 0 of the picture is a row map the shader reads for hover and the close cross (assets/shaders/kittymux-pxbar.slang):
one marker colour per tab row, alternating, the bar's own colour everywhere else. The shader paints column 0 back.
"""
from __future__ import annotations

import contextlib
import io
import struct
import sys
import zlib
from dataclasses import dataclass

import kittymux_agents as _agents
import kittymux_logos as _logos
import kittymux_paint as dp
import kittymux_groups as G
import kittymux_rail
import kittymux_theme as th

_AGENT_MARKS = frozenset(
    k for k in (*(_logos.key_for_agent(a) for a in _agents.AGENTS), *_agents.AGENTS, *_agents.BRANDS.values()) if k
)

UI = dp.UI_FONT
STEP = 8            # every distance is this or half of it
INSET = STEP        # rows sit this far in from each edge
PAD = 2 * STEP      # what a row holds starts here
MARK = 16           # plain one-colour mark (used by pane headers)
TILE = int(dp.TILE_SIZE)      # 20 pt rounded brand tile
TILE_GAP = 10                 # logical pt between tile stack and title (matches approved mockup)
STACK_STEP = int(dp.STACK_STEP)
STACK_RING = dp.STACK_RING
STACK_MAX = dp.STACK_MAX
MIN_TITLE_ROOM = 88           # narrow bars trim the stack before squeezing the tab name
TEXT_X = PAD + TILE + TILE_GAP
LINE = 18           # one line of text
SUB_LINE = 16       # second line of a project row: waiting question, error, path or status
ROW_PAD = 7         # above and below a row's text: one line makes a 32 px row
PROJECT_ROW_H = 46  # fixed two-line project row: waiting questions never push rows below them
ACTIVE_R = 10       # the one radius
HEADER_H = 44
LABEL_H = 32        # a group's label, with the space above it
MORE_H = 24
T_TITLE, T_META = 13, 11.5
FADE = 24           # a title too long for its row fades out over this much
WAIT_LABELS = {"permission": "Waiting for permission", "question": "Asks a question"}
READ_WIDTH = 98
READ_SHORT_WIDTH = 56
MESSAGE_PAD = 7
MESSAGE_GAP = 4
MESSAGE_LINES = 2   # by activity, what an agent asks may take this many
MAP_STEP = 6        # the row map's marker colours: the bar's red channel +6 and +12 (rows), +18 (the scale run)
GLASS_VEIL = 0.25   # the active row's own alpha on glass: enough to land on its colour, thin enough to keep the wallpaper
SCALE_RUN = 8       # column 0's last pixels: a run of round(8 × scale) device px in the scale marker, so the shader knows the scale
LIST_X, LIST_DOT_R = 3, 1.1   # the list mark (Ideas): three dots, a line after each
LIST_LINE, LIST_STROKE = (6, 14), 1.4
ALERT_X, ALERT_Y = 14, 9                # the header's marks, right of and above the icon's middle, or nearer where the bar ends sooner
ALERT_STEP = 12               # from the request's mark to the failure's below it
MARK_PEN = 1.6                # the state marks' pen, and the cross's
NEEDS_R = 3.5                 # needs you: the dot, the widest of the header's marks
DONE_TICK = (-2.6, .2), (-.6, 2.4), (2.8, -2.2)       # finished, from its middle
FAILED_W, FAILED_STEM, FAILED_GAP = 2, 5, 1.6         # failed: how wide the stroke and its dot are, the stroke's height, and the room between them
COUNT_MARK = 7                # the room of a state mark before a folded group's number, and the gap after it
COUNT_GAP = 4
BOTTOM = 12         # logical px kept clear at the bottom for the scale run
MEDIUM, SEMIBOLD, REGULAR = dp.MEDIUM, dp.SEMIBOLD, dp.REGULAR

RAIL_MAX = 130      # logical px: narrower than this the bar is the rail
NEEDS = ("waiting", "limited")
SPOKEN = G.SPOKEN


@dataclass(frozen=True)
class Hit:
    """A band of the picture, in device pixels: a tab row (tab_id), a group label (kind 'group', project) or the header."""
    kind: str
    y0: int
    y1: int
    tab_id: int = 0
    project: str = ""          # a group's project; for kind "act" the action ("search", "collapse", "activity")
    x0: int = 0                # device px; x0 == x1 == 0: the whole width
    x1: int = 0
    rex_session: tuple[str, str] | None = None
    pane: int = 0
    request: bool = False


@dataclass(frozen=True)
class Picture:
    png: bytes
    hits: tuple
    width: int
    height: int
    start: int = 0      # tab rows scrolled off the top
    shown: int = 0      # tab rows drawn
    total: int = 0      # tab rows in all (folded groups' rows not counted)


# ── the row map ──────────────────────────────────────────────────────────────
def _rgb(c: int) -> tuple[float, float, float]:
    return ((c >> 16) & 255) / 255, ((c >> 8) & 255) / 255, (c & 255) / 255


def _nudge_ch(val: int, d: int) -> int:
    return val + d if val + d <= 255 else val - d


def _nudge(bar: int, d: int) -> int:
    r = _nudge_ch((bar >> 16) & 255, d)
    return (r << 16) | (bar & 0xFFFF)


def marker(bar: int, i: int, stack_n: int = 1) -> int:
    """The row map colour of the i-th tab row: red alternates +6/+12 for row bounds, green encodes the tile stack
    count (1..STACK_MAX) in steps of MAP_STEP so the hover/press shader leaves tiles untouched."""
    r = _nudge_ch((bar >> 16) & 255, MAP_STEP * (1 + i % 2))
    g = _nudge_ch((bar >> 8) & 255, MAP_STEP * max(1, min(STACK_MAX, int(stack_n))))
    return (r << 16) | (g << 8) | (bar & 0xFF)


def stack_cap(width: float) -> int:
    """Most tiles that fit in a row of logical `width` while leaving MIN_TITLE_ROOM for the title and state mark."""
    avail = width - 2 * PAD - 16
    extra = int((avail - MIN_TITLE_ROOM - TILE - TILE_GAP) // STACK_STEP)
    return max(1, min(STACK_MAX, 1 + max(0, extra)))


def row_tiles(row: G.Row, limit: int) -> tuple[str, ...]:
    """The logos drawn for a row: focused pane first, then stacked panes, capped at `limit`."""
    return (row.mark, *row.stack)[:max(1, limit)]


STACK_LAYOUT = (               # (x0, tile, step, ring) for 1..STACK_MAX tiles: stays inside the icon column so every title starts at TEXT_X
    (float(PAD), float(TILE), 0.0, 0.0),
    (14.0, 18.0, 6.0, 1.5),
    (12.0, 18.0, 4.0, 1.2),
    (12.0, 16.0, 3.5, 1.0),
    (12.0, 16.0, 2.5, 1.0),
)


def stack_layout(count: int) -> tuple[float, float, float, float]:
    """(x0, tile size, step, ring) in logical px for a sidebar stack of `count` tiles."""
    return STACK_LAYOUT[max(1, min(STACK_MAX, int(count))) - 1]


def title_x(count: int = 1, cap: int = 1) -> int:
    """Every sidebar title starts on one column, regardless of pane stack count."""
    return TEXT_X


def surface_bg(bg: int, dark: bool) -> int:
    """The active row's fill colour over `bg`, shared with stacked tile gap rings so no seam shows."""
    return th.blend(0xFFFFFF, bg, 0.075) if dark else th.blend(0x000000, bg, 0.06)


def row_fill(bar: int, dark: bool, alpha: float) -> tuple[int, float]:
    """The active row's (colour, alpha). On glass it is a thin veil that lands on the solid row's colour, so the
    wallpaper shows through the row as it does beside it. Kitty blends the picture in linear light."""
    solid = surface_bg(bar, dark)
    if alpha >= 1.0:
        return solid, 1.0
    out = 0
    for shift in (16, 8, 0):
        want, under = (th._lin(c >> shift & 255) for c in (solid, bar))
        v = max(0.0, min(1.0, (want - (1 - GLASS_VEIL) * under) / GLASS_VEIL))
        out |= round(255 * (12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055)) << shift
    return out, GLASS_VEIL


def scale_marker(bar: int) -> int:
    """The colour of the scale run at the bottom of column 0 (never a row's)."""
    return _nudge(bar, MAP_STEP * 3)


def _scale_run(cr, bar: int, H: int, scale: float) -> None:
    n = max(1, int(round(SCALE_RUN * scale)))
    cr.set_source_rgb(*_rgb(scale_marker(bar)))
    cr.rectangle(0, H - 2 - n, 1, n)
    cr.fill()


# ── marks ────────────────────────────────────────────────────────────────────
def _stroke(pt: dp.Painter, color, width, *lines) -> None:
    s, cr = pt.s, pt.cr
    cr.new_path()
    for (x, y), *rest in lines:
        cr.move_to(x * s, y * s)
        for px, py in rest:
            cr.line_to(px * s, py * s)
    cr.set_source_rgba(*dp.rgb(color))
    cr.set_line_width(width * s)
    cr.set_line_cap(dp.ROUND_CAP)
    cr.set_line_join(dp.ROUND_JOIN)
    cr.stroke()


def _mark(pt: dp.Painter, x, cy, name: str, color, side=MARK) -> None:
    """A program's own mark in one ink; a chevron and an underscore for a shell."""
    if name == "list":
        for y in (cy - STEP / 2, cy, cy + STEP / 2):
            pt.dot(x + LIST_X, y, LIST_DOT_R, color)
            _stroke(pt, color, LIST_STROKE, [(x + end, y) for end in LIST_LINE])
        return
    if name and pt.icon(name, x + 1, cy - side / 2 + 1, side - 2, color):
        return
    k = side / 16
    _stroke(pt, color, 1.5, ((x + 2.5 * k, cy - 4 * k), (x + 6.5 * k, cy), (x + 2.5 * k, cy + 4 * k)),
            ((x + 8.5 * k, cy + 4.5 * k), (x + 13.5 * k, cy + 4.5 * k)))


def cross(pt: dp.Painter, cx, cy, color):
    _stroke(pt, color, MARK_PEN, ((cx - 3, cy - 3), (cx + 3, cy + 3)), ((cx + 3, cy - 3), (cx - 3, cy + 3)))


def alert(pt: dp.Painter, cx, cy, color):
    """Failed: a rounded stroke over a dot, all on whole device pixels. A cross only ever means close."""
    s = pt.s
    w, stem, gap = round(FAILED_W * s), round(FAILED_STEM * s), round(FAILED_GAP * s)
    x, y = round(cx * s - w / 2) / s, round(cy * s - (stem + gap + w) / 2) / s
    for top, h in ((0, stem), (stem + gap, w)):
        pt.fill_rrect(x, y + top / s, w / s, h / s, (w / 2 if w > 2 else .5) / s, color)        # two pixels wide: rounder than this is only paler


def state_mark(pt: dp.Painter, cx, cy, row: G.Row, p: th.Palette, ink=None, *, current: bool = True) -> bool:
    """The one state mark, centred on (cx, cy); False when the row has none. `ink` may be a RowInk or an explicit colour int."""
    if row.muted:
        return False
    if isinstance(ink, int):
        color = ink if row.state in (*NEEDS, "working", "done", "unread", "error") else None
    else:
        color = (ink or th.row_ink(p, p.bar)).mark(row.state, current, row.muted)
    if color is None:
        return False
    if row.state in NEEDS:
        pt.dot(cx, cy, NEEDS_R, color)
    elif row.state == "working":
        for i in (-1, 0, 1):
            pt.dot(cx + i * 4, cy, 1.25, color)
    elif row.state == "done":
        _stroke(pt, color, MARK_PEN, tuple((cx + x, cy + y) for x, y in DONE_TICK))
    elif row.state == "unread":
        pt.dot(cx, cy, 2.5, color)
    elif row.state == "error":
        alert(pt, cx, cy, color)
    else:
        return False
    return True


def _sidebar_icon(pt: dp.Painter, cx, cy, color):
    pt.stroke_rrect(cx - 7, cy - 5.5, 14, 11, 3, color, 1.0, 1.3)
    _stroke(pt, color, 1.3, ((cx - 2.5, cy - 5.5), (cx - 2.5, cy + 5.5)))


def _search_icon(pt: dp.Painter, cx, cy, color):
    pt.dot(cx - 1, cy - 1, 4.5, color, ring=True)
    _stroke(pt, color, 1.3, ((cx + 2.4, cy + 2.4), (cx + 5.5, cy + 5.5)))


def _activity_icon(pt: dp.Painter, cx, cy, color):
    """A list whose first line stands out: rows ordered by what needs you."""
    pt.dot(cx - 5, cy - 4, 1.6, color)
    _stroke(pt, color, 1.3, ((cx - 1, cy - 4), (cx + 6, cy - 4)), ((cx - 6, cy + 0.5), (cx + 6, cy + 0.5)),
            ((cx - 6, cy + 5), (cx + 6, cy + 5)))


# ── text ─────────────────────────────────────────────────────────────────────
def _faded(pt: dp.Painter, x, cy, text, size, color, room, *, fade: float = FADE, **kw) -> float:
    """Text that runs out of room fades instead of ending in dots; returns the width it took."""
    s, cr = pt.s, pt.cr
    lo = pt.layout(text, size, **kw)
    w, h = pt.size(lo)
    if w <= room * s + 0.5:                                # a room measured from this very text can round a hair short
        pt.show(lo, x * s, cy * s - h / 2, color)
        return w / s
    cr.save()
    cr.rectangle(x * s, (cy - LINE) * s, room * s, 2 * LINE * s)
    cr.clip()
    pt.show(lo, x * s, cy * s - h / 2, color, fade=((x + max(0, room - fade)) * s, (x + room) * s))
    cr.restore()
    return room


def wrap(pt: dp.Painter, text: str, room: float, lines: int, size=T_META) -> list[str]:
    """`text` in at most `lines` lines of `room` px, broken between words; the last one keeps the rest (it fades)."""
    out, cur = [], ""
    words = text.split()
    for i, word in enumerate(words):
        longer = f"{cur} {word}".strip()
        if cur and pt.text_w(longer, size, family=UI) > room:
            if len(out) == lines - 1:
                cur = " ".join([cur] + words[i:])
                break
            out.append(cur)
            cur = word
        else:
            cur = longer
    return out + [cur] if cur else out


def _slug(text: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in (text or "").lower()).strip("-")


def shown_path(path: str, branch: str) -> str:
    """What a row says after its name about where it is. A linked worktree's folder that only spells the branch goes; a
    subfolder inside it stays, and a worktree named for something else stays."""
    parts = [x for x in (path or "").split("/") if x]
    if parts and branch:
        head, b = _slug(parts[0]), _slug(branch)
        last = _slug(branch.rsplit("/", 1)[-1])
        if b and (head.startswith(b) or (last and head == last)):
            parts = parts[1:]
    return "/".join(parts)


# ── rows ─────────────────────────────────────────────────────────────────────
def _action(hits, name, x, y, w, h, s):
    hits.append(Hit("act", int(round(y * s)), int(round((y + h) * s)), project=name,
                    x0=int(round(x * s)), x1=int(round((x + w) * s))))


def _more(pt, cx, y, label, p, hits, kind, s):
    """A faint line saying how many tabs are out of view; a click pages that way (kittymux_pxbar.page)."""
    pt.text(cx - pt.text_w(label, T_META, family=UI, tnum=True) / 2, y + MORE_H / 2, label, T_META, p.faint, family=UI, tnum=True)
    hits.append(Hit(kind, int(round(y * s)), int(round((y + MORE_H) * s))))


def _row_hit(cr, hits, row, pal, tab_i, y0, y1, stack_n: int = 1):
    if row.rex_session:
        hits.append(Hit("rex-session", y0, y1, rex_session=row.rex_session))
        return tab_i
    cr.set_source_rgb(*_rgb(marker(pal.bar, tab_i, stack_n)))
    cr.rectangle(0, y0, 1, y1 - y0)
    cr.fill()
    hits.append(Hit("tab", y0, y1, tab_id=row.tab_id, pane=row.pane, request=bool(row.pane and row.state in SPOKEN)))
    return tab_i + 1


def _lines(pt, row: G.Row, activity: bool, room: float) -> list[str]:
    """What a row says under its title. Only activity order grows extra lines."""
    if activity and not row.muted and row.state == "working" and not row.meta:
        return ["Working"]  # keep the step line when the agent briefly has no detail
    if not activity or row.muted or not row.meta or row.state not in (*SPOKEN, "working", "done"):
        return []
    if row.state not in SPOKEN:
        return [row.meta]
    room -= 2 * MESSAGE_PAD
    lines = wrap(pt, row.meta, room, MESSAGE_LINES)
    label = WAIT_LABELS.get(row.wait_kind) if row.state == "waiting" else None
    if label and pt.text_w(label, T_META, family=UI, weight=MEDIUM) <= room:
        lines.insert(0, label)
    return lines


def _agent_row(row: G.Row, activity: bool) -> bool:
    """By activity a reporting agent's row has a second line for its project and age."""
    return activity and not row.muted and row.state in (*SPOKEN, "working", "done")


def _height(n: int) -> int:
    return 2 * ROW_PAD + LINE * n


def _age_words(age: str) -> str:
    """Turn compact ages ('4m', '2h', '1d', 'now') into plain words for a finished agent's second line."""
    s = (age or "").strip()
    if not s:
        return ""
    if s == "now":
        return "Just now"
    if len(s) >= 2 and s[:-1].isdigit():
        n, u = int(s[:-1]), s[-1]
        if u == "m":
            return f"{n} min ago"
        if u == "h":
            return f"{n} hr ago"
        if u == "d":
            return f"{n} {'day' if n == 1 else 'days'} ago"
    return s


def is_agent_row(row: G.Row) -> bool:
    """Agents always get two lines in project order so state transitions never move rows; plain programs stay one line."""
    return row.mark in _AGENT_MARKS or row.state in _agents.STATES


def _project_sub(row: G.Row, branch: str) -> tuple[str, bool]:
    """Second line of a two-line agent row in project order: (text, urgent).
    Order: question, error, working activity, finished last message or age, branch, folder, 'Working' fallback."""
    if not row.muted:
        if row.state in NEEDS and row.meta:
            return row.meta, True
        if row.state == "error" and row.meta:
            return row.meta, False
        if row.state == "working" and row.meta:
            return row.meta, False
        if row.state == "done":
            if row.meta:
                return row.meta, False
            ago = _age_words(row.age)
            if ago:
                return ago, False
    if row.branch and row.branch != branch and row.branch not in G.DEFAULT_BRANCHES:
        return row.branch, False
    place = shown_path(row.path, branch)
    if place:
        return place, False
    if not row.muted and row.state == "working":
        return "Working", False
    return "", False


def _draw_row(pt, row: G.Row, y, right, p, activity, branch, words, cap: int, alpha: float = 1.0) -> int:
    shades = pt.row_inks[row.active]
    current = pt.current_scope is None or row.scope == pt.current_scope
    ink = shades.title(active=row.active, current=current, state=row.state, muted=row.muted)
    cy = y + ROW_PAD + LINE / 2
    ring_bg, ring_a = row_fill(p.bar, pt.dark, alpha) if row.active else (p.bar, 1.0 if alpha >= 1.0 else 0.0)
    tiles = row_tiles(row, cap)
    sx, ssz, sstep, sring = stack_layout(len(tiles))
    _, drawn_n = pt.tile_stack(sx, cy - ssz / 2, tiles, ring_bg, size=ssz, step=sstep, ring=sring, limit=cap, alpha=ring_a)
    text_x = title_x(drawn_n, cap)
    end = right
    if state_mark(pt, right - 4, cy, row, p, ink=shades, current=current):
        end -= 16
    tail = ""
    if row.progress and row.progress[0] not in ("indeterminate", "error") and row.state in G.SETTLED:
        tail = f"{max(0, min(100, int(row.progress[1] or 0)))}%"
    if tail:
        w = pt.text_w(tail, T_META, family=UI, tnum=True)
        pt.text(end - w, cy, tail, T_META, shades.detail, family=UI, tnum=True)
        end -= pt.text_w("100%", T_META, family=UI, tnum=True) + STEP       # a long title's end stays put from 9% to 100%
    room = max(10, end - text_x)
    tw = _faded(pt, text_x, cy, row.title or "Untitled", T_TITLE, ink, room, weight=MEDIUM if row.state in NEEDS and not row.muted else REGULAR, family=UI)
    if activity:
        beside = "" if _agent_row(row, activity) else row.project
        if beside and room - tw > 40:
            _faded(pt, text_x + tw + STEP, cy, beside, T_META, shades.detail, room - tw - STEP, family=UI)
    elif is_agent_row(row):
        sub, urgent = _project_sub(row, branch)
        if sub:
            sub_ink = shades.current if urgent else shades.detail
            _faded(pt, text_x, cy + SUB_LINE, sub, T_META, sub_ink, max(10, right - text_x), family=UI)
    else:
        place = shown_path(row.path, branch)
        if place and room - tw > 40:
            _faded(pt, text_x + tw + STEP, cy, place, T_META, shades.detail, room - tw - STEP, family=UI)
    if _agent_row(row, activity):
        cy += LINE
        w = pt.text_w(row.age, T_META, family=UI, tnum=True) if row.age else 0
        if w:
            pt.text(right - w, cy, row.age, T_META, shades.detail, family=UI, tnum=True)
        _faded(pt, text_x, cy, row.project, T_META, shades.detail, right - text_x - (w + STEP if w else 0), family=UI)
    if words:
        cy += MESSAGE_GAP
        capsule = row.state == "working" and row.meta_tone != "waiting"
        w = right - text_x
        if capsule:
            w = min(w, pt.text_w(words[0], T_META, family=UI) + 2 * MESSAGE_PAD)
        tone = p.alert if row.state == "error" else p.accent if not capsule else p.text
        pt.fill_rrect(text_x, cy + LINE / 2, w, LINE * len(words), LINE / 2 if capsule else MESSAGE_PAD, tone, 0.09)
        for i, text in enumerate(words):
            cy += LINE
            label = i == 0 and text == WAIT_LABELS.get(row.wait_kind)
            _faded(pt, text_x + MESSAGE_PAD, cy, text, T_META, p.accent if label else p.muted if capsule else p.text,
                   w - 2 * MESSAGE_PAD, family=UI, weight=MEDIUM if label else REGULAR)
    return drawn_n


def _surface(pt, x, y, w, h, bg: int | None = None, alpha: float = 1.0) -> None:
    """The row you are on: one soft fill, no outline."""
    if bg is not None:
        y, bottom = round(y * pt.s) / pt.s, round((y + h) * pt.s) / pt.s        # the row map's own bounds: no soft line at 1.33x
        h = bottom - y
        pt.cr.save()
        if alpha < 1.0:
            pt.cr.set_operator(dp.SOURCE)        # as the stack's gap ring: one alpha for the whole row on glass
        pt.fill_rrect(x, y, w, h, ACTIVE_R, *row_fill(bg, pt.dark, alpha))
        pt.cr.restore()
    elif pt.dark:
        pt.fill_rrect(x, y, w, h, ACTIVE_R, 0xFFFFFF, 0.075)
    else:
        pt.fill_rrect(x, y, w, h, ACTIVE_R, 0x000000, 0.06)


# ── the picture ──────────────────────────────────────────────────────────────
OFFLINE_ALPHA = 0.75


@contextlib.contextmanager
def _dimmed(cr, offline: bool, y: float, w: float, h: float):
    """Draw a row of a computer that is offline as one fainter layer: its fill, tiles and text together."""
    if not offline:
        yield
        return
    cr.save()
    cr.rectangle(0, y, w, h)
    cr.clip()
    cr.push_group()
    try:
        yield
    finally:
        cr.pop_group_to_source()
        cr.paint_with_alpha(OFFLINE_ALPHA)
        cr.restore()


URGENT = tuple(G.Row(0, "", "", state=state) for state in ("waiting", "error"))       # what attention counts, in its order


def attention_marks(pt, counts, pal, cx, cy):
    """Beside the icon, and never in the bar's last columns: with pane cards on the shader paints those over (kittymux_atlas.margin).
    The same place without cards, so that nothing moves when they go on or off."""
    from kittymux_atlas import margin
    width = pt.cr.get_target().get_width()
    x, y = min(cx + ALERT_X, (width - margin(width, pt.s)) / pt.s - NEEDS_R), cy - ALERT_Y
    for count, row in zip(counts, URGENT):
        if count:
            state_mark(pt, x, y, row, pal)
            y += ALERT_STEP


def fold_counts(pt, group, pal, right, cy, *, compact=False):
    """Show actual urgent counts behind their mark, never a whole project's size in the request colour."""
    counts = [(str(n), ink, row) for n, ink, row in zip((group.needs, group.failed), (pal.accent, pal.alert), URGENT) if n]
    if not counts:
        counts = [(("+" if compact else "") + str(group.hidden), pal.faint, None)]
    for i, (label, ink, row) in enumerate(reversed(counts)):
        w = pt.text_w(label, T_META, family=UI, weight=SEMIBOLD, tnum=True)
        mark = COUNT_MARK + COUNT_GAP if row else 0
        x = right + (mark - w) / 2 if compact else right - w
        y = cy + (len(counts) - 1 - 2 * i) * LINE / 2 if compact else cy
        pt.text(x, y, label, T_META, ink, family=UI, weight=SEMIBOLD, tnum=True)
        if row:
            state_mark(pt, x - COUNT_GAP - COUNT_MARK / 2, y, row, pal)
        if not compact:
            right = x - mark - STEP
    return right


def _header(pt, groups, pal, width, hits, s, activity, alpha=1.0) -> None:
    cy, left, right = HEADER_H / 2, PAD + 7, width - PAD - 7
    _sidebar_icon(pt, left, cy, pal.muted)
    _action(hits, "collapse", left - 14, cy - 14, 28, 28, s)
    if activity:
        _surface(pt, right - 14, cy - 14, 28, 28, pal.bar, alpha)
    _activity_icon(pt, right, cy, pal.text if activity else pal.muted)
    attention_marks(pt, G.attention(groups), pal, right, cy)
    _action(hits, "activity", right - 14, cy - 14, 28, 28, s)
    _search_icon(pt, right - 32, cy, pal.muted)
    _action(hits, "search", right - 46, cy - 14, 28, 28, s)
    hits.append(Hit("header", 0, int(round(HEADER_H * s))))


def render(groups, pal: th.Palette, width: int, height: int, *, scale: float = 1.0, alpha: float = 1.0, resources=None,
           start: int = 0, activity: bool = False, closed: str = "", encode=None, row_cache=None) -> Picture:
    """Draw the bar. `width`/`height` are logical px; the picture is width*scale × height*scale device px. `start` tab rows
    are scrolled off the top when the tabs don't all fit (kittymux_pxbar keeps the active one in view). `activity`: the
    groups are kittymux_groups.by_activity's. `closed`: what the undo row names (kittymux_undo.row)."""
    W, H = int(round(width * scale)), int(round(height * scale))
    surf = dp.Surface(W, H)
    cr = dp.Canvas(surf)
    # Kitty composites the picture over the already translucent terminal.
    # On glass only the ink, selection and opaque shader map belong in it.
    cr.set_source_rgb(*_rgb(pal.bar))
    if alpha < 1.0:
        pal = th.glass_ink(pal, alpha)
        cr.rectangle(0, 0, 1, H)
        cr.fill()
    else:
        cr.paint()
    _scale_run(cr, pal.bar, H, scale)
    pt = dp.Painter(cr, scale, pal, resources)
    # Resolve before paging. A scrolled-away active tab still determines affinity.
    pt.current_scope = next((r.scope for g in groups for r in g.rows if r.active), None)
    ground = pal.bg if alpha < 1 else pal.bar
    plain = th.row_ink(pal, ground, alpha)
    pt.row_inks = plain, th.row_ink(pal, surface_bg(ground, pt.dark), alpha)
    s, hits = scale, []
    if width < RAIL_MAX:
        st, shown, total = kittymux_rail.render(pt, groups, pal, width, height, hits, start, alpha, activity, closed)
        return Picture((encode or picture_png)(surf, alpha >= 1), tuple(hits), W, H, st, shown, total)
    _header(pt, groups, pal, width, hits, s, activity, alpha)
    right = width - PAD
    cap = stack_cap(width)
    words = {id(r): _lines(pt, r, activity and not g.heading, max(10, right - title_x(len(row_tiles(r, cap)), cap)))
             for g in groups for r in g.rows}
    tall = {id(r): (_height(1 + len(words[id(r)]) + _agent_row(r, True)) + (MESSAGE_GAP if words[id(r)] else 0)
                    if activity and not g.heading else (PROJECT_ROW_H if is_agent_row(r) else _height(1)))
            for g in groups for r in g.rows}
    # Only the last screenful. kitty takes a complete PNG, but an unchanged row needs no new text or tile paint.
    previous = row_cache.copy() if row_cache is not None else {}
    if row_cache is not None:
        row_cache.clear()
    total = sum(len(g.rows) for g in groups)
    start = max(0, min(start, max(0, total - 1)))
    bottom = limit = height - BOTTOM - (kittymux_rail.undo(pt, pal, width, height - BOTTOM, hits, closed) if closed else 0)
    if start or HEADER_H + sum(LABEL_H + sum(tall[id(r)] for r in g.rows) for g in groups) > limit:
        limit -= MORE_H                       # room for the "↓ 3 more" line
    y = HEADER_H
    if start:
        _more(pt, width / 2, y, f"↑ {start} more", pal, hits, "up", s)
        y += MORE_H
    tab_i, skip, shown = 0, start, 0
    for g in groups:
        if skip and skip >= len(g.rows):
            skip -= len(g.rows)               # the whole group is above the view (a folded one before it too)
            continue
        rows, skip = g.rows[skip:], 0
        if y + LABEL_H + (tall[id(rows[0])] if rows else 0) > limit:
            break                             # never a label without its first row
        cy = y + LABEL_H - 12
        room = (fold_counts(pt, g, pal, right, cy) if g.hidden else right) - PAD
        if activity and not g.heading and g.project == "Done" and any(r.pane for r in g.rows):
            label = "Mark all as read" if width >= 200 else "Read all"
            w = pt.text_w(label, T_META, family=UI)
            pt.text(right - w, cy, label, T_META, pal.muted, family=UI)
            hit_w = READ_WIDTH if width >= 200 else READ_SHORT_WIDTH
            _action(hits, "read-done", right - hit_w, y, hit_w, LABEL_H, s)
            room -= hit_w
            # Blue alone in the map names a heading action. The shader brightens only its lettering.
            cr.set_source_rgb(*_rgb((pal.bar & 0xffff00) | _nudge_ch(pal.bar & 255, MAP_STEP * 4)))
            cr.rectangle(0, round(y * s), 1, round((y + LABEL_H) * s) - round(y * s))
            cr.fill()
        name = g.heading.removesuffix(g.heading_detail) or g.project
        used = _faded(pt, PAD, cy, name, T_META, pal.faint if g.offline else plain.project, room, weight=SEMIBOLD, family=UI)
        if g.heading_detail and used < room:
            _faded(pt, PAD + used, cy, g.heading_detail, T_META, plain.machine, room - used, family=UI)
        hits.append(Hit("group", int(round(y * s)), int(round((y + LABEL_H) * s)), project=g.project))
        y += LABEL_H
        for row in rows:
            h = tall[id(row)]
            if y + h > limit:
                limit = 0                     # full: no later group either
                break
            y0, y1 = round(y * s), round((y + h) * s)
            key = (row, y, width, scale, pal, alpha, pt.current_scope) if row_cache is not None and row.pane else None
            cached = previous.get(key)
            if cached:
                drawn_n, data = cached
                surf.flush()
                surf.get_data()[y0 * surf.get_stride():y1 * surf.get_stride()] = data
                surf.mark_dirty()
            else:
                with _dimmed(cr, g.offline, y * s, W, h * s):
                    if row.active:
                        _surface(pt, INSET, y, width - 2 * INSET, h, pal.bar, alpha)
                    drawn_n = _draw_row(pt, row, y, right, pal, activity and not g.heading, g.branch, words[id(row)], cap, alpha)
                if key:
                    surf.flush()
                    data = bytes(surf.get_data()[y0 * surf.get_stride():y1 * surf.get_stride()])
            if key:
                row_cache[key] = drawn_n, data
            tab_i = _row_hit(cr, hits, row, pal, tab_i, y0, y1, drawn_n)
            shown += 1
            y += h
        if not limit:
            break
    if total - start - shown > 0:
        _more(pt, width / 2, bottom - MORE_H, f"↓ {total - start - shown} more", pal, hits, "down", s)
    return Picture((encode or picture_png)(surf, alpha >= 1), tuple(hits), W, H, start, shown, total)


def picture_png(surf, opaque: bool = False) -> bytes:
    """Reuse the optional lossless cards encoder, including for translucent rims."""
    if dp.PAINTER == "rust":
        out = io.BytesIO()
        surf.write_to_png(out)
        return out.getvalue()
    from kittymux_cards import native_png
    return native_png(surf) or _png(surf, opaque)


def _png(surf, opaque: bool = False) -> bytes:
    """The surface as a PNG. Cairo's writer is most of a redraw, so an opaque picture is packed here: a line equal to the
    one above it is written as "the same", which most lines of a sidebar are."""
    if not opaque or sys.byteorder != "little":
        out = io.BytesIO()
        surf.write_to_png(out)
        return out.getvalue()
    surf.flush()
    w, h, stride = surf.get_width(), surf.get_height(), surf.get_stride()
    px = bytearray(surf.get_data())
    px[0::4], px[2::4] = px[2::4], px[0::4]           # cairo keeps blue first
    data, same, lines, last = bytes(px), b"\2" + bytes(w * 4), [], None
    for y in range(0, h * stride, stride):
        line = data[y:y + w * 4]
        lines.append(same if line == last else b"\0" + line)
        last = line

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(body, zlib.crc32(kind)))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(lines), 1)) + chunk(b"IEND", b""))
