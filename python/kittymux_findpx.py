"""The small Find field and grouped results. All sizes are logical pixels."""
from typing import NamedTuple

import cairo

import kittymux_barpx as B
import kittymux_cardpx as card
import kittymux_find as F
import kittymux_paint as dp
import kittymux_theme as T

FIELD, HEIGHT, RADIUS = 336, 36, 10
LIST, ROW, MAX_ROWS = 500, 28, 10
PAD, SHADOW, SWITCH = 12, 6, 46
FACE = "Inter, Cantarell, sans-serif"
TYPE, COUNT = 13, 12


class Picture(NamedTuple):
    png: bytes
    width: int
    height: int


def render(p, width, height, scale, query, scope, count, rows, strong, quiet, resources=None, mono=dp.MONO_FONT):
    """Draw only the covered rectangle. The overlay supplies all surrounding text."""
    s = scale
    w = min(LIST if scope == 2 else FIELD, width / s - 2 * SHADOW)
    h = HEIGHT
    if scope == 2:
        h += min(len(rows), MAX_ROWS) * ROW + (PAD if rows else 0)
    W, H = round((w + 2 * SHADOW) * s), min(height, round((h + 2 * SHADOW) * s))
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    cr = cairo.Context(surface)
    if scope == 2:
        # All already cleared the preview. Flatten onto the theme background
        # to use the sidebar's fast encoder on the larger list.
        cr.set_source_rgba(*dp.rgb(p.bg))
        cr.paint()
    cr.translate(SHADOW * s, SHADOW * s)
    pt = dp.Painter(cr, s, p, resources)
    base = T.raised(p)
    shadow = min((p.fg, p.bg), key=T.luminance)
    for d in range(SHADOW, 0, -1):
        pt.fill_rrect(-d, -d / 2, w + d * 2, h + 1.5 * d, RADIUS + d, shadow, .055)
    pt.fill_rrect(0, 0, w, h, RADIUS, base)
    pt.stroke_rrect(.5, .5, w - 1, h - 1, RADIUS, p.border, width=1)
    cy = HEIGHT / 2
    compact = w < 280
    segment = min(SWITCH, (w - PAD) / 5)
    labels = (F.SCOPES[scope],) if compact else F.SCOPES
    x = w - len(labels) * segment - 6
    pt.fill_rrect(x - 2, 3, len(labels) * segment + 4, HEIGHT - 6, 9, p.track)
    for i, name in enumerate(labels):
        selected = name == F.SCOPES[scope]
        left = x + i * segment
        bg = p.bg if selected else p.track
        if selected:
            pt.fill_rrect(left, 5, segment, HEIGHT - 10, 7, shadow, .30)
            pt.fill_rrect(left, 4, segment, HEIGHT - 10, 7, bg)
        kw = dict(family=FACE, weight=B.SEMIBOLD if selected else B.MEDIUM)
        pt.text(left + (segment - pt.text_w(name, TYPE, **kw)) / 2, cy, name, TYPE,
                p.text if selected else T.ensure_contrast(p.muted, bg, 4.5), **kw)
    B._search_icon(pt, PAD + 7, cy, p.muted)
    left, right = PAD + 23, x - PAD
    if count:
        n = pt.text_w(count, COUNT, family=FACE, tnum=True)
        if right - n > left + PAD:
            right -= n
            pt.text(right, cy, count, COUNT, T.ensure_contrast(p.muted, base, 4.5), family=FACE, tnum=True)
            right -= PAD
    cr.save()
    cr.rectangle(left * s, 0, max(0, right - left) * s, HEIGHT * s)
    cr.clip()
    end = min(right - 3, left + pt.text_w(query, TYPE, family=FACE))
    if query:
        pt.text(end - pt.text_w(query, TYPE, family=FACE), cy, query, TYPE, p.text, family=FACE)
    else:
        pt.text(left + 5, cy, "Find", TYPE, p.muted, family=FACE)
    pt.fill_rrect(end + 1, cy - 8, 1.5, 16, .75, p.text)
    cr.restore()
    if scope == 2:
        for i, (heading, mark, before, match, after, current) in enumerate(rows[:MAX_ROWS]):
            y = HEIGHT + i * ROW
            if heading:
                B._mark(pt, PAD, y + ROW / 2, mark, p.muted)
                pt.text(PAD + 23, y + ROW / 2, heading, TYPE, p.muted, family=FACE, weight=B.SEMIBOLD, width=w - 3 * PAD)
                continue
            if current:
                pt.fill_rrect(5, y, w - 10, ROW, 7, p.surface_hi)
            cr.save()
            cr.rectangle(PAD * s, y * s, (w - PAD * 2) * s, ROW * s)
            cr.clip()
            cy = y + ROW / 2
            x = PAD + pt.text(PAD, cy, before, TYPE, p.text, family=mono)
            bg = strong if current else quiet
            pt.fill_rrect(x, cy - 9, pt.text_w(match, TYPE, family=mono), 18, 3, bg)
            x += pt.text(x, cy, match, TYPE, T.ensure_contrast(p.text, bg, 4.5), family=mono)
            B._faded(pt, x, cy, after, TYPE, p.text, w - PAD - x, family=mono)
            cr.restore()
    return Picture(B._png(surface, opaque=scope == 2), W, H)
