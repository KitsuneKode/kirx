"""The compact pixel bar. Share the full sidebar's hit bands, icons and state shapes."""

import math

import cairo

from kittymux_atlas import FOOTER, margin

TILE = 26
ROW = 40
PAD = (ROW - TILE) // 2
SURFACE = 38
SEPARATOR = 12
BUTTON = 28
STEP = 32
PLUS = 5
BADGE = 6
COUNT = 9


def _tile_px(scale, width_px):
    """Device-pixel tile side with the same parity as `width_px` so margins match to the pixel."""
    px = max(1, round(TILE * scale))
    if px % 2 != width_px % 2:
        px += -1 if px > TILE * scale else 1
    return px


UNDO_H = 32          # the row that brings back what was just closed
UNDO_GAP = 12
UNDO_BACK, UNDO_TURN, UNDO_R = -5, 2, 3.5           # the turned arrow, from its middle: its left end, where it turns, and how wide
UNDO_HEAD, UNDO_LINE, UNDO_STROKE = 3, -2, 1.3      # the head's half height, where the upper line lies, and the pen


def _undo_icon(pt, cx, cy, color):
    """An arrow that turns back: a hook, its head on the left."""
    import kittymux_barpx as bar
    s, cr, back, turn, y = pt.s, pt.cr, cx + UNDO_BACK, cx + UNDO_TURN, cy + UNDO_LINE
    cr.new_path()
    cr.move_to(back * s, y * s)
    cr.line_to(turn * s, y * s)
    cr.arc(turn * s, (y + UNDO_R) * s, UNDO_R * s, -math.pi / 2, math.pi / 2)
    cr.line_to((cx - UNDO_TURN) * s, (y + 2 * UNDO_R) * s)
    cr.set_source_rgba(*bar.dp.rgb(color))
    cr.set_line_width(UNDO_STROKE * s)
    cr.stroke()
    bar._stroke(pt, color, UNDO_STROKE, ((back + UNDO_HEAD, y - UNDO_HEAD), (back, y), (back + UNDO_HEAD, y + UNDO_HEAD)))


def undo(pt, pal, width, bottom, hits, name):
    """The one quiet row at the foot of the bar: what was closed a moment ago, and the word that brings it back. Returns its height."""
    import kittymux_barpx as bar
    y, right = bottom - UNDO_H, width - bar.PAD
    cy = y + UNDO_H / 2
    word = pt.text_w("Undo", bar.T_META, family=bar.UI, weight=bar.SEMIBOLD)
    pt.text(right - word, cy, "Undo", bar.T_META, pal.text, family=bar.UI, weight=bar.SEMIBOLD)
    bar._faded(pt, bar.PAD, cy, f"Closed {name}", bar.T_META, pal.muted, right - word - UNDO_GAP - bar.PAD, family=bar.UI)
    bar._action(hits, "undo", 0, y, width, UNDO_H, pt.s)
    return UNDO_H


def controls(pt, width, height, pal, hits, activity, counts, alpha, closed=""):
    import kittymux_barpx as bar

    cx = pt.cr.get_target().get_width() / (2 * pt.s)
    half = BUTTON / 2
    footer = height - FOOTER
    buttons = [("collapse", bar.HEADER_H / 2, bar._sidebar_icon)]
    # Keep a tab on screen even between both paging lines. kittymux-pxbar.slang repeats this height (240).
    spare = footer - (bar.HEADER_H + 2 * bar.MORE_H + ROW)
    first = ("search", bar._search_icon)
    if closed and 0 <= spare < UNDO_H:           # no room for one more: for that moment undo is where search was
        first, closed = ("undo", _undo_icon), ""
    if spare >= 0:
        buttons += [(first[0], footer + bar.HEADER_H / 2, first[1]),
                    ("activity", height - bar.HEADER_H / 2 - STEP, bar._activity_icon),
                    ("new", height - bar.HEADER_H / 2, None)]
    else:
        footer = height - bar.BOTTOM
    if closed:
        footer -= UNDO_H
        buttons.append(("undo", footer + UNDO_H / 2, _undo_icon))
    for name, cy, icon in buttons:
        on = name == "activity" and activity
        if on:
            bar._surface(pt, cx - half, cy - half, BUTTON, BUTTON, pal.bar, alpha)
        if icon:
            icon(pt, cx, cy, pal.text if on else pal.muted)
        else:
            bar._stroke(pt, pal.muted, 1.4, ((cx - PLUS, cy), (cx + PLUS, cy)), ((cx, cy - PLUS), (cx, cy + PLUS)))
        if name == "collapse":      # all of the header: the icon is elsewhere on the wide bar, and a second click there must still land
            bar.attention_marks(pt, counts, pal, cx, cy)
            bar._action(hits, name, 0, 0, width, bar.HEADER_H, pt.s)
        else:
            bar._action(hits, name, cx - half, cy - half, BUTTON, BUTTON, pt.s)
    return footer


def item(pt, row, width, y, lo, hi, pal, alpha):
    import kittymux_barpx as bar

    s = pt.s
    width_px = pt.cr.get_target().get_width()
    cx = width_px / (2 * s)
    edge = margin(width_px, s) / s
    w = min(SURFACE, width - 2 * edge)
    if row.active:
        bar._surface(pt, cx - w / 2, y, w, ROW, pal.bar, alpha)
    px = _tile_px(s, width_px)
    x_px = (width_px - px) // 2
    y_px = lo + (hi - lo - px) // 2
    x, top, side = x_px / s, y_px / s, px / s
    pt.tile(x, top, row.mark, side)
    # Cut the badge out of the logo. SOURCE restores the same translucency
    # as the surrounding row instead of painting a second layer on glass.
    def cutout(bx, by, half):
        fill = bar.row_fill(pal.bar, pt.dark, alpha) if row.active else (pal.bar, float(alpha >= 1))
        pt.cr.save()
        pt.cr.set_operator(cairo.OPERATOR_SOURCE)
        pt.fill_rrect(bx - half, by - BADGE, 2 * half, 2 * BADGE, BADGE, *fill)
        pt.cr.restore()

    if row.stack:
        n = str(1 + len(row.stack))
        tw = pt.text_w(n, COUNT, family=bar.UI, weight=bar.SEMIBOLD)
        bx, by = x, top + side - 2
        cutout(bx, by, max(BADGE, tw / 2 + 2))
        pt.text(bx - tw / 2, by, n, COUNT, pal.text, family=bar.UI, weight=bar.SEMIBOLD)
    if not row.muted and row.state in (*bar.SPOKEN, "done", "working", "unread"):
        half = 6.5 if row.state == "working" else BADGE
        bx = min(x + side - 1, width - edge - half)
        by = top + 2
        cutout(bx, by, half)
        if row.state == "done":
            bar._stroke(pt, pal.ok, 1.6, ((bx - 2.6, by + 0.2), (bx - 0.6, by + 2.4), (bx + 2.8, by - 2.2)))
        elif row.state == "working":
            for i in (-1, 0, 1):
                pt.dot(bx + i * 3.5, by, 1.2, pal.muted)
        elif row.state == "unread":
            pt.dot(bx, by, 2.5, pal.muted, ring=True)
        else:
            bar.state_mark(pt, bx, by, row, pal)


def render(pt, groups, pal, width, height, hits, start, alpha, activity, closed=""):
    import kittymux_barpx as bar

    cx, cr, s = pt.cr.get_target().get_width() / (2 * pt.s), pt.cr, pt.s
    bottom = controls(pt, width, height, pal, hits, activity, bar.G.attention(groups), alpha, closed)
    entries = [(g, r) for g in groups for r in (g.rows or (None,))]
    total = len(entries)
    start = max(0, min(start, max(0, total - 1)))
    y, tab_i, shown, previous = bar.HEADER_H, 0, 0, None
    if start:
        bar._more(pt, cx, y, f"↑{start}", pal, hits, "up", s)
        y += bar.MORE_H
    for index, (group, row) in enumerate(entries[start:], start):
        gap = SEPARATOR if previous and previous is not group else 0
        reserve = bar.MORE_H if index + 1 < total else 0
        if y + gap + ROW + reserve > bottom:
            break
        if gap:
            cr.set_source_rgb(*bar._rgb(pal.line))
            cr.rectangle(round((cx - SEPARATOR) * s), round((y + gap / 2) * s), round(2 * SEPARATOR * s), 1)
            cr.fill()
            y += gap
        lo, hi = round(y * s), round((y + ROW) * s)
        if row is None:
            bar.fold_counts(pt, group, pal, cx, y + ROW / 2, compact=True)
            hits.append(bar.Hit("group", lo, hi, project=group.project))
        else:
            with bar._dimmed(cr, group.offline, lo, width * s, hi - lo):
                item(pt, row, width, y, lo, hi, pal, alpha)
            tab_i = bar._row_hit(cr, hits, row, pal, tab_i, lo, hi)
        shown += 1
        previous = group
        y += ROW
    remaining = total - start - shown
    if remaining and bottom - bar.MORE_H >= y:
        bar._more(pt, cx, bottom - bar.MORE_H, f"↓{remaining}", pal, hits, "down", s)
    return start, shown, total
