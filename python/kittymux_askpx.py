"""The small question cards as pictures: a title, one line and two buttons (`render`), the same with a command to read first (`review`),
and a title over one field (`field`). The palette's surface, radius, border, ink and type (kittymux_cardpx), so they are the same card.
Pure: no kitty imports."""
from __future__ import annotations

import math
from typing import NamedTuple
import unicodedata

import cairo

import kittymux_barpx as B
import kittymux_cardpx as CP
import kittymux_paint as dp
import kittymux_theme as th

WIDTH = 296
PAD = CP.PALETTE_PAD
TITLE_Y = 25                     # first line's centre
LINE_Y = 47                      # second line's centre
CLOSE_LINE_STEP = 19
BUTTON_Y = 66                    # the buttons' top
BUTTON_H = CP.PALETTE_ROW_H
BUTTON_GAP = 8
BUTTON_R = 8
FOOT = 14                        # below the buttons
HEIGHT = BUTTON_Y + BUTTON_H + FOOT
MIN_BUTTON = 56                  # narrower than two of these, the buttons stand one below the other
REST, HOVER, PRESS = 0.09, 0.15, 0.21          # the quiet button's surface
MAIN_HOVER, MAIN_PRESS = 0.90, 0.78            # the chosen button's strength
T_TITLE = CP.PALETTE_T_FIELD
TITLE_STEP, LINE_STEP = 18, 16   # between the lines of a long title, and of small text
TITLE_LINES = 4

# A command to read before you answer
REVIEW_WIDTH = CP.PALETTE_WIDTH
CODE_GAP = 12                    # above and below the command's box
CODE_PAD_X, CODE_PAD_Y = 10, 8
CODE_STEP = 17
CODE_LINES = 9                   # then it scrolls
CODE_MIN = 3                     # fewer than this and what the command receives scrolls with it
CODE_R = BUTTON_R
CODE_SURFACE = 0.05
FACT_GAP = 5                     # between two facts
MORE_H = 27                      # "Lines 1 to 9 of 22", under the box
# A field to type in
FIELD_H = 32
FIELD_GAP = 12
FIELD_FOOT = 18
FIELD_PAD = 10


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
    lines = line.split("\n", 1)
    extra = (len(lines) - 1) * CLOSE_LINE_STEP
    buttons = BUTTON_Y + extra
    room = max(1, width - 2 * PAD)
    each, step = (room - BUTTON_GAP) / 2, 0
    if each < MIN_BUTTON:
        each, step = room, BUTTON_H + BUTTON_GAP
        extra += step
    w, h = max(1, round(width * s)), max(1, round((HEIGHT + extra) * s))
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    pt = dp.Painter(cairo.Context(surf), s, pal, resources)
    base = CP.surface(pt, width, HEIGHT + extra)
    B._faded(pt, PAD, TITLE_Y, title, T_TITLE, pal.text, room, family=B.UI, weight=B.MEDIUM)
    for i, text in enumerate(lines):
        B._faded(pt, PAD, LINE_Y + i * CLOSE_LINE_STEP, text, B.T_META, th.ensure_contrast(pal.muted, base, 4.5), room, family=B.UI)
    hits = _buttons(pt, width, buttons, no, yes, chosen, hot, pressed, base, stacked=bool(step))
    return Ask(B._png(surf), w, h, hits)


def _need(pt, words) -> float:
    """The narrowest button that shows all of `words`."""
    return pt.text_w(words, B.T_TITLE, family=B.UI, weight=B.MEDIUM) + BUTTON_GAP


def _stacked(pt, width, no, yes) -> bool:
    """Whether the two answers go under each other, because one of them would be cut beside the other."""
    return max(MIN_BUTTON, _need(pt, no)) + BUTTON_GAP + _need(pt, yes) > width - 2 * PAD


def _buttons(pt, width, y, no, yes, chosen, hot, pressed, base, stacked=False) -> tuple:
    """The two answers from `y` down. Returns where they are."""
    s, pal, hits = pt.s, pt.p, []
    each = max(MIN_BUTTON, (width - 2 * PAD - BUTTON_GAP) / 2)
    wide = max(each, min(_need(pt, yes), width - 2 * PAD - BUTTON_GAP - MIN_BUTTON))           # a narrow card: the longer words get the room
    places = (PAD, y, 2 * each - wide), (width - PAD - wide, y, wide)
    if stacked:
        each = width - 2 * PAD
        places = (PAD, y, each), (PAD, y + BUTTON_H + BUTTON_GAP, each)
    for name, words, (x, y, each) in zip(("no", "yes"), (no, yes), places):
        down, over = pressed == name, hot == name
        if name == chosen:
            fill = (pal.text, MAIN_PRESS if down else MAIN_HOVER if over else 1.0)
            ink = base
        else:
            fill, ink = pt.veil(PRESS if down else HOVER if over else REST), pal.text
        pt.fill_rrect(x, y, each, BUTTON_H, BUTTON_R, *fill)
        tw = min(pt.text_w(words, B.T_TITLE, family=B.UI, weight=B.MEDIUM), each)
        B._faded(pt, x + (each - tw) / 2, y + BUTTON_H / 2, words, B.T_TITLE, ink, each, family=B.UI, weight=B.MEDIUM)
        hits.append((round(x * s), round(y * s), round((x + each) * s), round((y + BUTTON_H) * s), name))
    return tuple(hits)


def cells(char: str) -> int:
    return 2 if unicodedata.east_asian_width(char) in "WF" else 0 if unicodedata.combining(char) else 1


def fold(text: str, columns: int) -> list[str]:
    """`text` in lines of at most `columns` cells, broken after a space where there is one. Every character stays, spaces too."""
    out, line, used = [], "", 0
    for char in text:
        if char != " " and used + cells(char) > max(2, columns):       # a space may hang over the edge, where it does not show
            cut = line.rfind(" ") + 1 or len(line)
            out.append(line[:cut])
            line = line[cut:]
            used = sum(map(cells, line))
        line += char
        used += cells(char)
    return out + [line]


def _wrap(pt, text, room, lines, size=B.T_META, **kw) -> list[str]:
    """B.wrap, with a word that is wider than the card, such as a long path, broken rather than cut."""
    words = []
    for word in text.split():
        while len(word) > 1 and pt.text_w(word, size, family=B.UI, **kw) > room:
            fits = next((n for n in range(len(word) - 1, 1, -1) if pt.text_w(word[:n], size, family=B.UI, **kw) <= room), 1)
            words.append(word[:fits])
            word = word[fits:]
        words.append(word)
    return B.wrap(pt, " ".join(words), room, lines, size, **kw)


class Review(NamedTuple):
    png: bytes
    width: int
    height: int
    hits: tuple
    scroll: int                  # the first line shown
    last: int                    # the largest useful scroll: 0 when all of it shows
    page: int                    # lines shown at once


def _start(width, height, s, pal, resources):
    """(surface, painter, body colour) of an empty card in whole pixels, so that no edge is cut."""
    w, h = max(1, math.floor(width * s)), max(1, math.ceil(height * s))
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    pt = dp.Painter(cairo.Context(surf), s, pal, resources)
    return surf, pt, CP.surface(pt, w / s, h / s)


def _width(room_w, s, want):
    return min(want, max(1.0, room_w / s - 2 * CP.MARGIN, min(CP.MIN_CARD_W, room_w / s)))


def _measure(s, pal, resources):
    return dp.Painter(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1)), s, pal, resources)


def review(title: str, line: str, command: str, facts, yes: str, no: str, pal, room, scale: float, *, chosen: str = "no", hot=None,
           pressed=None, scroll: int = 0, resources=None) -> Review:
    """The card for a command: what it will do, all of the command, what it is given, and the two answers. In a low window the facts
    scroll together with the command. `room`: (width, height) in device px."""
    s, width = scale, _width(room[0], scale, REVIEW_WIDTH)
    pt, inner = _measure(s, pal, resources), max(1, width - 2 * PAD)
    titles = _wrap(pt, title, inner, TITLE_LINES, T_TITLE, weight=B.MEDIUM)
    lines = _wrap(pt, line, inner, 3)
    char = pt.text_w("0" * 20, B.T_META, family=dp.MONO_FONT) / 20
    columns = int((inner - 2 * CODE_PAD_X) / char)
    code = [(text, True) for text in fold(command, columns)]
    notes = [_wrap(pt, fact, inner, 9) for fact in facts]
    code_y = TITLE_Y + (len(titles) - 1) * TITLE_STEP + LINE_Y - TITLE_Y + (len(lines) - 1) * LINE_STEP + LINE_STEP / 2 + CODE_GAP
    notes_h = sum(len(n) * LINE_STEP + FACT_GAP for n in notes)
    stacked = _stacked(pt, width, no, yes)
    answers_h = BUTTON_H + (BUTTON_GAP + BUTTON_H) * stacked
    rest = CODE_GAP + answers_h + FOOT
    most = room[1] / s - 2 * CP.MARGIN - code_y - rest - 2 * CODE_PAD_Y
    shown = min(len(code), CODE_LINES, int((most - notes_h - MORE_H) / CODE_STEP))
    if shown < min(len(code), CODE_MIN):
        code += [("", False)] + [(text, False) for fact in facts for text in _wrap(pt, fact, inner - 2 * CODE_PAD_X, 9)]
        notes, notes_h = [], 0
        shown = max(1, min(len(code), CODE_LINES, int((most - MORE_H) / CODE_STEP)))
    last = len(code) - shown
    scroll = max(0, min(scroll, last))
    box_h = shown * CODE_STEP + 2 * CODE_PAD_Y
    after = MORE_H if last else CODE_GAP - FACT_GAP / 2
    buttons_y = code_y + box_h + after + notes_h + CODE_GAP - FACT_GAP
    height = buttons_y + answers_h + FOOT
    surf, pt, base = _start(width, height, s, pal, resources)
    quiet = th.ensure_contrast(pal.muted, base, 4.5)
    for n, text in enumerate(titles):
        B._faded(pt, PAD, TITLE_Y + n * TITLE_STEP, text, T_TITLE, pal.text, inner, family=B.UI, weight=B.MEDIUM)
    y = TITLE_Y + (len(titles) - 1) * TITLE_STEP + LINE_Y - TITLE_Y
    for n, text in enumerate(lines):
        B._faded(pt, PAD, y + n * LINE_STEP, text, B.T_META, quiet, inner, family=B.UI)
    pt.fill_rrect(PAD, code_y, inner, box_h, CODE_R, *pt.veil(CODE_SURFACE))
    for n, (text, mono) in enumerate(code[scroll:scroll + shown]):
        cy = code_y + CODE_PAD_Y + (n + 0.5) * CODE_STEP
        pt.text(PAD + CODE_PAD_X, cy, text, B.T_META, pal.text if mono else quiet, family=dp.MONO_FONT if mono else B.UI, plain=mono)
    hits = []
    if last:
        thumb = max(CP.SCROLLBAR_MIN_H, box_h * shown / len(code))
        top = code_y + (box_h - thumb) * scroll / last
        pt.fill_rrect(PAD + inner - CP.SCROLLBAR_INSET - CP.SCROLLBAR_W, top, CP.SCROLLBAR_W, thumb, CP.SCROLLBAR_W / 2, *pt.veil(CP.SCROLLBAR_ALPHA))
        pt.text(PAD, code_y + box_h + LINE_STEP - 2, span(scroll, shown, len(code)), B.T_META, quiet, family=B.UI, tnum=True)
        hits.append((round(PAD * s), round(code_y * s), round((PAD + inner) * s), round((code_y + box_h + MORE_H) * s), "more"))
    y = code_y + box_h + after
    for note in notes:
        for text in note:
            B._faded(pt, PAD, y + LINE_STEP / 2, text, B.T_META, quiet, inner, family=B.UI)
            y += LINE_STEP
        y += FACT_GAP
    hits += _buttons(pt, width, buttons_y, no, yes, chosen, hot, pressed, base, stacked)
    return Review(B._png(surf), surf.get_width(), surf.get_height(), tuple(hits), scroll, last, shown)


def span(scroll: int, shown: int, count: int) -> str:
    return f"Lines {scroll + 1} to {scroll + shown} of {count}"


def field(title: str, text: str, caret: int, pal, room, scale: float, resources=None) -> Ask:
    """A question and the one line you answer it on. The text slides so that the caret is always in it."""
    s, width = scale, _width(room[0], scale, REVIEW_WIDTH)
    pt, inner = _measure(s, pal, resources), max(1, width - 2 * PAD)
    titles = B.wrap(pt, title, inner, TITLE_LINES, T_TITLE, weight=B.MEDIUM)
    top = TITLE_Y + (len(titles) - 1) * TITLE_STEP + TITLE_STEP / 2 + FIELD_GAP
    surf, pt, _base = _start(width, top + FIELD_H + FIELD_FOOT, s, pal, resources)
    for n, line in enumerate(titles):
        B._faded(pt, PAD, TITLE_Y + n * TITLE_STEP, line, T_TITLE, pal.text, inner, family=B.UI, weight=B.MEDIUM)
    pt.fill_rrect(PAD, top, inner, FIELD_H, BUTTON_R, *pt.veil(REST))
    left, wide, cy = PAD + FIELD_PAD, max(1, inner - 2 * FIELD_PAD), top + FIELD_H / 2
    whole = pt.text_w(text, T_TITLE, family=B.UI) if text else 0
    at = pt.text_w(text[:caret], T_TITLE, family=B.UI) if caret else 0
    slide = min(max(0, whole + CP.CARET_W + CP.CARET_AFTER - wide), max(0, at - wide * 0.7))
    cr = pt.cr
    cr.push_group()
    if text:
        pt.text(left - slide, cy, text, T_TITLE, pal.text, family=B.UI)
    cr.pop_group_to_source()
    ends = cairo.LinearGradient(left * s, 0, (left + wide) * s, 0)
    ends.add_color_stop_rgba(0, 0, 0, 0, 0 if slide > 0 else 1)
    ends.add_color_stop_rgba(min(.5, FIELD_PAD / wide), 0, 0, 0, 1)
    ends.add_color_stop_rgba(max(.5, 1 - FIELD_PAD / wide), 0, 0, 0, 1)
    ends.add_color_stop_rgba(1, 0, 0, 0, 0 if whole - slide > wide else 1)
    cr.save()
    cr.rectangle(math.floor(left * s), top * s, math.ceil(wide * s), FIELD_H * s)
    cr.clip()
    cr.mask(ends)
    cr.restore()
    pt.fill_rrect(left + at - slide + (CP.CARET_AFTER if caret else 0), cy - CP.CARET_H_PALETTE / 2, CP.CARET_W, CP.CARET_H_PALETTE, CP.CARET_R, pal.text)
    return Ask(B._png(surf), surf.get_width(), surf.get_height(), ())
