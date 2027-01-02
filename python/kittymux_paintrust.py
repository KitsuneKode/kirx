"""The drawing under kittymux_paint with kirX's own library (native/paint), where kitty's Python has no Cairo: the official kitty builds.
It has kittymux_paintcairo's names, and a canvas with the Cairo verbs kirX uses. Importing it fails, with the reason, when the library
is missing, from another version of kirX or finds no fonts. Nothing outside kittymux_paint imports it."""
from __future__ import annotations

import ctypes as ct
import math
import struct
import sys

import kittymux_logos
import kittymux_sharedlib

NAME = "rust"
ABI = 4                  # native/paint/src/lib.rs: change both with any change to the interface
LIB = kittymux_sharedlib.LIB
OVER, SOURCE = 0.0, 1.0
BUTT, ROUND_CAP = 0, 1
MITER, ROUND_JOIN = 0, 2


class PaintError(RuntimeError):
    """The library could not draw it. Whoever asked for the picture shows text instead."""


Error = PaintError


def _floats(*values) -> bytes:
    return struct.pack(f"{len(values)}f", *values)


def _why(lib) -> str:
    why = ct.create_string_buffer(400)
    n = lib.kp_error(why, len(why))
    return why.raw[:n].decode(errors="replace") or "the picture could not be drawn"


def _open() -> ct.CDLL:
    if sys.byteorder != "little":
        raise ImportError("kirX's painter needs a little-endian computer")
    if not LIB.is_file():
        raise ImportError(f"{LIB} is not there")
    try:
        lib = kittymux_sharedlib.load(LIB)
        lib.kp_abi.argtypes, lib.kp_abi.restype = [], ct.c_uint32
        abi = lib.kp_abi()
        if abi != ABI:
            raise ImportError(f"{LIB} is from another version of kirX ({abi}, not {ABI})")
        ptr, data, n, f, i = ct.c_void_p, ct.c_char_p, ct.c_size_t, ct.c_float, ct.c_int
        for name, out, args in (
            ("kp_error", n, [ptr, n]),
            ("kp_canvas", ptr, [ct.c_uint32, ct.c_uint32, i]), ("kp_canvas_free", None, [ptr]), ("kp_pixels", ptr, [ptr]),
            ("kp_fill", i, [ptr, data, n, data, f, i, data, n]), ("kp_image", i, [ptr, ptr, i, i, f, data, n]),
            ("kp_group", i, [ptr, data, n]), ("kp_ungroup", i, [ptr, f, data, n]),
            ("kp_mark", ptr, [data, n]), ("kp_mark_free", None, [ptr]), ("kp_mark_draw", i, [ptr, ptr, data, data, data, n]),
            ("kp_mark_cover", i, [ptr, data, ct.c_uint32, ptr]),
            ("kp_line", ptr, [data, n, data, n, data, ptr]), ("kp_line_free", None, [ptr]), ("kp_text", i, [ptr, ptr, f, f, data, data, n]),
            ("encode", n, [ptr, n, n, ptr, n]),
        ):
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = out, args
        # The fonts it will need anyway: better now than half-way, and before a reload gives up the library that draws.
        line = lib.kp_line(b"A", 1, b"sans-serif", 10, _floats(13.0, 400, -1.0, 0, 0, 0), (ct.c_float * 2)())
        if not line:
            raise ImportError(f"{LIB} found no fonts: {_why(lib)}")
        lib.kp_line_free(line)
        return lib
    except (OSError, AttributeError) as e:
        raise ImportError(f"{LIB} cannot be loaded: {e}") from None


_lib = _open()


def _ok(done):
    if not done:
        raise PaintError(_why(_lib))
    return done


class _Owned:
    """Something the library made. It goes back to the library that made it, also after a reload has opened a newer one."""
    _free = None
    ptr = None

    def __del__(self):
        if self.ptr:
            self._free(self.ptr)
            self.ptr = None


class Surface(_Owned):
    _free = _lib.kp_canvas_free

    def __init__(self, w: int, h: int, mask: bool = False):
        if not (0 < w <= 10000 and 0 < h <= 10000):
            raise PaintError(f"a picture of {w} x {h} pixels cannot be drawn")
        self.ptr = _ok(_lib.kp_canvas(w, h, mask))
        self._w, self._h, self._stride = w, h, (w * (1 if mask else 4) + 3) & ~3
        self._pixels = _ok(_lib.kp_pixels(self.ptr))

    def get_width(self):
        return self._w

    def get_height(self):
        return self._h

    def get_stride(self):
        return self._stride

    def get_data(self):
        """The pixels themselves, to read and to write: blue first, the colours already multiplied by the alpha."""
        px = (ct.c_ubyte * (self._stride * self._h)).from_address(self._pixels)
        px.surface = self                                   # as long as anyone looks at them
        return memoryview(px).cast("B")

    def flush(self):
        pass                                                # nothing is ever drawn later

    mark_dirty = flush

    def write_to_png(self, out) -> None:
        room = min(32_000_000, 4 * self._w * self._h + self._h + 4096)
        buf = ct.create_string_buffer(room)
        n = _lib.encode(self._pixels, self._w, self._h, buf, room)
        if not n:
            raise PaintError("the picture could not be packed")
        out.write(buf[:n])


def surface(w: int, h: int) -> Surface:
    return Surface(w, h)


def coverage(w: int, h: int) -> Surface:
    return Surface(w, h, True)


class Canvas:
    """The part of cairo.Context kirX draws with. Coordinates move and scale, and nothing else."""
    def __init__(self, surf: Surface):
        self._surf, self._c = surf, surf.ptr
        self._start = None
        self.new_path()
        self._stack = []
        # offset x, y, scale; colour; line width, cap, corner; how colours meet; clip rectangle, clip shape, both packed
        self._ox = self._oy = 0.0
        self._k = 1.0
        self._rgba, self._picture = (0.0, 0.0, 0.0, 1.0), None
        self._width, self._cap, self._join, self._op = 2.0, BUTT, MITER, OVER
        self._rect, self._shape, self._clip, self._clip_n = None, (), None, 0

    _STATE = ("_ox", "_oy", "_k", "_rgba", "_picture", "_width", "_cap", "_join", "_op", "_rect", "_shape", "_clip", "_clip_n")

    def get_target(self) -> Surface:
        return self._surf

    def save(self):
        self._stack.append([getattr(self, name) for name in self._STATE])

    def restore(self):
        for name, value in zip(self._STATE, self._stack.pop()):
            setattr(self, name, value)

    def translate(self, x, y):
        self._ox += x * self._k
        self._oy += y * self._k

    def scale(self, x, y):
        if x != y:
            raise PaintError("kirX scales both ways alike")
        self._k *= x

    # the path ---------------------------------------------------------------------------------------------------------
    def new_path(self):
        self._path, self._at, self._closed = [], None, False

    def new_sub_path(self):
        self._at, self._closed = None, False

    def _to(self, x, y):
        self._at = (self._ox + x * self._k, self._oy + y * self._k)
        return self._at

    def _go_on(self):
        """After a part was closed the next line starts where that part did."""
        if self._closed:
            self._path += (0.0, *self._start)
            self._closed = False

    def move_to(self, x, y):
        self._closed = False
        self._start = self._to(x, y)
        self._path += (0.0, *self._at)

    def line_to(self, x, y):
        if self._at is None:
            return self.move_to(x, y)
        self._go_on()
        self._path += (1.0, *self._to(x, y))

    def rel_line_to(self, x, y):
        if self._at is None:
            raise PaintError("a line from nowhere")
        self._go_on()
        self._at = (self._at[0] + x * self._k, self._at[1] + y * self._k)
        self._path += (1.0, *self._at)

    def curve_to(self, x1, y1, x2, y2, x, y):
        if self._at is None:
            self.move_to(x1, y1)
        self._go_on()
        self._path += (4.0, *self._to(x1, y1), *self._to(x2, y2), *self._to(x, y))

    def arc(self, x, y, r, start, end):
        while end < start:
            end += 2 * math.pi
        x, y, r = self._ox + x * self._k, self._oy + y * self._k, r * self._k
        if self._at is None:
            self._start = (x + r * math.cos(start), y + r * math.sin(start))
            self._path += (0.0, *self._start)
        self._go_on()
        self._path += (3.0, x, y, r, start, end)            # joined to what is open, as Cairo does
        self._at = (x + r * math.cos(end), y + r * math.sin(end))

    def close_path(self):
        if self._at is not None and not self._closed:
            self._path.append(2.0)
            self._at, self._closed = self._start, True

    def rectangle(self, x, y, w, h):
        x0, y0 = self._start = self._to(x, y)
        x1, y1 = x0 + w * self._k, y0 + h * self._k
        self._path += (0.0, x0, y0, 1.0, x1, y0, 1.0, x1, y1, 1.0, x0, y1, 2.0)
        self._at, self._closed = self._start, True

    # the colour and the pen -------------------------------------------------------------------------------------------
    def set_source_rgba(self, r, g, b, a=1.0):
        self._rgba, self._picture = (r, g, b, a), None

    set_source_rgb = set_source_rgba

    def set_source_surface(self, surf, x=0, y=0):
        self._picture = surf, int(round(self._ox + x * self._k)), int(round(self._oy + y * self._k))

    def set_operator(self, op):
        self._op = op

    def set_line_width(self, width):
        self._width = width

    def set_line_cap(self, cap):
        self._cap = cap

    def set_line_join(self, join):
        self._join = join

    # drawing ----------------------------------------------------------------------------------------------------------
    def _ink(self, fade=(0.0, 0.0)) -> bytes:
        return _floats(*self._rgba, self._op, *fade)

    def clip(self):
        p = self._path
        x0, y0, x1, y1 = self._rect or (0.0, 0.0, self._surf._w, self._surf._h)
        if len(p) == 13 and p[0::3] == [0.0, 1.0, 1.0, 1.0, 2.0] and p[2] == p[5] and p[4] == p[7] and p[8] == p[11] and p[10] == p[1]:
            self._rect = (max(x0, p[1]), max(y0, p[2]), min(x1, p[7]), min(y1, p[8]))
        elif self._shape:
            raise PaintError("one shape clipped by another")
        else:
            self._rect, self._shape = (x0, y0, x1, y1), tuple(p)
        self._clip = _floats(*self._rect, *self._shape)
        self._clip_n = len(self._clip) // 4
        self.new_path()

    def _draw(self, width, corners):
        p = self._path
        _ok(_lib.kp_fill(self._c, _floats(*p), len(p), self._ink(), width, corners, self._clip, self._clip_n))
        self.new_path()

    def fill(self):
        if self._path:
            self._draw(-1.0, 0)

    def stroke(self):
        if self._path:
            self._draw(self._width * self._k, self._cap | self._join)

    def paint(self):
        self.paint_with_alpha(1.0)

    def paint_with_alpha(self, alpha):
        if self._picture is None:
            r, g, b, a = self._rgba
            _ok(_lib.kp_fill(self._c, None, 0, _floats(r, g, b, a * alpha, self._op, 0.0, 0.0), -1.0, 0, self._clip, self._clip_n))
        elif self._picture == "group":
            self._picture = None
            _ok(_lib.kp_ungroup(self._c, alpha, self._clip, self._clip_n))
        else:
            surf, x, y = self._picture
            _ok(_lib.kp_image(self._c, surf.ptr, x, y, alpha, self._clip, self._clip_n))

    def push_group(self):
        _ok(_lib.kp_group(self._c, self._clip, self._clip_n))

    def pop_group_to_source(self):
        self._picture = "group"                             # laid down, and gone, with the paint that always follows


canvas = Canvas


# ── text ─────────────────────────────────────────────────────────────────────
class _Line(_Owned):
    _free = _lib.kp_line_free

    def __init__(self, ptr, w, h):
        self.ptr, self.size = ptr, (w, h)


def line(cr, text: str, px: float, weight: int, family: str, width: float | None, tnum: bool, mid: bool, plain: bool = False) -> _Line:
    """One line of text, set: `px` and `width` in device pixels. Longer than `width` it ends in "…", or has it in the middle.
    `plain`: every character by itself, no two drawn as one sign."""
    data, names, out = text.encode(errors="replace"), family.encode(), (ct.c_float * 2)()
    style = _floats(px, weight, -1.0 if width is None else max(0.0, width), mid, tnum, plain)
    ptr = _ok(_lib.kp_line(data, len(data), names, len(names), style, out))
    return _Line(ptr, round(out[0]), round(out[1]))


def size(cr, lo: _Line) -> tuple[int, int]:
    """Its width and height in device pixels."""
    return lo.size


def show(cr: Canvas, lo: _Line, x: float, y: float, rgba, fade: tuple[float, float] | None = None) -> None:
    """Draw it with its top left corner at (x, y), device pixels. `fade`: where the colour starts to run out, and where it has."""
    if type(lo) is not _Line:
        raise PaintError("text set by another painter")
    cr.set_source_rgba(*rgba)
    ink = cr._ink((cr._ox + fade[0], cr._ox + fade[1]) if fade else (0.0, 0.0))
    _ok(_lib.kp_text(cr._c, lo.ptr, cr._ox + x, cr._oy + y, ink, cr._clip, cr._clip_n))
    cr.new_path()


# ── marks ────────────────────────────────────────────────────────────────────
class _Mark(_Owned):
    _free = _lib.kp_mark_free

    def __init__(self, data: bytes):
        self.ptr = _ok(_lib.kp_mark(data, len(data)))


def mark(path: str) -> _Mark:
    return _Mark(kittymux_logos.mark_data(path))


def draw_mark(cr: Canvas, handle: _Mark, x, y, w, h, rgba=None) -> None:
    """Fit an SVG into a box, in its own colours or as a shape in one."""
    if type(handle) is not _Mark:
        raise PaintError("a mark read by another painter")
    if rgba is not None:
        cr.set_source_rgba(*rgba)
    k = cr._k
    _ok(_lib.kp_mark_draw(cr._c, handle.ptr, _floats(cr._ox + x * k, cr._oy + y * k, w * k, h * k), cr._ink() if rgba is not None else None,
                          cr._clip, cr._clip_n))


def mark_cover(handle: _Mark, x, y, w, h, side: int) -> bytes:
    """Its coverage of a square `side` pixels wide, each pixel the mean of four samples."""
    out = ct.create_string_buffer(side * side)
    _ok(_lib.kp_mark_cover(handle.ptr, _floats(x, y, w, h), side, out))
    return out.raw
