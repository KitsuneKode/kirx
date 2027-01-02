"""Pack hit locations and Pango title masks in the two clear edges of the horizontal bar.

The shader reads these directly on pointer movement. The outermost scanline maps x to
a slot. The remaining lines hold eight fields per slot and six mask samples per pixel.
"""
from math import ceil, sqrt

import cairo

from kittymux_atlas import _SRGB
from kittymux_paint import Pango, PangoCairo
from kittymux_barpx import UI

MAGIC, FIELDS = 0xA73, 8
_LOW = bytes(round(i * 7 / 255) for i in range(256))
_HIGH = bytes(v << 3 for v in _LOW)
_LINEAR = bytes(_SRGB[min(255, i * 4)] for i in range(256))


def _field(value):
    return bytes((*(_SRGB[((value >> shift) & 15) * 17] for shift in (0, 4, 8)), 255))


def _label(pt, text, room):
    lo = pt.measured(text, 13, family=UI)[0].copy()
    lo.set_width(int(room * Pango.SCALE))
    lo.set_wrap(Pango.WrapMode.WORD_CHAR)
    w, h = lo.get_pixel_size()
    return lo, w + 2, h + 2


def _mask(label, ratio):
    lo, width, height = label
    w, h = ceil(width * ratio), ceil(height * ratio)
    mask = cairo.ImageSurface(cairo.FORMAT_A8, w, h)
    cr = cairo.Context(mask)
    cr.scale(ratio, ratio)
    cr.move_to(1, 1)
    PangoCairo.show_layout(cr, lo)
    mask.flush()
    return mask.get_stride(), bytes(mask.get_data())


def _pack(ink):
    # Two three-bit coverages per channel. Spacing the codes four levels apart
    # survives the sRGB round trip. Use whole-buffer operations on kitty's thread.
    low = int.from_bytes(ink[::2].translate(_LOW), "little")
    high = int.from_bytes(ink[1::2].translate(_HIGH), "little")
    channels = (low | high).to_bytes(len(ink) // 2, "little").translate(_LINEAR)
    pixels = bytearray(b"\xff" * (len(channels) // 3 * 4))
    for i in range(3):
        pixels[2 - i::4] = channels[i::3]
    return pixels


def store(surface, y, height, scale, strip, visible, tips, pt):
    width = surface.get_width()
    band = max(2, (height - round(30 * scale)) // 2)
    # Never overwrite the active pill or the corner badges on tall cell grids.
    band = min(band, round(5 * scale))
    spans = [(round(l * scale), round(r * scale)) for l, r in strip.bounds()]
    row = bytearray(_field(0) * width)
    row[:12] = _field(MAGIC) + _field(round(scale * 256)) + _field(band)
    labels = []
    for i, ((l, r), tip) in enumerate(zip(spans, tips)):
        row[l * 4:r * 4] = _field(i + 1) * (r - l)
        labels.append(_label(pt, tip, width - 48 * scale) if tip else None)

    capacity = ((2 * band - 1) * width - FIELDS * len(visible)) * 6
    needed = sum((w + 3) * h for _, w, h in filter(None, labels))
    ratio = min(1, sqrt(capacity / max(1, needed)))
    # A page of exceptionally long names can exceed the margins. Keep
    # every character, reducing only the resolution of the stored masks.
    while True:
        records, ink = bytearray(), bytearray()
        for (l, r), item, label in zip(spans, visible, labels):
            offset = len(ink)
            w = h = stride = 0
            if label:
                _, w, h = label
                stride, data = _mask(label, ratio)
                ink.extend(data)
            for value in (l, (l >> 12) + 2 * int(item.active), r - l, offset, offset >> 12, w, h, stride):
                records.extend(_field(value))
        if len(ink) <= capacity:
            break
        ratio *= .9
    ink.extend(bytes(-len(ink) % 6))
    records.extend(_pack(ink))
    # The mask height follows from the displayed height and the same ratio.
    row[12:16] = _field(int(ratio * 4095))
    row[16:20] = _field(len(visible))
    surface.flush()
    data = surface.get_data()
    stride = surface.get_stride()
    packed = row + records
    for n in range(ceil(len(packed) / stride)):
        offset = n if n < band else height - 1 - (n - band)
        line = y + (height - 1 - offset if y else offset)
        part = packed[n * stride:(n + 1) * stride]
        data[line * stride:line * stride + len(part)] = part
    surface.mark_dirty()
