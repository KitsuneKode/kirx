"""Use the sidebar margins for header ink. The tab list keeps its entire height."""
from enum import IntEnum, unique
from math import ceil
from typing import NamedTuple

FOOTER = 108
META = 4            # first rows, for geometry and colours
TILE = 32           # device pixels per lookup in the bottom margin
STRIP = 22          # logical pixels of ink in a 36 px header
TITLE = 240
BUTTONS = 140
CARD_FORMAT = 2873


@unique
class CardField(IntEnum):
    """Fields following the eight path offsets. Keep the shader declarations in sync."""
    CONTROL_MASK = 51
    ACTIVE_LINE = 52
    INACTIVE_LINE = 53
    TITLE_INK = 54
    MUTED_INK = 55
    DROP_ACCENT = 56
    BUTTON_SPAN = 57
    DROP_TARGET = 58


class Atlas(NamedTuple):
    margin: int
    strip: int
    title: int
    buttons: int
    tile_rows: int


def margin(width, drawn):
    # Avoid the tile and its badges even when the font is very narrow.
    return min(int(8 * drawn), max(int(4 * drawn), int((width - 42 * drawn) / 2)))


def plan(width, height, viewport, scale, drawn, count, cell_width=None):
    if width < 32 or width <= 2 * margin(width, drawn) or not 1 <= count <= 8 or height < 175 * scale:
        return None
    strip = round(STRIP * scale)
    buttons = 4 * ceil(BUTTONS * round(36 * scale) / 36 / 4)

    def room(w):
        # Leave columns 0 and 1 for the hover map and a clean background
        # sample. Three independent coverage bytes fit in one opaque pixel.
        samples = (3 * margin(w, drawn) - 4) * ((height - META) // 2) * 3
        return (samples // strip - buttons) // count

    # Cairo A8 rows must have a multiple-of-four pitch. Shorten titles
    # before giving up cards. Both modes must have room for at least a mark.
    title = 4 * (min(round(TITLE * scale), room(width)) // 4)
    if min(title, room(9 * cell_width) if cell_width else title) < 32 * scale:
        return None
    edge = margin(width, drawn)
    cells = ceil(viewport / TILE) * ceil(height / TILE)
    rows = ceil(cells / (width - 2 * edge))
    return Atlas(edge, strip, title, buttons, rows if rows <= int(10 * drawn) else 0)


# The shader samples in linear light. Apply the inverse transfer before
# sending the opaque mask through kitty's sRGB background image loader.
_SRGB = bytes(round(255 * (12.92 * v if v <= .0031308 else 1.055 * v ** (1/2.4) - .055))
              for v in (n / 255 for n in range(256)))


def store_masks(surface, packing, titles, buttons):
    """Consecutive runs go down a column, R then G then B, left margin then right."""
    for mask in (titles, buttons):
        mask.flush()
    raw = (bytes(titles.get_data()) + bytes(buttons.get_data())).translate(_SRGB)
    half = (surface.get_height() - META) // 2
    stride, width = surface.get_stride(), surface.get_width()
    surface.flush()
    data = surface.get_data()
    edge = packing.margin
    # The tab menu never touches the left margin. It can cover the
    # right one, so put a second copy half a window away on that side.
    left = (edge - 2) * 2
    if len(raw) > (left + edge) * half * 3:
        raise ValueError("header ink exceeds the atlas")
    for block in range(ceil(len(raw) / (3 * half))):
        if block < left:
            x, copies = 2 + block // 2, (block % 2,)
        else:
            x, copies = width - edge + block - left, (0, 1)
        for copy in copies:
            offset = stride * (META + copy * half) + 4 * x
            end = offset + half * stride
            data[offset + 3:end:stride] = b"\xff" * half
            for channel in range(3):
                start = (block * 3 + channel) * half
                data[offset + 2 - channel:end:stride] = raw[start:start + half].ljust(half, b"\0")
    surface.mark_dirty()


def store_tiles(surface, packing, viewport, panes):
    """Coarse interior tiles skip the rectangle scan, with no partial-edge guesses."""
    if not packing.tile_rows:
        return
    width, height, edge = surface.get_width(), surface.get_height(), packing.margin
    cols = ceil(viewport / TILE)
    pitch = width - 2 * edge
    entries = bytearray(pitch * packing.tile_rows)
    for i, (_, (l, t, r, b), *_) in enumerate(panes, 1):
        # A tile entirely inside a rectangle has a unique owner.
        x0, x1 = ceil(l / TILE), r // TILE
        for y in range(ceil(t / TILE), b // TILE):
            if x1 > x0:
                entries[y * cols + x0:y * cols + x1] = bytes([_SRGB[i * 17]]) * (x1 - x0)
    surface.flush()
    data = surface.get_data()
    for row in range(packing.tile_rows):
        start = ((height - 1 - row) * width + edge) * 4
        end = start + pitch * 4
        data[start + 2:end:4] = entries[row * pitch:(row + 1) * pitch]
        data[start + 3:end:4] = b"\xff" * pitch
    surface.mark_dirty()
