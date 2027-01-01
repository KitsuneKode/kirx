"""The compact pixel bar. Share the full sidebar's hit bands, icons and state shapes."""
import os

import cairo

from kittymux_atlas import FOOTER

TILE = 28
PAD = 7
LABEL = 10
ROW = 56
MARK_ROW = 42
SURFACE = 56
SEPARATOR = 12
BUTTON = 28
STEP = 32
PLUS = 5
BADGE = 6
COUNT = 9


def controls(pt, width, height, pal, hits, activity, needs, alpha):
    import kittymux_barpx as bar

    cx = width / 2
    half = BUTTON / 2
    footer = height - FOOTER
    buttons = [("collapse", bar.HEADER_H / 2, bar._sidebar_icon)]
    if footer >= bar.HEADER_H + ROW:
        buttons += [("search", footer + bar.HEADER_H / 2, bar._search_icon),
                    ("activity", height - bar.HEADER_H / 2 - STEP, bar._activity_icon),
                    ("new", height - bar.HEADER_H / 2, None)]
    else:
        footer = height - bar.BOTTOM
    for name, cy, icon in buttons:
        on = name == "activity" and activity
        if on:
            bar._surface(pt, cx - half, cy - half, BUTTON, BUTTON, pal.bar, alpha)
        if icon:
            icon(pt, cx, cy, pal.text if on else pal.muted)
        else:
            bar._stroke(pt, pal.muted, 1.4, ((cx - PLUS, cy), (cx + PLUS, cy)), ((cx, cy - PLUS), (cx, cy + PLUS)))
        if name == "activity" and needs:
            pt.dot(cx + bar.STEP, cy - bar.STEP, 3, pal.accent)
        bar._action(hits, name, cx - half, cy - half, BUTTON, BUTTON, pt.s)
    return footer


def item(pt, row, width, y, step, pal, alpha):
    import kittymux_barpx as bar

    cx = width / 2
    w = min(SURFACE, width - bar.STEP)
    if row.active:
        bar._surface(pt, cx - w / 2, y, w, step, pal.bar, alpha)
    x, top = cx - TILE / 2, y + PAD
    pt.tile(x, top, row.mark, TILE)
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
        bx, by = x, top + TILE - 2
        cutout(bx, by, max(BADGE, tw / 2 + 2))
        pt.text(bx - tw / 2, by, n, COUNT, pal.text, family=bar.UI, weight=bar.SEMIBOLD)
    if not row.muted and row.state in (*bar.SPOKEN, "done", "working", "unread"):
        bx, by = x + TILE, top + 2
        cutout(bx, by, bar.STEP if row.state == "working" else BADGE)
        if row.state == "done":
            pt.dot(bx, by, 3, pal.success)
        else:
            bar.state_mark(pt, bx, by, row, pal)
    if step == ROW:
        title = row.title or row.project or "Untitled"
        room = min(w - bar.STEP, pt.text_w(title, LABEL, family=bar.UI))
        ink = pal.faint if row.muted else pal.text if row.active else pal.muted
        bar._faded(pt, cx - room / 2, y + ROW - 12, title, LABEL, ink, room, family=bar.UI)


def render(pt, groups, pal, width, height, hits, start, alpha, activity, limit):
    import kittymux_barpx as bar

    cx, cr, s = width / 2, pt.cr, pt.s
    footer = controls(pt, width, height, pal, hits, activity, bar.G.needs_you(groups), alpha)
    bottom = min(footer, limit)
    step = MARK_ROW if os.environ.get("KMX_RAIL_MARKS") == "1" else ROW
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
        if y + gap + step + reserve > bottom:
            break
        if gap:
            cr.set_source_rgb(*bar._rgb(pal.line))
            cr.rectangle(round((cx - SEPARATOR) * s), round((y + gap / 2) * s), round(2 * SEPARATOR * s), 1)
            cr.fill()
            y += gap
        lo, hi = round(y * s), round((y + step) * s)
        if row is None:
            label = f"+{group.hidden}"
            pt.text(cx - pt.text_w(label, bar.T_META) / 2, y + step / 2, label, bar.T_META, pal.faint)
            hits.append(bar.Hit("group", lo, hi, project=group.project))
        else:
            with bar._dimmed(cr, group.offline, lo, width * s, hi - lo):
                item(pt, row, width, y, step, pal, alpha)
            tab_i = bar._row_hit(cr, hits, row, pal, tab_i, lo, hi)
        shown += 1
        previous = group
        y += step
    remaining = total - start - shown
    if remaining and bottom - bar.MORE_H >= y:
        bar._more(pt, cx, bottom - bar.MORE_H, f"↓{remaining}", pal, hits, "down", s)
    return start, shown, total
