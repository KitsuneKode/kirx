"""The palette's card as a picture: the sidebar's system (kittymux_barpx: one step, one radius, one ink, one accent) on a
surface a little above the pane. Pure: no kitty imports; needs cairo, pango and rsvg. The items and their order are
kittymux_palette's; without cairo the same items are drawn as text cells."""
from __future__ import annotations

from typing import NamedTuple

import cairo

import kittymux_barpx as B
import kittymux_logos as L
import kittymux_paint as dp
import kittymux_palette as P
import kittymux_theme as th

WIDTH = 520         # logical px
MARGIN = 2 * B.STEP      # between the card and the pane's edges, at least
HEAD_H = 48
ROW_H = 32
LABEL_H = B.LABEL_H
FOOT_H = 40
RADIUS = 14         # the rows' radius and the inset around them, so the corners nest
METER_W, METER_H = 96, 4
T_FIELD = 15


class Card(NamedTuple):
    png: bytes
    x: int              # device px in the pane
    y: int
    width: int
    height: int
    hits: tuple         # (y0, y1, index of the shown item), device px inside the card
    clear: tuple        # (x0, x1): the search field's clear button, or ()
    scroll: int


def scale_for(cell_h: int) -> float:
    """Device px per drawn px, in eighths, so the card's text sits with the terminal's (the sidebar follows the font too)."""
    return max(1.0, round(cell_h * 0.0478 * 8) / 8)


def _rows_room(pane_h: float, foot: float = FOOT_H) -> float:
    """The most px the list may take in a pane `pane_h` drawn px high."""
    return max(ROW_H, pane_h - max(MARGIN, round(pane_h / 7)) - MARGIN - HEAD_H - foot)


def list_room(pane_h: float) -> int:
    """How many rows fit without scrolling, beside one group label."""
    return int((_rows_room(pane_h) - LABEL_H) // ROW_H)


def mono_columns(pane_w: float) -> int:
    """How many characters of a monospaced line a row holds."""
    return int((min(WIDTH, pane_w - 2 * MARGIN) - 2 * (B.PAD + B.STEP)) / (B.T_TITLE * 0.62))


def _heights(flat) -> list:
    return [LABEL_H if kind == "header" else 0 if kind == "gap" else ROW_H for kind, _v in flat]


def _toggle(pt, right, cy, on, p, base) -> None:
    w, h = 28, 16
    if on:
        pt.fill_rrect(right - w, cy - h / 2, w, h, h / 2, p.text)
    else:
        pt.fill_rrect(right - w, cy - h / 2, w, h, h / 2, *pt.veil(0.20))
    pt.dot(right - (h / 2 if on else w - h / 2), cy, 6, base if on else p.muted)


def _item(pt, it, y, width, p, base, query, picked) -> None:
    cy, left, right = y + ROW_H / 2, B.PAD + B.STEP, width - B.PAD - B.STEP
    if picked:
        B._surface(pt, B.INSET, y, width - 2 * B.INSET, ROW_H, base)
    row_bg = B.surface_bg(base, pt.dark) if picked else base
    glyph, tone = it["mark"]
    marks = it.get("marks") or ()
    if marks:
        tiles = tuple(marks)
    elif it.get("agent"):
        tiles = (L.key_for_agent(it["agent"]),)
    elif it.get("shell"):
        tiles = ("",)
    else:
        tiles = ()
    if tiles:
        stack_w, _ = pt.tile_stack(left, cy - B.TILE / 2, tiles, row_bg, limit=B.stack_cap(width))
        left += stack_w + B.TILE_GAP
    if it.get("toggle") is not None:
        _toggle(pt, right, cy, it["toggle"], p, base)
        right -= 28 + B.STEP
    if it.get("sub"):
        B._stroke(pt, p.faint, 1.4, ((right - 5, cy - 4), (right - 1, cy), (right - 5, cy + 4)))
        right -= 5 + B.STEP
    hint = P.chord_glyphs(it["right"]) if it["right"] and not (query and it.get("section")) else ""
    if hint:
        w = pt.text_w(hint, B.T_META + 0.5, family=B.UI, tnum=True)
        w = max(w, 32) if it.get("meter") is not None else w
        pt.text(right - pt.text_w(hint, B.T_META + 0.5, family=B.UI, tnum=True), cy, hint, B.T_META + 0.5,
                p.muted if it.get("meter") is not None else p.faint, family=B.UI, tnum=True)
        right -= w + B.STEP
    for h in reversed([c for c in it.get("swatches") or () if isinstance(c, str) and len(c) == 7 and c.startswith("#")][:4]):
        pt.dot(right - 5, cy, 5, int(h[1:], 16))
        right -= 14
    if it.get("meter") is not None:
        x = right - METER_W
        pt.fill_rrect(x, cy - METER_H / 2, METER_W, METER_H, METER_H / 2, *pt.veil(0.14))
        ink = {"hot": p.alert, "warm": p.accent, "muted": p.faint}.get(it.get("tone"), p.text)
        fill = METER_W * max(0.0, min(100.0, it["meter"])) / 100
        if fill > 0:
            pt.fill_rrect(x, cy - METER_H / 2, max(METER_H, fill), METER_H, METER_H / 2, ink)
        right = x - B.STEP
    state = {"warm": "waiting", "hot": "error"}.get(tone) if it["action"].get("op") in ("focus-tab", "jump") else None
    if state and it["group"] == "Tabs":
        if state == "waiting":
            pt.dot(right - 4, cy, 3.5, p.accent)
        else:
            B.cross(pt, right - 4, cy, p.alert)
        right -= 16
    family = dp.MONO_FONT if it.get("mono") else B.UI
    room = max(10, right - left)
    tw = pt.text_w(it["title"], B.T_TITLE, family=family)
    if query and tw <= room:
        x = left
        for piece, hit in P.match_spans(it["title"], query):
            x += pt.text(x, cy, piece, B.T_TITLE, p.text if hit else p.muted, family=family)
    else:
        tw = B._faded(pt, left, cy, it["title"], B.T_TITLE, p.text, room, family=family)
    if it["detail"] and room - tw > 48:
        B._faded(pt, left + tw + B.STEP, cy, it["detail"], B.T_META, p.faint, room - tw - B.STEP, family=B.UI)


def render(items, query, index, scroll, pal, pane_w, pane_h, scale, *, title="", placeholder="", keys="", note="",
           resources=None) -> Card:
    """The card for a pane of `pane_w` x `pane_h` device px. `title`: a page's own name at the left of its field; `note` stands
    in for an empty list; the picked item's `help` shows at the foot, `keys` at its right."""
    s = scale
    flat = P.rows_of(items, query)
    heights = _heights(flat)
    width = min(WIDTH, pane_w / s - 2 * MARGIN)
    top = max(MARGIN, round(pane_h / s / 7))
    foot = FOOT_H if keys or any(it.get("help") for it in items) else B.INSET
    body = min(sum(heights) or ROW_H, _rows_room(pane_h / s, foot))
    pos = next((n for n, (k, v) in enumerate(flat) if k == "item" and v == index), 0)
    first = max(0, min(scroll, max(0, len(flat) - 1)))
    if pos < first:
        first = pos
    while first < pos and sum(heights[first:pos + 1]) > body:
        first += 1
    while first > 0 and flat[first - 1][0] != "item" and sum(heights[first - 1:pos + 1]) <= body:
        first -= 1                                    # a group's label stays with its first row
    while first > 0 and sum(heights[first - 1:]) <= body:
        first -= 1                                    # never blank room below the last row
    height = HEAD_H + body + foot
    W, H = int(round(width * s)), int(round(height * s))
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    cr = cairo.Context(surf)
    pt = dp.Painter(cr, s, pal, resources)
    base = th.raised(pal)
    pt.fill_rrect(0, 0, width, height, RADIUS, base)
    if not pt.dark:                                   # white on white: a hairline stands in for the lighter surface
        pt.stroke_rrect(0.5, 0.5, width - 1, height - 1, RADIUS - 0.5, *pt.veil(0.16), width=1.0)
    left, right, cy = B.PAD + B.STEP, width - B.PAD - B.STEP, HEAD_H / 2
    x, clear = left, ()
    if query or placeholder:
        B._search_icon(pt, left + 7, cy, pal.muted)
        x += 24
    if title:
        x += pt.text(x, cy, title, T_FIELD, pal.text, family=B.UI, weight=B.MEDIUM) + B.STEP
    if query:
        end = x + B._faded(pt, x, cy, query, T_FIELD, pal.text, right - x - 32, family=B.UI)
        pt.fill_rrect(end + 1, cy - 9, 1.5, 18, 0.75, pal.text)
        pt.dot(right - 8, cy, 8, *pt.veil(0.14))
        B._stroke(pt, pal.muted, 1.3, ((right - 11, cy - 3), (right - 5, cy + 3)), ((right - 5, cy - 3), (right - 11, cy + 3)))
        clear = (int((right - 20) * s), int((right + 4) * s))
    elif placeholder:
        pt.fill_rrect(x, cy - 9, 1.5, 18, 0.75, pal.text)
        pt.text(x + 5, cy, placeholder, T_FIELD, pal.faint, family=B.UI)
    y, hits = HEAD_H, []
    if not flat:
        pt.text(left, y + ROW_H / 2, note, B.T_TITLE, pal.muted, family=B.UI, width=right - left)
    shown = P.filter_items(items, query)
    cr.save()
    cr.rectangle(0, HEAD_H * s, W, body * s)
    cr.clip()
    for n in range(first, len(flat)):
        if y >= HEAD_H + body:
            break
        kind, v = flat[n]
        if kind == "header":
            pt.text(left, y + LABEL_H - 12, v, B.T_META, pal.muted, family=B.UI, weight=B.SEMIBOLD, width=right - left)
        elif kind == "item":
            _item(pt, shown[v], y, width, pal, base, query, v == index)
            hits.append((int(y * s), int(min(y + ROW_H, HEAD_H + body) * s), v))
        y += heights[n]
    cr.restore()
    cy = height - foot / 2
    kw = pt.text_w(keys, B.T_META, family=B.UI) if keys else 0
    if keys:
        pt.text(right - kw, cy, keys, B.T_META, pal.faint, family=B.UI)
    help_ = shown[index].get("help") if 0 <= index < len(shown) else ""
    if help_:
        B._faded(pt, left, cy, help_, B.T_META, pal.muted, right - left - kw - 2 * B.STEP, family=B.UI)
    return Card(B._png(surf), int((pane_w - W) // 2), int(round(top * s)), W, H, tuple(hits), clear, first)
