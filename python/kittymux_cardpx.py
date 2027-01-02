"""The palette's card as a picture: the sidebar's system (kittymux_barpx: one step, one radius, one ink, one accent) on a
surface a little above the pane. Pure: no kitty imports; draws through kittymux_paint. The items and their order are
kittymux_palette's; without a painter the same items are drawn as text cells."""
from __future__ import annotations

import math
from typing import NamedTuple

import kittymux_barpx as B
import kittymux_logos as L
import kittymux_paint as dp
import kittymux_palette as P
import kittymux_pxbar as PX
import kittymux_theme as th

# Card layout (logical px, scaled by ui_scale)
WIDTH = 520                      # other pages: Activity, Usage, Settings, Keys, Themes, Goto, Request
PALETTE_WIDTH = 330              # palette page (docs/design/PARITY.md)
MENU_WIDTH = 330
MENU_TICK = 18                                   # the room of the tick, its points from the left middle, and its pen
TICK, TICK_STROKE = ((0, 0), (3, 3), (9, -4)), 1.5
MENU_GAP = 22
MENU_DIVIDER = 9
MENU_PAD = 8
MIN_CARD_W = 160
MARGIN = 2 * B.STEP              # between the card and the pane's edges, at least
HEAD_H = 48                      # other pages
PALETTE_HEAD_H = 46              # palette search field
REQUEST_LINE = 19
HEADING_H = 32                   # a question above the field
ROW_H = 32                       # other pages
PALETTE_ROW_H = 28               # palette row height (docs/design/PARITY.md)
PALETTE_AWAY_ROW_H = 44          # two-line "Since you last looked" row (title + question/error/changes)
AWAY_TITLE_Y = 14                # first line centre from away row top
AWAY_DETAIL_Y = 31               # second line centre from away row top
AWAY_MARK_GAP = 6                # gap between state mark and right status text
LABEL_H = B.LABEL_H              # other pages
PALETTE_LABEL_H = 26             # palette group heading height
LABEL_BOTTOM = 12
PALETTE_LABEL_BOTTOM = 9
FOOT_H = 40                      # other pages
PALETTE_FOOT_H = 34              # palette footer height below its hairline
PALETTE_BODY_PAD = 6             # breathing room between the last palette row and the footer hairline
RADIUS = 16                      # palette card radius (docs/design/PARITY.md)
PALETTE_INSET = B.INSET
PALETTE_PILL_R = RADIUS - PALETTE_INSET
OVER = 0.5                       # of the picked row's surface
PAGE_PAD = B.PAD + B.STEP
PALETTE_PAD = 18
PALETTE_TILE_GAP = 8
PALETTE_ICON_BOX = int(B.TILE)
PALETTE_ICON_GAP = PALETTE_TILE_GAP
PALETTE_RIGHT_GAP = 10
PALETTE_RIGHT_MAX_FRAC = 0.42
PALETTE_MIN_TITLE = 48
MIN_TITLE_ROOM = 10
DETAIL_MIN_ROOM = 48
LOAD_SLOT_SAMPLE = "999 MiB · 999%"
LOAD_GAP = 2 * B.STEP
TOP_FRAC = 7

# Typography
T_FIELD = 15
PALETTE_T_FIELD = 13.5
T_PAGE_HINT = B.T_META + 0.5
MONO_CHAR_RATIO = 0.62

# Scale estimation (matches kittymux_pxbar.ui_scale)
DEFAULT_FONT_PT = 11.0
CELL_PER_PT_96 = (4.0 / 3.0) * 1.335
DPI_EST_LO = 1.15
MIN_SCALE = 1.0
SCALE_EPS = 0.01
HALF_PX = 0.5

# Borders, hairlines, search chrome, scrollbars
BORDER_W = 1.0
BORDER_HALF = BORDER_W / 2
BORDER_DARK_ALPHA = 0.22
BORDER_LIGHT_ALPHA = 0.16
HAIRLINE_W = 1.0
HAIRLINE_DARK_ALPHA = 0.09
HAIRLINE_LIGHT_ALPHA = 0.10
SEARCH_ICON_OX = 7
SEARCH_ADV_PAGE = 24
SEARCH_ADV_PALETTE = 22
CARET_W = 1.5
CARET_H_PAGE = 18
CARET_H_PALETTE = 16
CARET_R = 0.75
CARET_GAP = 5
CARET_AFTER = 1
QUERY_RIGHT_PAD = 32
CLEAR_DOT_R = 8
CLEAR_DOT_ALPHA = 0.14
CLEAR_HOVER_ALPHA = 0.22
CLEAR_PRESS_ALPHA = 0.31
CLEAR_CROSS_HALF = 3
CLEAR_STROKE = 1.3
CLEAR_HIT_LEFT = 20
CLEAR_HIT_RIGHT = 4
SCROLLBAR_W = 2.0
SCROLLBAR_INSET = 3.0
SCROLLBAR_ALPHA = 0.20
SCROLLBAR_MIN_H = 20.0

# Controls on other pages
METER_W, METER_H = 96, 4
METER_MIN_W = 32
METER_TRACK_ALPHA = 0.14
TOGGLE_W, TOGGLE_H = 28, 16
TOGGLE_KNOB_R = 6
TOGGLE_OFF_ALPHA = 0.20
SUB_W, SUB_HALF_H, SUB_STROKE = 5, 4, 1.4
SUB_TIP_INSET = 1
SWATCH_R, SWATCH_STEP, SWATCH_MAX = 5, 14, 4
STATE_OX, STATE_ADV = 4, 16

# Palette footer hints
FOOT_LEFT = "↑↓ Move"
FOOT_RIGHT_OPEN = "Enter Open"
FOOT_RIGHT_CLOSE = "Esc Close"
FOOT_HINT_GAP = 14
FOOT_BACK = "Backspace Back"
FOOT_MIN_GAP = 6
HEADER_TITLE_FRAC = 0.50

# Plain line icons for palette actions
ICON_STROKE = 1.3
ICON_PLUS_R = 4.8
ICON_START_R = 5
ICON_SAVE_R, ICON_SAVE_NOTCH = 5, 2
ICON_SPLIT_W, ICON_SPLIT_H, ICON_SPLIT_R = 11.5, 9.5, 1.8
ICON_FLOAT_S, ICON_FLOAT_OFF, ICON_FLOAT_R = 7.4, 1.9, 1.6
ICON_BELL_W, ICON_BELL_H, ICON_BELL_CLAP, ICON_BELL_CLAP_GAP, ICON_BELL_DOME_FRAC, ICON_BELL_RIM = 9.4, 9.6, 1.1, 2.2, 0.68, 1.0
ICON_GEAR_INNER, ICON_GEAR_TICK_IN, ICON_GEAR_TICK_OUT, ICON_GEAR_SPOKES = 2.2, 3.6, 5.2, 8
ICON_FOLDER_W, ICON_FOLDER_H, ICON_FOLDER_TAB = 11.0, 8.5, 4.5
ICON_GAUGE_R = 4.8
ICON_SWATCH_R = 4.6
ICON_KEYS_W, ICON_KEYS_H, ICON_KEYS_R = 11.5, 8.5, 1.8
ICON_ARROW_W, ICON_ARROW_H = 4.2, 3.8


class Card(NamedTuple):
    png: bytes
    x: int              # device px in the pane
    y: int
    width: int
    height: int
    hits: tuple         # (y0, y1, index of the shown item), device px inside the card
    clear: tuple        # (x0, x1): the search field's clear button, or ()
    scroll: int


def scale_for(cell_h: int, *, font_pt=None, display_scale: float | None = None) -> float:
    """Device px per drawn px, matching the header and the sidebar."""
    pt = font_pt if isinstance(font_pt, (int, float)) and not isinstance(font_pt, bool) and font_pt > 0 else DEFAULT_FONT_PT
    ui = PX.ui_scale(pt)
    if isinstance(display_scale, (int, float)) and not isinstance(display_scale, bool) and display_scale > MIN_SCALE + SCALE_EPS:
        return PX.pixel_scale(PX.pixel_scale(display_scale) * ui)
    base_cell = pt * CELL_PER_PT_96
    est_dpi = (cell_h / base_cell) if cell_h > 0 and base_cell > 0 else MIN_SCALE
    dpi = est_dpi if est_dpi >= DPI_EST_LO else MIN_SCALE
    return PX.pixel_scale(PX.pixel_scale(dpi) * ui)


def _rows_room(pane_h: float, foot: float = FOOT_H, head: float = HEAD_H, row_h: float = ROW_H, body_pad: float = 0, top: float | None = None) -> float:
    """The most px the list may take in a pane `pane_h` drawn px high."""
    # Retain the normal page cap across redraws. A lower opening anchor
    # reduces the list further, leaving room for the footer and margin.
    reserved = max(MARGIN, round(pane_h / TOP_FRAC), top or 0)
    return max(row_h, pane_h - reserved - MARGIN - head - foot - body_pad)


def list_room(pane_h: float, top: float | None = None) -> int:
    """How many rows fit without scrolling, beside one group label."""
    return int((_rows_room(pane_h, top=top) - LABEL_H) // ROW_H)


def mono_columns(pane_w: float) -> int:
    """How many characters of a monospaced line a row holds."""
    return int((min(WIDTH, pane_w - 2 * MARGIN) - 2 * PAGE_PAD) / (B.T_TITLE * MONO_CHAR_RATIO))


def _row_height(it: dict, row_h: float, palette: bool) -> float:
    if it.get("mono"):
        return REQUEST_LINE
    if palette and it.get("away_state") and it.get("detail"):
        return PALETTE_AWAY_ROW_H
    return row_h


def _heights(flat, shown, label_h: float, row_h: float, palette: bool = False) -> list:
    return [label_h if kind == "header" else 0 if kind == "gap" else (_row_height(shown[v], row_h, palette) if kind == "item" else row_h)
            for kind, v in flat]


def _toggle(pt, right, cy, on, p, base) -> None:
    if on:
        pt.fill_rrect(right - TOGGLE_W, cy - TOGGLE_H / 2, TOGGLE_W, TOGGLE_H, TOGGLE_H / 2, p.text)
    else:
        pt.fill_rrect(right - TOGGLE_W, cy - TOGGLE_H / 2, TOGGLE_W, TOGGLE_H, TOGGLE_H / 2, *pt.veil(TOGGLE_OFF_ALPHA))
    knob_x = right - (TOGGLE_H / 2 if on else TOGGLE_W - TOGGLE_H / 2)
    pt.dot(knob_x, cy, TOGGLE_KNOB_R, base if on else p.muted)


def _action_icon(pt, name: str, cx: float, cy: float, color: int, row_bg: int) -> None:
    """Plain line icon for a palette action, drawn strictly from named constants."""
    if name == "list":
        B._mark(pt, cx - B.MARK / 2, cy, name, color)
    elif name == "plus":
        B._stroke(pt, color, ICON_STROKE,
                  ((cx - ICON_PLUS_R, cy), (cx + ICON_PLUS_R, cy)),
                  ((cx, cy - ICON_PLUS_R), (cx, cy + ICON_PLUS_R)))
    elif name == "start":
        r = ICON_START_R
        B._stroke(pt, color, ICON_STROKE, ((cx - r, cy - r), (cx + r, cy), (cx - r, cy + r), (cx - r, cy - r)))
    elif name == "save":
        r, notch = ICON_SAVE_R, ICON_SAVE_NOTCH
        B._stroke(pt, color, ICON_STROKE, ((cx - r, cy - r), (cx + r, cy - r), (cx + r, cy + r),
                                          (cx, cy + notch), (cx - r, cy + r), (cx - r, cy - r)))
    elif name == "remove":
        B.cross(pt, cx, cy, color)
    elif name == "away":
        r = ICON_SAVE_R
        B._stroke(pt, color, ICON_STROKE, ((cx - r, cy), (cx - r, cy + r), (cx + r, cy + r), (cx + r, cy)),
                  ((cx, cy - r), (cx, cy + ICON_SAVE_NOTCH)),
                  ((cx - ICON_ARROW_H, cy - ICON_SAVE_NOTCH), (cx, cy + ICON_SAVE_NOTCH), (cx + ICON_ARROW_H, cy - ICON_SAVE_NOTCH)))
    elif name == "search":
        B._search_icon(pt, cx, cy, color)
    elif name == "split":
        pt.stroke_rrect(cx - ICON_SPLIT_W / 2, cy - ICON_SPLIT_H / 2, ICON_SPLIT_W, ICON_SPLIT_H,
                        ICON_SPLIT_R, color, 1.0, ICON_STROKE)
        B._stroke(pt, color, ICON_STROKE, ((cx, cy - ICON_SPLIT_H / 2), (cx, cy + ICON_SPLIT_H / 2)))
    elif name == "float":
        half = ICON_FLOAT_S / 2
        pt.stroke_rrect(cx - half - ICON_FLOAT_OFF, cy - half - ICON_FLOAT_OFF, ICON_FLOAT_S, ICON_FLOAT_S,
                        ICON_FLOAT_R, color, 1.0, ICON_STROKE)
        pt.fill_rrect(cx - half + ICON_FLOAT_OFF, cy - half + ICON_FLOAT_OFF, ICON_FLOAT_S, ICON_FLOAT_S,
                      ICON_FLOAT_R, row_bg)
        pt.stroke_rrect(cx - half + ICON_FLOAT_OFF, cy - half + ICON_FLOAT_OFF, ICON_FLOAT_S, ICON_FLOAT_S,
                        ICON_FLOAT_R, color, 1.0, ICON_STROKE)
    elif name == "bell":
        s, cr = pt.s, pt.cr
        hw, hh = ICON_BELL_W / 2, ICON_BELL_H / 2
        dome_r = hw * ICON_BELL_DOME_FRAC
        dome_y = cy - hh + dome_r
        base_y = cy + hh - ICON_BELL_CLAP_GAP
        cr.new_path()
        cr.arc(cx * s, dome_y * s, dome_r * s, math.pi, 0)
        cr.line_to((cx + dome_r) * s, (base_y - ICON_BELL_RIM) * s)
        cr.line_to((cx + hw) * s, base_y * s)
        cr.line_to((cx - hw) * s, base_y * s)
        cr.line_to((cx - dome_r) * s, (base_y - ICON_BELL_RIM) * s)
        cr.close_path()
        cr.set_source_rgba(*dp.rgb(color))
        cr.set_line_width(ICON_STROKE * s)
        cr.set_line_join(dp.ROUND_JOIN)
        cr.stroke()
        pt.dot(cx, cy + hh, ICON_BELL_CLAP, color)
    elif name == "gear":
        pt.dot(cx, cy, ICON_GEAR_INNER, color, ring=True)
        lines = []
        for i in range(ICON_GEAR_SPOKES):
            ang = i * (2 * math.pi / ICON_GEAR_SPOKES)
            ca, sa = math.cos(ang), math.sin(ang)
            lines.append(((cx + ca * ICON_GEAR_TICK_IN, cy + sa * ICON_GEAR_TICK_IN),
                          (cx + ca * ICON_GEAR_TICK_OUT, cy + sa * ICON_GEAR_TICK_OUT)))
        B._stroke(pt, color, ICON_STROKE, *lines)
    elif name == "folder":
        hw, hh = ICON_FOLDER_W / 2, ICON_FOLDER_H / 2
        B._stroke(pt, color, ICON_STROKE, (
            (cx - hw, cy + hh), (cx - hw, cy - hh), (cx - hw + ICON_FOLDER_TAB, cy - hh),
            (cx - hw + ICON_FOLDER_TAB + ICON_BELL_CLAP, cy - hh + ICON_BELL_CLAP),
            (cx + hw, cy - hh + ICON_BELL_CLAP), (cx + hw, cy + hh), (cx - hw, cy + hh),
        ))
    elif name == "gauge":
        pt.dot(cx, cy, ICON_GAUGE_R, color, ring=True)
        B._stroke(pt, color, ICON_STROKE, ((cx, cy), (cx + ICON_GAUGE_R / 2, cy - ICON_GAUGE_R / 2)))
    elif name == "swatch":
        pt.dot(cx, cy, ICON_SWATCH_R, color, ring=True)
        pt.dot(cx, cy, ICON_GEAR_INNER, color)
    elif name == "keys":
        pt.stroke_rrect(cx - ICON_KEYS_W / 2, cy - ICON_KEYS_H / 2, ICON_KEYS_W, ICON_KEYS_H,
                        ICON_KEYS_R, color, 1.0, ICON_STROKE)
        B._stroke(pt, color, ICON_STROKE, ((cx - ICON_ARROW_H, cy), (cx + ICON_ARROW_H, cy)))
    elif name == "arrow-left":
        B._stroke(pt, color, ICON_STROKE,
                  ((cx + ICON_ARROW_W, cy), (cx - ICON_ARROW_W, cy)),
                  ((cx - ICON_BELL_CLAP, cy - ICON_ARROW_H), (cx - ICON_ARROW_W, cy), (cx - ICON_BELL_CLAP, cy + ICON_ARROW_H)))
    else:
        B._stroke(pt, color, ICON_STROKE,
                  ((cx - ICON_ARROW_W, cy), (cx + ICON_ARROW_W, cy)),
                  ((cx + ICON_BELL_CLAP, cy - ICON_ARROW_H), (cx + ICON_ARROW_W, cy), (cx + ICON_BELL_CLAP, cy + ICON_ARROW_H)))


def _tiles_for(it: dict) -> tuple:
    marks = it.get("marks") or ()
    if marks:
        return tuple(marks)
    if it.get("agent"):
        return (L.key_for_agent(it["agent"]),)
    if it.get("shell"):
        return ("",)
    return ()


def _palette_right_text(it: dict, query: str) -> str:
    """What goes in the right column of a palette row: project for tabs/needs-you, real key for actions."""
    if it.get("project_state") is not None:
        return it["right"] or it["detail"]
    if it.get("icon"):
        return P.chord_label(it["right"]) if it["right"] else ""
    if it["group"] in ("Needs you", "Tabs"):
        return it.get("project") or (it["detail"] if it["group"] == "Tabs" else "")
    if it["right"] and not (query and it.get("section")):
        return P.chord_label(it["right"])
    return it.get("project") or it.get("detail") or ""


def _row_bg(base, dark, picked, pressed, over=False):
    """`over`: the pointer is on a row that Enter does not choose, so it is fainter than the picked one."""
    if pressed:
        return B.surface_bg(B.surface_bg(base, dark), dark)
    return B.surface_bg(base, dark) if picked else th.blend(B.surface_bg(base, dark), base, OVER) if over else base


def _state_mark(pt, cx: float, cy: float, state: str, p, ink=None) -> None:
    B.state_mark(pt, cx, cy, B.G.Row(0, "", "", state=state), p, ink)


def _draw_tiles(pt, left, cy, tiles, row_bg, width, gap) -> float:
    """Draw 1..N stacked brand tiles inside one fixed icon column, using the sidebar's stack_layout helper."""
    cap = B.stack_cap(width)
    shown = tuple(tiles[:cap])
    sx, ssz, sstep, sring = B.stack_layout(len(shown))
    pt.tile_stack(left + (sx - B.PAD), cy - ssz / 2, shown, row_bg, size=ssz, step=sstep, ring=sring, limit=cap)
    return left + B.TILE + gap


def _palette_away_item(pt, it, y, h, width, p, base, query, picked, pressed) -> None:
    cy, left, right = y + h / 2, PALETTE_PAD, width - PALETTE_PAD
    two_line = bool(it.get("detail"))
    y1 = y + AWAY_TITLE_Y if two_line else cy
    row_bg = _row_bg(base, pt.dark, picked, pressed)
    if picked or pressed:
        pt.fill_rrect(PALETTE_INSET, y, width - 2 * PALETTE_INSET, h, PALETTE_PILL_R, row_bg)
    tiles = _tiles_for(it)
    if tiles:
        left = _draw_tiles(pt, left, cy, tiles, row_bg, width, PALETTE_TILE_GAP)
    away_state = it["away_state"]
    raw_ink = p.alert if away_state == "error" else (p.ok or p.done) if away_state == "done" else p.accent
    state_ink = th.ensure_contrast(raw_ink, row_bg, 4.5)
    meta = it.get("right") or ""
    if meta:
        max_right = max(MIN_TITLE_ROOM, (right - left) * PALETTE_RIGHT_MAX_FRAC)
        mw = min(pt.text_w(meta, B.T_META, family=B.UI, tnum=True), max_right)
        if right - left - mw - STATE_ADV - PALETTE_RIGHT_GAP >= PALETTE_MIN_TITLE:
            B._faded(pt, right - mw, y1, meta, B.T_META, state_ink, mw, family=B.UI, tnum=True)
            _state_mark(pt, right - mw - AWAY_MARK_GAP - STATE_OX, y1, away_state, p, state_ink)
            right -= mw + AWAY_MARK_GAP + STATE_ADV + PALETTE_RIGHT_GAP
        else:
            _state_mark(pt, right - STATE_OX, y1, away_state, p, state_ink)
            right -= STATE_ADV
    else:
        _state_mark(pt, right - STATE_OX, y1, away_state, p, state_ink)
        right -= STATE_ADV
    room = max(MIN_TITLE_ROOM, right - left)
    tw = pt.text_w(it["title"], B.T_TITLE, family=B.UI)
    if query and tw <= room:
        x = left
        for piece, hit in P.match_spans(it["title"], query):
            x += pt.text(x, y1, piece, B.T_TITLE, p.text if hit else p.muted, family=B.UI)
    else:
        B._faded(pt, left, y1, it["title"], B.T_TITLE, p.text, room, family=B.UI)
    if two_line:
        detail_room = max(MIN_TITLE_ROOM, width - PALETTE_PAD - left)
        B._faded(pt, left, y + AWAY_DETAIL_Y, it["detail"], B.T_META, p.muted, detail_room, family=B.UI)


def menu_width(items, scale, pal, resources):
    """Fit the label and key on the longest row. Reserve the same check column whether on or off."""
    surface = dp.Surface(1, 1)
    pt = dp.Painter(dp.Canvas(surface), scale, pal, resources)
    width = MIN_CARD_W
    for it in items:
        label = pt.text_w(it["title"], B.T_TITLE, family=B.UI)
        key = _palette_right_text(it, "")
        hint = MENU_GAP + pt.text_w(key, B.T_META, family=B.UI, tnum=True) if key else 0
        width = max(width, label + hint + 2 * PALETTE_PAD + (MENU_TICK if "checked" in it else 0))
    return min(MENU_WIDTH, math.ceil(width))


def _palette_item(pt, it, y, width, p, base, query, picked, pressed, h: float = PALETTE_ROW_H, over=False) -> None:
    if it.get("away_state"):
        _palette_away_item(pt, it, y, h, width, p, base, query, picked, pressed)
        return
    cy, left, right = y + PALETTE_ROW_H / 2, PALETTE_PAD, width - PALETTE_PAD
    row_bg = _row_bg(base, pt.dark, picked, pressed, over)
    if picked or pressed or over:
        pt.fill_rrect(PALETTE_INSET, y, width - 2 * PALETTE_INSET, PALETTE_ROW_H, PALETTE_PILL_R, row_bg)
    if "checked" in it:
        if it["checked"]:
            B._stroke(pt, p.text, TICK_STROKE, tuple((left + x, cy + y) for x, y in TICK))
        left += MENU_TICK
    tiles = _tiles_for(it)
    if tiles:
        left = _draw_tiles(pt, left, cy, tiles, row_bg, width, PALETTE_TILE_GAP)
    elif it.get("icon"):
        _action_icon(pt, it["icon"], left + PALETTE_ICON_BOX / 2, cy, p.muted, row_bg)
        left += PALETTE_ICON_BOX + PALETTE_ICON_GAP
    elif it["group"] in ("Floating", "Sessions"):
        _action_icon(pt, "float" if it["group"] == "Floating" else "folder", left + PALETTE_ICON_BOX / 2, cy, p.muted, row_bg)
        left += PALETTE_ICON_BOX + PALETTE_ICON_GAP
    if it.get("project_state") in ("limited", "waiting", "error", "working"):
        _state_mark(pt, right - STATE_OX, cy, it["project_state"], p)
        right -= STATE_ADV
    meta = _palette_right_text(it, query)
    if meta:
        max_right = right - left - PALETTE_MIN_TITLE - PALETTE_RIGHT_GAP if "divider" in it else max(MIN_TITLE_ROOM, (right - left) * PALETTE_RIGHT_MAX_FRAC)
        mw = min(pt.text_w(meta, B.T_META, family=B.UI, tnum=True), max_right)
        if right - left - mw - PALETTE_RIGHT_GAP >= PALETTE_MIN_TITLE:
            B._faded(pt, right - mw, cy, meta, B.T_META, p.muted, mw, family=B.UI, tnum=True)
            right -= mw + PALETTE_RIGHT_GAP
    if it.get("state") == "error":
        _state_mark(pt, right - STATE_OX, cy, "error", p)          # beside the project: a failed tab reads without its colour
        right -= STATE_ADV
    room = max(MIN_TITLE_ROOM, right - left)
    tw = pt.text_w(it["title"], B.T_TITLE, family=B.UI)
    if it.get("disabled"):
        B._faded(pt, left, cy, it["title"], B.T_TITLE, p.faint, room, family=B.UI)
        return
    if query and tw <= room:
        x = left
        for piece, hit in P.match_spans(it["title"], query):
            x += pt.text(x, cy, piece, B.T_TITLE, p.text if hit else p.muted, family=B.UI)
    else:
        B._faded(pt, left, cy, it["title"], B.T_TITLE, p.alert if it.get("danger") else p.text, room, family=B.UI)


def _request_line(pt, item, y, width, pal):
    text = item["title"]
    if hasattr(pt, "edges"):
        dx = pt.edges(text, B.T_TITLE, family=dp.MONO_FONT)
    else:
        dx = [0.0, *(float(pt.size(pt.layout(text[:i], B.T_TITLE, family=dp.MONO_FONT))[0]) for i in range(1, len(text) + 1))]
    edges = [PAGE_PAD * pt.s + off for off in dx]
    item["edges"] = edges
    if item.get("selection"):
        a, b = item["selection"]
        x0, x1 = sorted((edges[a], edges[b]))
        pt.fill_rrect(x0 / pt.s, y, (x1-x0) / pt.s, REQUEST_LINE, 0, pal.accent, .35)
    B._faded(pt, PAGE_PAD, y + REQUEST_LINE / 2, text, B.T_TITLE, pal.text, width - 2 * PAGE_PAD, family=dp.MONO_FONT)


def _item(pt, it, y, width, p, base, query, picked, pressed, over=False) -> None:
    cy, left, right = y + ROW_H / 2, PAGE_PAD, width - PAGE_PAD
    row_bg = _row_bg(base, pt.dark, picked, pressed, over)
    if picked or pressed or over:
        pt.fill_rrect(B.INSET, y, width - 2 * B.INSET, ROW_H, B.ACTIVE_R, row_bg)
    glyph, tone = it["mark"]
    tiles = _tiles_for(it)
    if tiles:
        left = _draw_tiles(pt, left, cy, tiles, row_bg, width, B.TILE_GAP)
    if it.get("toggle") is not None:
        _toggle(pt, right, cy, it["toggle"], p, base)
        right -= TOGGLE_W + B.STEP
    if it.get("sub"):
        B._stroke(pt, p.faint, SUB_STROKE, ((right - SUB_W, cy - SUB_HALF_H), (right - SUB_TIP_INSET, cy), (right - SUB_W, cy + SUB_HALF_H)))
        right -= SUB_W + B.STEP
    hint = P.chord_glyphs(it["right"]) if it["right"] and not (query and it.get("section")) else ""
    if hint:
        w = pt.text_w(hint, T_PAGE_HINT, family=B.UI, tnum=True)
        w = max(w, METER_MIN_W) if it.get("meter") is not None else w
        pt.text(right - pt.text_w(hint, T_PAGE_HINT, family=B.UI, tnum=True), cy, hint, T_PAGE_HINT,
                p.muted if it.get("meter") is not None else p.faint, family=B.UI, tnum=True)
        right -= w + B.STEP
    for h in reversed([c for c in it.get("swatches") or () if isinstance(c, str) and len(c) == 7 and c.startswith("#")][:SWATCH_MAX]):
        pt.dot(right - SWATCH_R, cy, SWATCH_R, int(h[1:], 16))
        right -= SWATCH_STEP
    if it.get("meter") is not None:
        x = right - METER_W
        pt.fill_rrect(x, cy - METER_H / 2, METER_W, METER_H, METER_H / 2, *pt.veil(METER_TRACK_ALPHA))
        ink = {"hot": p.alert, "warm": p.accent, "muted": p.faint}.get(it.get("tone"), p.text)
        fill = METER_W * max(0.0, min(100.0, it["meter"])) / 100
        if fill > 0:
            pt.fill_rrect(x, cy - METER_H / 2, max(METER_H, fill), METER_H, METER_H / 2, ink)
        right = x - B.STEP
    state = {"warm": "waiting", "hot": "error"}.get(tone) if it["action"].get("op") in ("focus-tab", "jump") else None
    if state and it["group"] == "Tabs":
        _state_mark(pt, right - STATE_OX, cy, state, p)
        right -= STATE_ADV
    family = dp.MONO_FONT if it.get("mono") else B.UI
    room = max(MIN_TITLE_ROOM, right - left)
    if it.get("mono"):                                   # a request to read: all of it
        pt.whole(left, cy, it["title"], B.T_TITLE, p.text, room, family=family)
        return
    tw = pt.text_w(it["title"], B.T_TITLE, family=family)
    if it.get("disabled"):
        B._faded(pt, left, cy, it["title"], B.T_TITLE, p.faint, room, family=family)
        return
    if it.get("load"):
        # A pane's memory and CPU: quiet, in a fixed-width slot so changing digits never shift the row, and only in free room.
        w = pt.text_w(it["load"], T_PAGE_HINT, family=B.UI, tnum=True)
        slot = max(w, pt.text_w(LOAD_SLOT_SAMPLE, T_PAGE_HINT, family=B.UI, tnum=True))
        words = tw + (B.STEP + pt.text_w(it["detail"], B.T_META, family=B.UI) if it["detail"] and it["group"] == "Needs you" else 0)
        if words + LOAD_GAP + slot <= room:
            pt.text(right - w, cy, it["load"], T_PAGE_HINT, p.faint, family=B.UI, tnum=True)
            room -= slot + LOAD_GAP
    if query and tw <= room:
        x = left
        for piece, hit in P.match_spans(it["title"], query):
            x += pt.text(x, cy, piece, B.T_TITLE, p.text if hit else p.muted, family=family)
    else:
        tw = B._faded(pt, left, cy, it["title"], B.T_TITLE, p.text, room, family=family)
    if it["detail"] and room - tw > DETAIL_MIN_ROOM:
        B._faded(pt, left + tw + B.STEP, cy, it["detail"], B.T_META, p.faint, room - tw - B.STEP, family=B.UI)


def _draw_hairline(pt, y: float, width: float) -> None:
    s, cr = pt.s, pt.cr
    alpha = HAIRLINE_DARK_ALPHA if pt.dark else HAIRLINE_LIGHT_ALPHA
    color = 0xFFFFFF if pt.dark else 0x000000
    py = math.floor(y * s) + HALF_PX
    cr.new_path()
    cr.move_to(BORDER_W * s, py)
    cr.line_to((width - BORDER_W) * s, py)
    cr.set_source_rgba(*dp.rgb(color, alpha))
    cr.set_line_width(HAIRLINE_W)
    cr.stroke()


def _draw_palette_footer(pt, width: float, height: float, pal: th.Palette, keys: str, back: bool) -> None:
    _draw_hairline(pt, height - PALETTE_FOOT_H, width)
    left, right, cy = PALETTE_PAD, width - PALETTE_PAD, height - PALETTE_FOOT_H / 2
    if keys:
        B._faded(pt, left, cy, keys, B.T_META, pal.muted, max(MIN_TITLE_ROOM, right - left), family=B.UI)
        return
    if back:
        hints = [FOOT_LEFT, FOOT_RIGHT_OPEN, FOOT_BACK, FOOT_RIGHT_CLOSE]
        widths = [pt.text_w(h, B.T_META, family=B.UI) for h in hints]
        if sum(widths) + FOOT_MIN_GAP * (len(hints) - 1) > right - left:
            for i, line in ((0, cy - PALETTE_FOOT_H / 4), (2, cy + PALETTE_FOOT_H / 4)):
                start = right - widths[i+1]
                B._faded(pt, left, line, hints[i], B.T_META, pal.muted, max(0, start - left - FOOT_MIN_GAP), family=B.UI)
                pt.text(start, line, hints[i+1], B.T_META, pal.muted, family=B.UI)
            return
        gap = (right - left - sum(widths)) / (len(hints) - 1)
        for hint, w in zip(hints, widths):
            pt.text(left, cy, hint, B.T_META, pal.muted, family=B.UI)
            left += w + gap
        return
    cw = pt.text_w(FOOT_RIGHT_CLOSE, B.T_META, family=B.UI)
    ow = pt.text_w(FOOT_RIGHT_OPEN, B.T_META, family=B.UI)
    lw = pt.text_w(FOOT_LEFT, B.T_META, family=B.UI)
    avail = right - left
    right_w = ow + FOOT_HINT_GAP + cw
    if right_w <= avail:
        pt.text(right - cw, cy, FOOT_RIGHT_CLOSE, B.T_META, pal.muted, family=B.UI)
        pt.text(right - right_w, cy, FOOT_RIGHT_OPEN, B.T_META, pal.muted, family=B.UI)
        if lw + FOOT_HINT_GAP + right_w <= avail:
            pt.text(left, cy, FOOT_LEFT, B.T_META, pal.muted, family=B.UI)
    elif cw <= avail:
        pt.text(right - cw, cy, FOOT_RIGHT_CLOSE, B.T_META, pal.muted, family=B.UI)


def _card_x(pane_w: int, card_w: int, margin_px: int, window_w: int, pane_x: int) -> int:
    """Horizontal card placement in device px inside the host pane: centred on the OS window when known, clamped to the pane."""
    if window_w > 0:
        desired = (window_w - card_w) // 2 - pane_x
        lo = min(margin_px, max(0, (pane_w - card_w) // 2))
        hi = max(lo, pane_w - margin_px - card_w)
        return max(lo, min(desired, hi))
    return max(0, (pane_w - card_w) // 2)


def surface(pt, width: float, height: float) -> int:
    """Every card's body and border. Returns the body's colour."""
    base = th.raised(pt.p)
    pt.fill_rrect(0, 0, width, height, RADIUS, base)
    pt.stroke_rrect(BORDER_HALF, BORDER_HALF, width - BORDER_W, height - BORDER_W, RADIUS - BORDER_HALF, 0xFFFFFF if pt.dark else 0x000000,
                    BORDER_DARK_ALPHA if pt.dark else BORDER_LIGHT_ALPHA, width=BORDER_W, inset=BORDER_HALF)
    return base


def small_png(surface):
    """Both painters expose premultiplied BGRA. Use the atlas encoder's bounded buffer when available."""
    import ctypes as ct
    import sys
    import kittymux_cards as cards

    w, h = surface.get_width(), surface.get_height()
    if sys.byteorder == "little" and surface.get_stride() == 4 * w and cards.encoder() is not None:
        surface.flush()
        src = ct.c_ubyte.from_buffer(surface.get_data())
        try:
            return cards._png(ct.byref(src), w, h)
        except ValueError:
            pass
    return B._png(surface)


def render(items, query, index, scroll, pal, pane_w, pane_h, scale, *, title="", placeholder="", keys="", note="",
           resources=None, palette: bool = False, subtitle: str = "", back: bool = False, window_w: int = 0, pane_x: int = 0,
           menu: bool = False, fixed_top: int | None = None, hot=None, pressed=None, said: str = "", heading: str = "") -> Card:
    """The card for a pane of `pane_w` x `pane_h` device px. `palette=True` draws the 330 px command palette with 28 px rows,
    plain line action icons, right-hand project/key column, and hairline footer; other pages keep WIDTH (520 px) and ROW_H (32 px).
    `said` is what your Enter just did: it has the foot to itself."""
    s = scale
    palette = palette or menu
    above = HEADING_H if heading else 0
    head_h = above + (PALETTE_HEAD_H if palette else HEAD_H)
    row_h = PALETTE_ROW_H if palette else ROW_H
    label_h = PALETTE_LABEL_H if palette else LABEL_H
    label_bottom = PALETTE_LABEL_BOTTOM if palette else LABEL_BOTTOM
    body_pad = PALETTE_BODY_PAD if palette else 0
    pad = PALETTE_PAD if palette else PAGE_PAD
    field_size = PALETTE_T_FIELD if palette else T_FIELD
    caret_h = CARET_H_PALETTE if palette else CARET_H_PAGE
    search_adv = SEARCH_ADV_PALETTE if palette else SEARCH_ADV_PAGE
    target_w = PALETTE_WIDTH if palette else WIDTH

    shown = P.filter_items(items, query)
    flat = P.rows_of(items, query)
    if menu:
        flat = [(k, v) for k, v in flat if k == "item"]
        head_h, body_pad, target_w = MENU_PAD, 0, menu_width(shown, s, pal, resources)
    heights = _heights(flat, shown, label_h, row_h, palette)
    if menu:
        heights = [h + (MENU_DIVIDER if shown[i].get("divider") else 0) for h, (_, i) in zip(heights, flat)]
    max_w = max(MIN_CARD_W, pane_w / s - 2 * MARGIN)
    width = min(target_w, max_w, max(1.0, pane_w / s))
    top = max(MARGIN, round(pane_h / s / TOP_FRAC)) if fixed_top is None else fixed_top / s
    foot = PALETTE_FOOT_H if palette else (FOOT_H if keys or any(it.get("help") for it in items) else B.INSET)
    if menu:
        foot = MENU_PAD
    total_h = sum(heights)
    max_body = min(total_h or row_h, _rows_room(pane_h / s, foot, head_h, row_h, body_pad, top))
    pos = next((n for n, (k, v) in enumerate(flat) if k == "item" and v == index), 0)
    first = max(0, min(scroll, max(0, len(flat) - 1)))
    if pos < first:
        first = pos
    while first < pos and sum(heights[first:pos + 1]) > max_body:
        first += 1
    while first > 0 and flat[first - 1][0] != "item" and sum(heights[first - 1:pos + 1]) <= max_body:
        first -= 1                                    # a group's label stays with its first row
    while first > 0 and sum(heights[first - 1:]) <= max_body:
        first -= 1                                    # never blank room below the last row
    visible, used_h = [], 0.0
    for n in range(first, len(flat)):
        kind, v = flat[n]
        h = heights[n]
        if kind == "header":
            item = next((m for m in range(n, len(flat)) if flat[m][0] == "item"), len(flat) - 1)
            if used_h + sum(heights[n:item + 1]) > max_body + HALF_PX:
                break                                 # never draw a heading (or two in a row) whose first row would not fit
        elif kind == "item":
            if used_h + h > max_body + HALF_PX and visible:
                break                                 # never draw a half-clipped row at the bottom
        visible.append((kind, v, h))
        used_h += h
    body = used_h if visible else min(row_h, max_body)
    height = head_h + body + body_pad + foot
    W, H = max(1, int(round(width * s))), max(1, int(round(height * s)))
    surf = dp.Surface(W, H)
    cr = dp.Canvas(surf)
    pt = dp.Painter(cr, s, pal, resources)
    base = surface(pt, width, height)
    left, right, cy = pad, width - pad, (above + head_h) / 2
    x, clear = left, ()
    if heading:
        B._faded(pt, left, above / 2 + B.STEP, heading, field_size, pal.text, max(MIN_TITLE_ROOM, right - left), family=B.UI, weight=B.MEDIUM)
    if query or placeholder:
        B._search_icon(pt, left + SEARCH_ICON_OX, cy, pal.muted)
        x += search_adv
    request = shown[0].get("request_header") if shown else None
    if request:
        agent, name, project = request
        pt.tile_stack(x, cy - B.TILE / 2, (L.key_for_agent(agent),), base)
        x += B.TILE + B.TILE_GAP
        room = right - x
        project_width = min(room * .35, pt.text_w(project, B.T_META, family=B.UI)) if project else 0
        x += B._faded(pt, x, cy, name or title, field_size, pal.text, max(1, room - project_width - B.STEP),
                      family=B.UI, weight=B.MEDIUM) + B.STEP
        if project:
            B._faded(pt, x, cy, project, B.T_META, pal.muted, max(1, right - x), family=B.UI)
    elif subtitle and not query:
        x += B._faded(pt, x, cy, title, field_size, pal.text, (right - x) * HEADER_TITLE_FRAC,
                      family=B.UI, weight=B.MEDIUM) + B.STEP
        B._faded(pt, x, cy, subtitle, B.T_META, pal.muted, max(MIN_TITLE_ROOM, right - x), family=B.UI)
    elif title and not subtitle:
        x += pt.text(x, cy, title, field_size, pal.text, family=B.UI, weight=B.MEDIUM) + B.STEP
    caret_color = pal.accent if palette and not heading else pal.text
    if query:
        end = x + B._faded(pt, x, cy, query, field_size, pal.text, max(MIN_TITLE_ROOM, right - x - QUERY_RIGHT_PAD), family=B.UI)
        pt.fill_rrect(end + CARET_AFTER, cy - caret_h / 2, CARET_W, caret_h, CARET_R, caret_color)
        alpha = CLEAR_PRESS_ALPHA if pressed == "clear" else CLEAR_HOVER_ALPHA if hot == "clear" else CLEAR_DOT_ALPHA
        pt.dot(right - CLEAR_DOT_R, cy, CLEAR_DOT_R, *pt.veil(alpha))
        B._stroke(pt, pal.text if hot == "clear" else pal.muted, CLEAR_STROKE,
                  ((right - CLEAR_DOT_R - CLEAR_CROSS_HALF, cy - CLEAR_CROSS_HALF),
                   (right - CLEAR_DOT_R + CLEAR_CROSS_HALF, cy + CLEAR_CROSS_HALF)),
                  ((right - CLEAR_DOT_R + CLEAR_CROSS_HALF, cy - CLEAR_CROSS_HALF),
                   (right - CLEAR_DOT_R - CLEAR_CROSS_HALF, cy + CLEAR_CROSS_HALF)))
        clear = (int((right - CLEAR_HIT_LEFT) * s), int((right + CLEAR_HIT_RIGHT) * s))
    elif placeholder:
        pt.fill_rrect(x, cy - caret_h / 2, CARET_W, caret_h, CARET_R, caret_color)
        ph_color = pal.muted if palette else pal.faint
        B._faded(pt, x + CARET_GAP, cy, placeholder, field_size, ph_color, max(MIN_TITLE_ROOM, right - x - CARET_GAP), family=B.UI)
    y, hits = head_h, []
    if not flat:
        B._faded(pt, left, y + row_h / 2, note, B.T_TITLE, pal.muted, max(MIN_TITLE_ROOM, right - left), family=B.UI)
    cr.save()
    cr.rectangle(0, head_h * s, W, body * s)
    cr.clip()
    for kind, v, h in visible:
        if kind == "header":
            weight = B.REGULAR if palette else B.SEMIBOLD
            pt.text(left, y + label_h - label_bottom, v, B.T_META, pal.muted, family=B.UI, weight=weight, width=max(MIN_TITLE_ROOM, right - left))
        elif kind == "note":
            B._faded(pt, left, y + row_h / 2, v, B.T_META, pal.muted, right - left, family=B.UI)
        elif kind == "item":
            if menu and shown[v].get("divider"):
                mid = y + MENU_DIVIDER / 2
                B._stroke(pt, pal.line, BORDER_W, ((left, mid), (right, mid)))
                y += MENU_DIVIDER
                h -= MENU_DIVIDER
            if shown[v].get("mono"):
                _request_line(pt, shown[v], y, width, pal)
            elif palette:
                _palette_item(pt, shown[v], y, width, pal, base, query, v == index, v == pressed, h=h, over=v == hot)
            else:
                _item(pt, shown[v], y, width, pal, base, query, v == index, v == pressed, over=v == hot)
            hits.append((int(round(y * s)), int(round(min(y + h, head_h + body) * s)), v))
        y += h
    cr.restore()
    if total_h > body and body > SCROLLBAR_MIN_H:
        off_h = sum(heights[:first])
        thumb_h = max(SCROLLBAR_MIN_H, body * (body / total_h))
        max_off = max(1.0, total_h - body)
        thumb_y = head_h + (body - thumb_h) * min(1.0, off_h / max_off)
        pt.fill_rrect(width - SCROLLBAR_INSET - SCROLLBAR_W, thumb_y, SCROLLBAR_W, thumb_h, SCROLLBAR_W / 2, *pt.veil(SCROLLBAR_ALPHA))
    if menu:
        pass  # No footer or search field in the tab menu.
    elif palette:
        _draw_palette_footer(pt, width, height, pal, keys, back)
    else:
        cy = height - foot / 2
        keys = "" if said else keys
        kw = pt.text_w(keys, B.T_META, family=B.UI) if keys else 0
        if keys:
            pt.text(right - kw, cy, keys, B.T_META, pal.faint, family=B.UI)
        hint = hot if isinstance(hot, int) and 0 <= hot < len(shown) else index
        help_ = said or (shown[hint].get("help") if 0 <= hint < len(shown) else "")
        if help_:
            B._faded(pt, left, cy, help_, B.T_META, pal.muted, max(MIN_TITLE_ROOM, right - left - kw - 2 * B.STEP), family=B.UI)
    x_px = _card_x(pane_w, W, int(round(MARGIN * s)), window_w, pane_x)
    y_px = max(0, min(int(round(top * s)), max(0, pane_h - H)))
    return Card(small_png(surf) if menu else B.picture_png(surf), x_px, y_px, W, H, tuple(hits), clear, first)
