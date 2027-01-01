"""Use the sidebar margins for header ink. The tab list keeps its entire height."""
from enum import IntEnum, unique
from math import ceil
from typing import NamedTuple

FOOTER = 108
META = 4            # first rows, for geometry and colours
STRIP = 22          # logical pixels of ink in a 36 px header
TITLE = 240
BUTTONS = 140
CARD_FORMAT = 2874
MOTION_STRIDE = 28


@unique
class CardField(IntEnum):
    """Picture layout for all card features. Arrays start at the named field.
    Four rows of 28 values fit the narrowest rail. Mirror in the shader.
    """
    FORMAT_TAG = 0
    PANE_COUNT = 1
    INK_MARGIN = 2
    HEADER_HEIGHT = 3
    BAR_WIDTH = 4
    FOCUSED_PANE = 5
    PANE_OPACITY = 6
    PILL_HEIGHT = 7
    PANE_RECTS = 8
    TITLE_WIDTH = 40
    STRIP_HEIGHT = 41
    BUTTON_WIDTH = 42
    PATH_STARTS = 43
    CONTROL_MASK = 51
    ACTIVE_LINE = 52
    INACTIVE_LINE = 53
    TITLE_INK = 54
    MUTED_INK = 55
    QUIET_INK = 56
    BUTTON_SPAN = 57
    DROP_TARGET = 58
    FOCUS_CLOCK = 59
    FOCUS_WEIGHTS = 62
    PREVIEW_CLOCK = 70
    DROP_BOUNDS = 73
    DROP_START = 77
    PULSE_CLOCK = 93
    PULSE_TOP = 96
    PULSE_BOTTOM = 97
    PULSE_INK = 98
    PULSE_STRENGTH = 99
    OLD_BANDS = 100
    TARGET_TOP = 109
    TARGET_BOTTOM = 110
    MOTION_FLAGS = 111


class Atlas(NamedTuple):
    margin: int
    strip: int
    title: int
    buttons: int


def margin_limit(width):
    """The header ink at each side is never wider than this, at any scale: between the two the shader draws the sidebar without a read.
    The same sum is `marginLimit` in kittymux-cards.slang."""
    return max(40, width * 4 / 29)


def margin(width, drawn):
    # Avoid the tile and its badges even when the font is very narrow.
    return min(int(8 * drawn), int(margin_limit(width)), max(int(4 * drawn), int((width - 42 * drawn) / 2)))


def plan(width, height, viewport, scale, drawn, count, cell_width=None):
    if width < 32 or width <= 2 * margin(width, drawn) or not 1 <= count <= 8 or height < 175 * scale:
        return None
    strip = round(STRIP * scale)
    buttons = 4 * ceil(BUTTONS * round(36 * scale) / 36 / 4)

    def room(w):
        # Leave columns 0 and 1 for the hover map, a clean background
        # sample and the row map. Three independent coverage bytes fit in one opaque pixel.
        samples = (3 * margin(w, drawn) - 4) * ((height - META) // 2) * 3
        return (samples // strip - buttons) // count

    # Cairo A8 rows must have a multiple-of-four pitch. Shorten titles
    # before giving up cards. Both modes must have room for at least a mark.
    title = 4 * (min(round(TITLE * scale), room(width)) // 4)
    if min(title, room(9 * cell_width) if cell_width else title) < 32 * scale:
        return None
    return Atlas(margin(width, drawn), strip, title, buttons)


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


def clear_of(height):
    """Device pixels from a cut or the window's edge beyond which the shader takes the row map's word. kittymux-cards.slang has the same."""
    return max(24, height / 52)


def row_map(viewport, height, left, panes, header, y0, y1):
    """What the shader reads for the rows y0..y1: three cuts between the panes there, a bit for each of those panes, four more cuts.
    `panes` is in order from the left. All zero: two panes are closer than the map can tell, and the shader tries every pane."""
    clear = ceil(5 * header / 36) + 2        # the corner's curve (10 pt) and the thickest outline are outside this
    here = [r for r in panes if r[1] < y1 and r[3] > y0]
    cuts = [round((a[2] + b[0]) * 512 / viewport) for a, b in zip(here, here[1:])]
    at = [c * viewport / 1024 for c in cuts]
    if any(not a[2] <= c <= b[0] for a, b, c in zip(here, here[1:], at)):
        return (0,) * 8
    far = clear_of(height)
    text = here and all(t + max(header, clear) <= y0 and y1 <= b - clear and l + clear <= lo + far and r - clear >= hi - far
                        for (l, t, r, b), lo, hi in zip(here, [left, *at], [*at, viewport]))
    out = [c + 2048 for c in cuts[:-1]] + (cuts[-1:] or [1023])
    out = [c + (0 if text else 1024) for c in out] + [0] * (7 - len(out))
    return (*out[:3], sum(1 << i for i, r in enumerate(panes) if r in here), *out[3:])


def store_rows(surface, viewport, panes, header):
    """An entry for 8 rows of pixels, down column 1, which the shader covers. Most of a window then costs the shader one read, and a
    header or an outline finds its pane without trying them all. Returns the rows of pixels that did not fit, which cost the most."""
    height, stride = surface.get_height(), surface.get_stride()
    clear = ceil(5 * header / 36) + 2
    rows = (height >> 3) - 1
    at = {0, rows}
    for _, t, _, b in panes:
        for y in (t, b, t + max(header, clear), b - clear):
            at |= {min(rows, max(0, y >> 3)), min(rows, max(0, -(-y >> 3)))}
    at, lost = sorted(at), 0
    surface.flush()
    data = surface.get_data()
    for a, b in zip(at, at[1:]):
        end = height if b == rows else 8 * b     # the last entry also answers for the pixels below it
        entries = row_map(viewport, height, surface.get_width(), panes, header, 8 * a, end)
        lost += 0 if entries[0] else end - 8 * a
        for k, v in enumerate(entries):
            first = (META + 1 + k * rows + a) * stride + 4
            last = first + (b - a) * stride
            for i, c in enumerate((_SRGB[17 * (v & 15)], _SRGB[17 * (v >> 4 & 15)], _SRGB[17 * (v >> 8)], 255)):
                data[first + i:last:stride] = bytes((c,)) * (b - a)
    surface.mark_dirty()
    return lost
