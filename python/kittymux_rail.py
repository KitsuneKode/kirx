"""The compact pixel bar. Share the full sidebar's hit bands, icons and state shapes."""

import cairo

from kittymux_atlas import FOOTER, margin

TILE = 28
PAD = 7
LABEL = 10
ROW = 56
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
    # Keep a tab on screen even between both paging lines. kittymux-pxbar.slang repeats this height (256).
    if footer >= bar.HEADER_H + 2 * bar.MORE_H + ROW:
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
        if name == "collapse":      # all of the header: the icon is elsewhere on the wide bar, and a second click there must still land
            bar._action(hits, name, 0, 0, width, bar.HEADER_H, pt.s)
        else:
            bar._action(hits, name, cx - half, cy - half, BUTTON, BUTTON, pt.s)
    return footer


def item(pt, row, width, y, pal, alpha):
    import kittymux_barpx as bar

    cx = width / 2
    w = min(SURFACE, width - 2 * margin(width * pt.s, pt.s) / pt.s)
    if row.restore:
        pt.text(cx-6, y+18, "↗", 15, pal.muted)
        bar.state_mark(pt, cx+10, y+13, row, pal)
        bar._faded(pt, cx-w/2+4, y+37, row.title, LABEL, pal.muted, w-8, row=row)
        return
    if row.active:
        bar._surface(pt, cx - w / 2, y, w, ROW, pal.bar, alpha)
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
            pt.dot(bx, by, 3, pal.ok)
        else:
            bar.state_mark(pt, bx, by, row, pal)
    title = " ".join(row.title.split()) or row.project or "Untitled"
    room = max(1, w - bar.STEP)
    full = title
    measured = pt.text_w(title, LABEL, family=bar.UI)
    if measured > room + .5 / pt.s:
        if pt.clipped is not None:
            key = (row.tab_id, row.restore, title, round((y + ROW - 12) * pt.s), round((measured - room) * pt.s))
            pt.clipped[row.tab_id, row.restore] = key
        if not pt.slide or pt.slide.row[:2] != (row.tab_id, row.restore) or not pt.slide.pixels:
            title = title.split(maxsplit=1)[0]
    room = min(room, pt.text_w(title, LABEL, family=bar.UI))
    ink = pal.faint if row.muted else pal.text if row.active else pal.muted
    bar._faded(pt, cx - room / 2, y + ROW - 12, title, LABEL, ink, room, row=row if title == full else None, family=bar.UI)


def render(pt, groups, pal, width, height, hits, start, alpha, activity):
    import kittymux_barpx as bar

    cx, cr, s = width / 2, pt.cr, pt.s
    bottom = controls(pt, width, height, pal, hits, activity, bar.G.needs_you(groups), alpha)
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
            label = f"+{group.hidden}"
            pt.text(cx - pt.text_w(label, bar.T_META) / 2, y + ROW / 2, label, bar.T_META, pal.faint)
            hits.append(bar.Hit("group", lo, hi, project=group.project))
        else:
            with bar._dimmed(cr, group.offline, lo, width * s, hi - lo):
                item(pt, row, width, y, pal, alpha)
            tab_i = bar._row_hit(cr, hits, row, pal, tab_i, lo, hi)
        shown += 1
        previous = group
        y += ROW
    remaining = total - start - shown
    if remaining and bottom - bar.MORE_H >= y:
        bar._more(pt, cx, bottom - bar.MORE_H, f"↓{remaining}", pal, hits, "down", s)
    return start, shown, total
