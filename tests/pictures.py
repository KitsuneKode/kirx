"""Read a picture back in a test, whichever painter drew it: a PNG as the pixels a painter's surface holds. No Cairo and no PIL."""
import os
import struct
import sys
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))


def decode(data: bytes):
    """(width, height, bytes a pixel, rows) of an 8-bit RGB or RGBA PNG."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, w, h, bpp = 8, b"", 0, 0, 4
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h, depth, ctype = struct.unpack(">IIBB", body[:10])
            assert (depth, ctype) in ((8, 6), (8, 2)), (depth, ctype)
            bpp = 4 if ctype == 6 else 3
        elif kind == b"IDAT":
            idat += body
        pos += 12 + n
    raw, rows, prev, stride = zlib.decompress(idat), [], bytearray(w * bpp), w * bpp
    for y in range(h):
        f, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride if f else 0):
            a = line[i - bpp] if i >= bpp else 0
            b, c = prev[i], prev[i - bpp] if i >= bpp else 0
            if f == 1:
                line[i] = (line[i] + a) & 255
            elif f == 2:
                line[i] = (line[i] + b) & 255
            elif f == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(line)
        prev = line
    return w, h, bpp, rows


def decode_png(data: bytes):
    """(width, height, rows of (r, g, b, a))."""
    w, h, bpp, rows = decode(data)
    return w, h, [[tuple(row[x * bpp:x * bpp + bpp]) + ((255,) if bpp == 3 else ()) for x in range(w)] for row in rows]


def read_png(data: bytes):
    """The PNG on a surface of the painter in use: blue first, the colours multiplied by the alpha."""
    import kittymux_paint as dp
    w, h, bpp, rows = decode(data)
    surf = dp.Surface(w, h)
    out, stride = surf.get_data(), surf.get_stride()

    def times(c, a):
        v = c * a + 128
        return (v + (v >> 8)) >> 8

    for y, row in enumerate(rows):
        alpha = row[3::4] if bpp == 4 else b"\xff" * w
        line = bytearray(w * 4)
        for i in range(3):
            line[2 - i::4] = bytes(map(times, row[i::bpp], alpha))
        line[3::4] = alpha
        out[y * stride:y * stride + w * 4] = bytes(line)
    surf.mark_dirty()
    return surf
