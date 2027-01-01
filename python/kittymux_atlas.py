"""Pack the pane headers into unused sidebar pixels. All dimensions here are device pixels."""
from math import ceil
from typing import NamedTuple

FOOTER = 108
MIN_LIST = 156  # toggle, one labelled row and both paging controls
BUTTONS = 140
TITLE = 240
STRIP = 22      # central ink of a 36 px header, without its empty margins


class Atlas(NamedTuple):
    start: int
    end: int
    tile: int
    segments: int
    strip: int


def plan(width, height, viewport, scale, drawn, count, cell_width=None):
    from kittymux_pxbar import RAIL_MAX

    if width < 32 or not 1 <= count <= 8:
        return None
    h = round(36 * scale)
    start = height - (count + 1) * h - 16
    if start < 175 * scale:
        return None
    rail = width < RAIL_MAX * drawn
    strip = round(STRIP * scale)
    if not rail and cell_width:
        # A short window should decline cards in both modes. Reserve the
        # minimum needed by kitty's nine-column rail even when wide.
        narrow = 9 * cell_width
        rows = count + ceil(BUTTONS * h / 36 / narrow)
        if height - round(FOOTER * drawn) - rows * strip < ceil(MIN_LIST * drawn):
            return None
    if not rail and width >= 152 * scale:
        tile = (height + 7) // 8
        if width < (viewport + 7) // 8 or start - tile < 200 * scale:
            tile = 0
        return Atlas(start - tile, height, tile, 1, h)
    # Leave the controls at the bottom of the actual window. Prefer room
    # for several rows above the atlas to a longer path in the header.
    end = height - (round(FOOTER * drawn) if rail else 16)
    buttons = ceil(BUTTONS * h / 36 / width)
    capacity = (end - ceil(MIN_LIST * drawn)) // strip - buttons
    if capacity < count:
        return None
    wanted = ceil(TITLE * scale / width)
    comfortable = ((end - ceil(360 * drawn)) // strip - buttons) // count
    segments = min(wanted, capacity // count, max(ceil(150 * scale / width), comfortable))
    return Atlas(end - (count * segments + buttons) * strip, end, 0, segments, strip)


def wrap(cr, source, start, width, segments, strip, h):
    """Copy pixel-aligned slices after shaping each title just once, including its fade."""
    cr.save()
    for index in range(segments):
        y = start + index * strip
        cr.set_source_surface(source, -index * width, y - (h - strip) // 2)
        cr.rectangle(0, y, width, strip)
        cr.fill()
    cr.restore()
