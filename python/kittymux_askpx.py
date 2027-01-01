"""The small question card as a picture: a title, a few short lines, two buttons. The palette's surface, radius, border, ink and type
(kittymux_cardpx), so it is the same card. Pure: no kitty imports."""
from __future__ import annotations

from typing import NamedTuple

import cairo

import kittymux_barpx as B
import kittymux_cardpx as CP
import kittymux_paint as dp
import kittymux_theme as th

WIDTH = 296
PAD = CP.PALETTE_PAD
TITLE_Y = 25                     # first line's centre
LINE_Y = 47                      # second line's centre
LINE_H = 18                      # from one line to the next
BUTTON_Y = 66                    # the buttons' top
BUTTON_H = CP.PALETTE_ROW_H
BUTTON_GAP = 8
BUTTON_R = 8
FOOT = 14                        # below the buttons
HEIGHT = BUTTON_Y + BUTTON_H + FOOT
MIN_BUTTON = 48
REST, HOVER, PRESS = 0.09, 0.15, 0.21          # the quiet button's surface
MAIN_HOVER, MAIN_PRESS = 0.90, 0.78            # the chosen button's strength
T_TITLE = CP.PALETTE_T_FIELD


class Ask(NamedTuple):
    png: bytes
    width: int                   # device px
    height: int
    hits: tuple                  # ((x0, y0, x1, y1, "yes" or "no"), ...), device px inside the card


def render(title: str, line: str, yes: str, no: str, pal, room_w: float, scale: float, *, chosen: str = "yes",
           hot=None, pressed=None, resources=None) -> Ask:
    """`chosen` is the button Enter presses; it is the filled one."""
    s = scale
    width = min(WIDTH, max(1.0, room_w / s - 2 * CP.MARGIN, min(CP.MIN_CARD_W, room_w / s)))
    lines = line.split("\n")
    more = LINE_H * (len(lines) - 1)
    height, button_y = HEIGHT + more, BUTTON_Y + more
    w, h = max(1, round(width * s)), max(1, round(height * s))
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    pt = dp.Painter(cairo.Context(surf), s, pal, resources)
    base = CP.surface(pt, width, height)
    room = max(1, width - 2 * PAD)
    B._faded(pt, PAD, TITLE_Y, title, T_TITLE, pal.text, room, family=B.UI, weight=B.MEDIUM)
    for i, text in enumerate(lines):
        B._faded(pt, PAD, LINE_Y + i * LINE_H, text, B.T_META, th.ensure_contrast(pal.muted, base, 4.5), room, family=B.UI)
    each = max(MIN_BUTTON, (width - 2 * PAD - BUTTON_GAP) / 2)
    hits = []
    for name, words, x in (("no", no, PAD), ("yes", yes, width - PAD - each)):
        down, over = pressed == name, hot == name
        if name == chosen:
            fill = (pal.text, MAIN_PRESS if down else MAIN_HOVER if over else 1.0)
            ink = base
        else:
            fill, ink = pt.veil(PRESS if down else HOVER if over else REST), pal.text
        pt.fill_rrect(x, button_y, each, BUTTON_H, BUTTON_R, *fill)
        tw = min(pt.text_w(words, B.T_TITLE, family=B.UI, weight=B.MEDIUM), each)
        B._faded(pt, x + (each - tw) / 2, button_y + BUTTON_H / 2, words, B.T_TITLE, ink, each, family=B.UI, weight=B.MEDIUM)
        hits.append((round(x * s), round(button_y * s), round((x + each) * s), round((button_y + BUTTON_H) * s), name))
    return Ask(B._png(surf), w, h, tuple(hits))
