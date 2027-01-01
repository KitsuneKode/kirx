"""The Usage card's variable-height rows. All coordinates are logical pixels."""
from __future__ import annotations

import math

import cairo

import kittymux_barpx as B
import kittymux_logos as L
import kittymux_paint as dp
import kittymux_theme as th

WIDTH, HEAD, FOOT, PAD = 440, 70, 60, 16
HEADER, ACCOUNT, LIMIT, INFO = 44, 32, 64, 30
BOTTOM, INSET, GAP, RADIUS = 14, 10, 10, 10
SEPARATOR = 24
TILE, INDENT, COMPACT = 24, 44, 400
VALUE, MINI, MINI_H, MINI_GAP = 86, 56, 5, 3
TICK, STEP, TALL, MARK, EXTRA = 2, 4, 12, 2, 3
CHEV, CHEV_W, CHEV_PAD = 4, 1.5, 20
TITLE_Y, SUB_Y, LARGE, SMALL = 27, 48, 15, 12
TOP_Y, BAR_Y, BOTTOM_Y = 11, 31, 50
FILL, STAGGER, ROLL = .420, .035, .220
ROLL_HEIGHT = 20
DIM, TRACK = .05, .15


def ease(t):
    return 1 - (1 - max(0, min(t, 1))) ** 4


def height(row):
    return {"provider": HEADER, "account": ACCOUNT, "limit": LIMIT, "info": INFO}[row["usage"]] + (BOTTOM if row.get("last") else 0) + (SEPARATOR if row.get("divider") else 0)


def tip_at(row, x, y, width, scale):
    if row.get("marker") is None:
        return None
    left = PAD + (INDENT if width / scale >= COMPACT else INSET)
    if left <= x/scale <= width/scale-PAD-INSET and abs(y/scale-BAR_Y) <= TALL/2 + EXTRA:
        return f"Even pace would leave {round(row['marker']*100)}%"


class Animation:
    """One final-size card, followed by edits to its visible meters or changed digits."""
    def __init__(self, provider):
        self.provider = provider  # "" for the page, None for a sample update
        self.bands = []

    def add(self, pt, bg, left, top, width, height, paint):
        s = pt.s
        x, y = math.floor(left*s), math.floor(top*s)
        w, h = math.ceil((left+width)*s)-x, math.ceil((top+height)*s)-y
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
        surface.set_device_offset(-x, -y)
        brush = dp.Painter(cairo.Context(surface), s, pt.p, pt.resources)
        duration = ROLL if self.provider is None else FILL
        delay = 0 if self.provider is None else min(len(self.bands)*STAGGER, FILL/2)

        def band(elapsed):
            progress = ease((elapsed-delay) / duration)
            brush.cr.set_source_rgba(*dp.rgb(bg))
            brush.cr.paint()
            paint(brush, progress)
            return x, y, B._png(surface)

        self.bands.append((delay, delay+duration, band))
        paint(pt, 0)

    def patches(self, elapsed):
        active = []
        for start, end, draw in self.bands:
            if elapsed >= start:
                yield draw(elapsed)
            if elapsed < end:
                active.append((start, end, draw))
        self.bands = active


def _ink(p, tone, bg, text=False):
    raw = {"hot": p.alert, "warm": p.warning, "calm": p.ok, "muted": p.muted}.get(tone)
    if text and tone not in ("hot", "warm"):
        raw = p.text
    return th.ensure_contrast(raw or p.text, bg, 4.5 if text else 3)


def _ticks(pt, x, cy, w, h, row, p, bg, fill):
    cr, s = pt.cr, pt.s
    n = int(w / STEP)
    if n <= 0:
        return
    cr.save()
    cr.translate(x*s, (cy-h/2)*s)
    for i in range(n):
        cr.rectangle(round(i*STEP*s), 0, round(TICK*s), round(h*s))
    cr.clip()
    cr.set_source_rgba(*dp.rgb(p.text, TRACK))
    cr.paint()
    cr.set_source_rgba(*dp.rgb(_ink(p, row["tone"], bg)))
    cr.rectangle(0, 0, w*s*row["meter"]/100 * fill, h*s)
    cr.fill()
    cr.restore()
    if row["marker"] is not None and h == TALL:
        mid = x + row["marker"] * w
        for size, color in ((MARK*3, bg), (MARK, p.text)):
            pt.fill_rrect(mid-size/2, cy-h/2-EXTRA, size, h+2*EXTRA, MARK/2, color)


def _label(pt, left, right, cy, title, detail, p):
    w = B._faded(pt, left, cy, title, B.T_TITLE, p.text, max(0, right-left), family=B.UI, weight=B.MEDIUM)
    if detail and right-left-w > GAP:
        B._faded(pt, left+w+B.STEP, cy, detail, B.T_TITLE, p.muted, right-left-w-B.STEP, family=B.UI)


def _right(pt, x, cy, text, color, size=B.T_TITLE, room=VALUE):
    w = min(room, pt.text_w(text, size, family=B.UI, tnum=True))
    B._faded(pt, x-w, cy, text, size, color, w, family=B.UI, tnum=True)


def headline(pt, width, p, lines):
    for text, y, size, ink, weight in ((lines[0], TITLE_Y, LARGE, p.text, B.SEMIBOLD),
                                       (lines[1], SUB_Y, B.T_TITLE, p.muted, B.REGULAR)):
        if width < COMPACT:
            text = text.replace(" runs out in about ", " out in ").replace("Claude Code ", "Claude ")
        B._faded(pt, PAD, y, text, size, ink, width-2*PAD, family=B.UI, weight=weight, tnum=True)


def footer(pt, width, height, p, text):
    y = height - FOOT + GAP
    pt.fill_rrect(PAD, y, width-2*PAD, 1/pt.s, 0, p.text, TRACK)
    B._faded(pt, PAD, y+FOOT/2-GAP/2, text, SMALL, p.muted, width-2*PAD, family=B.UI)


def draw(pt, row, y, width, p, base, picked, pressed, motion, tip):
    provider = row["usage"] == "provider"
    bg = th.blend(p.text, base, DIM) if not provider or row["expanded"] else base
    if picked:
        bg = B.surface_bg(bg, pt.dark)
    if pressed:
        bg = B.surface_bg(bg, pt.dark)
    left, right = PAD + INSET, width - PAD - INSET
    h = height(row)
    # Square shared edges, rounded ends. The card clips the last visible row.
    if bg != base:
        top = y if provider else y - RADIUS
        bottom = y+h - (MINI_GAP if provider and not row["expanded"] else 0)
        if row.get("expanded") or (not provider and not row.get("last")):
            bottom += RADIUS
        pt.fill_rrect(PAD, top, width-2*PAD, bottom-top, RADIUS, bg)

    def meter(x, cy, w, h, limit):
        def paint(brush, progress):
            _ticks(brush, x, cy, w, h, limit, p, bg, progress)

        if motion and motion.provider is not None and (not motion.provider or row.get("provider") == motion.provider) and limit["meter"]:
            motion.add(pt, bg, x, cy-h/2, w, h, paint)
        else:
            paint(pt, 1)

    if provider:
        cy = y + HEADER/2
        pt.tile(left, cy-TILE/2, L.key_for_agent(row["agent"]), size=TILE)
        left += TILE + GAP
        cx = right-CHEV
        if row["expanded"]:
            points = ((cx-CHEV, cy-CHEV/2), (cx, cy+CHEV/2), (cx+CHEV, cy-CHEV/2))
        else:
            points = ((cx-CHEV/2, cy-CHEV), (cx+CHEV/2, cy), (cx-CHEV/2, cy+CHEV))
        B._stroke(pt, p.muted, CHEV_W, points)
        right -= CHEV_PAD
        value = min(VALUE, max(0, (right-left)*.58))
        _right(pt, right, cy, row["right"], _ink(p, row["tone"], bg, True), room=value)
        right -= value + GAP
        if width >= COMPACT:
            right -= MINI
            if not row["expanded"]:
                minis = row["minis"]
                step = min(MINI_H + MINI_GAP, (HEADER-GAP)/len(minis))
                for i, m in enumerate(minis):
                    if m:
                        meter(right, cy+(i-(len(minis)-1)/2)*step, MINI, min(MINI_H, step*.7), m)
            right -= GAP
        name = row["title"]
        detail = row["detail"]
        if width < COMPACT:
            name = "Claude" if name == "Claude Code" else name
            if len(row["minis"]) > 1:
                detail = f"×{len(row['minis'])}"
        _label(pt, left, right, cy, name, detail, p)
        return
    left = PAD + (INDENT if width >= COMPACT else INSET)
    if row["usage"] == "account":
        if row.get("divider"):
            pt.fill_rrect(left, y+SEPARATOR/2, right-left, 1/pt.s, 0, p.text, TRACK)
            y += SEPARATOR
        _label(pt, left, right, y+ACCOUNT/2, row["title"], row["detail"], p)
    elif row["usage"] == "limit":
        half = max(0, (right-left-GAP)/2)
        if tip:
            B._faded(pt, left, y+TOP_Y, tip, SMALL, p.muted, right-left-min(half, VALUE)-GAP, family=B.UI, tnum=True)
        else:
            B._faded(pt, left, y+TOP_Y, row["title"], B.T_TITLE, p.text, half, family=B.UI)
        if motion and motion.provider is None and row.get("previous"):
            def roll(brush, progress):
                dy = ROLL_HEIGHT * progress
                _right(brush, right, y+TOP_Y-dy, row["previous"], p.text, room=half)
                if progress:
                    _right(brush, right, y+TOP_Y+ROLL_HEIGHT-dy, row["right"], p.text, room=half)
            motion.add(pt, bg, right-half, y+TOP_Y-ROLL_HEIGHT/2, half, ROLL_HEIGHT, roll)
        else:
            _right(pt, right, y+TOP_Y, row["right"], p.text, room=half)
        meter(left, y+BAR_Y, right-left, TALL, row)
        detail, forecast = row["detail"], row["forecast"]
        if pt.text_w(forecast, SMALL, family=B.UI, tnum=True) > half:
            forecast = forecast.replace("at average pace", "at avg. pace")
        detail_room = half if forecast else right-left
        if pt.text_w(detail, SMALL, family=B.UI, tnum=True) > detail_room:
            detail = detail.replace("Resets in ", "Reset ")
        B._faded(pt, left, y+BOTTOM_Y, detail, SMALL, p.muted, detail_room, family=B.UI, tnum=True)
        ink = _ink(p, row["tone"], bg, True) if row["tone"] in ("warm", "hot") else p.muted
        _right(pt, right, y+BOTTOM_Y, forecast, ink, SMALL, half)
    else:
        room = min(VALUE, (right-left)/2) if row["right"] else 0
        _label(pt, left, right-room-GAP, y+INFO/2, row["title"], row["detail"], p)
        _right(pt, right, y+INFO/2, row["right"], p.text, room=room)
