"""SPIKE (parity/renderer-spike, KIRX_PAINT=rust). The few cairo, Pango and Rsvg calls kirX's pictures make, answered by
native/paint (tiny-skia, cosmic-text, skrifa, resvg) over ctypes. The layout code above it does not change, so both painters draw
from the same data. Only the Python standard library and one shared library: it runs in kitty's own Python, which has no cairo or gi."""
from __future__ import annotations

from array import array
import ctypes as ct
import os
import types

LIB = os.environ.get("KIRX_PAINT_LIB") or os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "native/paint/target/release/libkirx_paint.so")
_l = ct.CDLL(LIB)
_p, _f, _i, _u, _z = ct.c_void_p, ct.c_float, ct.c_int, ct.c_uint, ct.c_size_t
for _name, _res, _args in (
        ("kp_new", _p, (_u, _u)), ("kp_free", None, (_p,)), ("kp_data", _p, (_p,)), ("kp_group", None, (_p, _i, _i, _u, _u)),
        ("kp_ungroup", None, (_p, _f, _f, _f, _f, _i)), ("kp_path", None, (_p, _p, _z, _p, _f, _i, _i, _p, _z)),
        ("kp_paint", None, (_p, _p, _i, _p, _z)), ("kp_blit", None, (_p, _p, _f, _f, _f, _p, _z)),
        ("kp_png", _z, (_p, _p, _z)), ("kp_svg", _i, (_p, ct.c_char_p, _f, _f, _f, _f, _p, _z)), ("kp_fonts", _z, (ct.c_char_p, _i)), ("kp_add_font", _z, (ct.c_char_p,)),
        ("kp_layout", _p, (ct.c_char_p, ct.c_char_p, _f, ct.c_ushort, _f, _i, _i, _f, _p)), ("kp_layout_free", None, (_p,)),
        ("kp_text", None, (_p, _p, _f, _f, _p, _p, _p))):
    _fn = getattr(_l, _name)
    _fn.restype, _fn.argtypes = _res, _args


def _at(a):
    return a.buffer_info()[0] if a else None


# ── fonts ────────────────────────────────────────────────────────────────────
class _Fontconfig:
    """Which files to read: the system's own answer, from the libfontconfig every kitty already has loaded. Nothing else is opened,
    so a desktop with a thousand fonts costs what a desktop with ten does."""
    def __init__(self):
        fc = self.fc = ct.CDLL("libfontconfig.so.1")
        for name, res, args in (("FcNameParse", _p, (ct.c_char_p,)), ("FcConfigSubstitute", _i, (_p, _p, _i)), ("FcDefaultSubstitute", None, (_p,)),
                                ("FcFontMatch", _p, (_p, _p, _p)), ("FcPatternGetString", _i, (_p, ct.c_char_p, _i, _p)), ("FcPatternDestroy", None, (_p,)),
                                ("FcCharSetCreate", _p, ()), ("FcCharSetAddChar", _i, (_p, _u)), ("FcCharSetDestroy", None, (_p,)),
                                ("FcPatternAddCharSet", _i, (_p, ct.c_char_p, _p)), ("FcInit", _i, ())):
            fn = getattr(fc, name)
            fn.restype, fn.argtypes = res, args
        fc.FcInit()

    def match(self, name: str, char: int | None = None) -> tuple[str, str]:
        fc = self.fc
        pat = fc.FcNameParse(name.encode())
        if char is not None:
            cs = fc.FcCharSetCreate()
            fc.FcCharSetAddChar(cs, char)
            fc.FcPatternAddCharSet(pat, b"charset", cs)
            fc.FcCharSetDestroy(cs)
        fc.FcConfigSubstitute(None, pat, 0)
        fc.FcDefaultSubstitute(pat)
        got = fc.FcFontMatch(None, pat, ct.byref(_i()))
        out = []
        for key in (b"family", b"file"):
            v = ct.c_char_p()
            out.append(v.value.decode() if got and fc.FcPatternGetString(got, key, 0, ct.byref(v)) == 0 and v.value else "")
        fc.FcPatternDestroy(pat)
        if got:
            fc.FcPatternDestroy(got)
        return out[0], out[1]


_fc, _files, _asked, _family = None, set(), set(), {}


def load_fonts(files=(), hint=True) -> int:
    """`files`: exactly these, or every installed font for ["all"]; none: what fontconfig answers, as text needs it."""
    global _fc
    if files:
        return _l.kp_fonts(b"" if files == ["all"] else "\n".join(files).encode(), int(hint))
    _fc = _Fontconfig()
    empty = os.devnull.encode()
    return _l.kp_fonts(empty, int(hint))


def _add(path):
    if path and path not in _files:
        _files.add(path)
        _l.kp_add_font(path.encode())


def _family_for(families: str, weight: int) -> str:
    """The first of a list of families this machine has; its file for this weight is loaded."""
    key = (families, weight)
    if key not in _family:
        got = ""
        for name in (n.strip() for n in families.split(",")):
            family, path = _fc.match(f"{name}:weight={ {400: 80, 500: 100, 600: 180}.get(weight, 80)}")
            if path and (family.lower() == name.lower() or name in ("sans-serif", "monospace")):
                got = family
                _add(path)
                break
        _family[key] = got or families
    return _family[key]


def _cover(text: str) -> None:
    for c in text:
        o = ord(c)
        if o >= 0x250 and (o >> 7) not in _asked:          # once for each block of 128
            _asked.add(o >> 7)
            _add(_fc.match("sans-serif" if o < 0x1F000 or o > 0x1FFFF else "emoji", o)[1])
        if "emoji" not in _asked and (o == 0xFE0F or 0x231A <= o <= 0x2B55 or 0x1F000 <= o <= 0x1FAFF):      # the colour font itself: native/paint picks it for emoji
            _asked.add("emoji")
            _add(_fc.match("emoji", 0x1F680)[1])


# ── cairo ────────────────────────────────────────────────────────────────────
class Surface:
    def __init__(self, fmt, w, h):
        self.w, self.h, self.a8 = int(w), int(h), fmt == 2
        self._c = _l.kp_new(self.w, self.h)
        if not self._c:
            raise MemoryError("canvas")

    def __del__(self):
        if getattr(self, "_c", None):
            _l.kp_free(self._c)
            self._c = None

    def get_width(self): return self.w
    def get_height(self): return self.h
    def get_stride(self): return (self.w + 3) & ~3 if self.a8 else self.w * 4
    def flush(self): pass
    def mark_dirty(self): pass

    def write_to_png(self, out):
        cap = self.w * self.h * 4 + self.h + 4096
        buf = ct.create_string_buffer(cap)
        out.write(ct.string_at(buf, _l.kp_png(self._c, buf, cap)))

    def get_data(self):
        data = memoryview((ct.c_ubyte * (self.w * self.h * 4)).from_address(_l.kp_data(self._c))).cast("B")
        if not self.a8:
            return data
        alpha, stride = bytes(data[3::4]), self.get_stride()       # a copy of the coverage, padded as cairo pads A8
        return alpha if stride == self.w else b"".join(alpha[y:y + self.w].ljust(stride, b"\0") for y in range(0, len(alpha), self.w))


class Gradient:
    def __init__(self, x0, y0, x1, y1):
        self.x0, self.x1, self.rgba = x0, x1, (0, 0, 0, 1)

    def add_color_stop_rgba(self, at, r, g, b, a):      # kirX only ever fades one colour out
        if at == 0:
            self.rgba = (r, g, b, a)


class _Pattern:
    def set_filter(self, _): pass


class Context:
    def __init__(self, surface):
        self.surface, self._c = surface, surface._c
        self.ops, self.at, self.stack, self.groups = array("f"), (0.0, 0.0), [], []
        self.rgba, self.src, self.fade = array("f", (0, 0, 0, 1)), None, None
        self.over, self.width, self.round, self.clips, self.box, self.k = 1, 2.0, 0, array("f"), None, (1.0, 0.0, 0.0)

    def save(self): self.stack.append((self.rgba, self.src, self.fade, self.over, self.width, self.round, self.clips, self.box, self.k))
    def restore(self): self.rgba, self.src, self.fade, self.over, self.width, self.round, self.clips, self.box, self.k = self.stack.pop()
    def scale(self, x, _y): k, tx, ty = self.k; self.k = (k * x, tx, ty)
    def translate(self, x, y): k, tx, ty = self.k; self.k = (k, tx + k * x, ty + k * y)
    def set_source_rgba(self, r, g, b, a=1.0): self.rgba, self.src, self.fade = array("f", (r, g, b, a)), None, None
    set_source_rgb = set_source_rgba
    def set_source(self, grad): self.rgba, self.src, self.fade = array("f", grad.rgba), None, array("f", (grad.x0, grad.x1))
    def set_source_surface(self, s, x=0, y=0): self.src = (s, x, y)
    def get_source(self): return _Pattern()
    def set_operator(self, op): self.over = int(op != "source")
    def set_line_width(self, w): self.width = w
    def set_line_cap(self, c): self.round = self.round & 2 | (c == "round")
    def set_line_join(self, j): self.round = self.round & 1 | (2 if j == "round" else 0)
    def new_path(self): self.ops = array("f")
    def new_sub_path(self): pass
    def _pt(self, tag, x, y):
        k, tx, ty = self.k
        self.at = (x, y)
        self.ops.extend((tag, k * x + tx, k * y + ty))

    def move_to(self, x, y): self._pt(0, x, y)
    def line_to(self, x, y): self._pt(1, x, y)
    def rel_line_to(self, x, y): self._pt(1, self.at[0] + x, self.at[1] + y)
    def close_path(self): self.ops.append(2)

    def arc(self, x, y, r, a0, a1):
        k, tx, ty = self.k
        self.ops.extend((3, k * x + tx, k * y + ty, k * r, a0, a1 if a1 >= a0 else a1 + 6.283185307179586))

    def rectangle(self, x, y, w, h):
        k, tx, ty = self.k
        x, y, w, h = k * x + tx, k * y + ty, k * w, k * h
        self.ops.extend((0, x, y, 1, x + w, y, 1, x + w, y + h, 1, x, y + h, 2))

    def _draw(self, width):
        ops, self.ops = self.ops, array("f")
        if ops:
            _l.kp_path(self._c, _at(ops), len(ops), _at(self.rgba), width, self.round, self.over, _at(self.clips), len(self.clips))

    def fill(self): self._draw(-1.0)
    def stroke(self): self._draw(self.width * self.k[0])

    def clip(self):
        ops, self.ops = self.ops, array("f")
        if len(ops) == 13:          # a rectangle: cut it by the one before, on whole pixels
            x0, y0, x1, y1 = (round(v) for v in (ops[1], ops[2], ops[4], ops[8]))
            if self.box:
                a, b, c, d = self.box
                x0, y0, x1, y1 = max(x0, a), max(y0, b), min(x1, c), min(y1, d)
            self.box = array("f", (x0, y0, max(x0, x1), max(y0, y1)))
            x0, y0, x1, y1 = self.box
            self.clips = array("f", (0, x0, y0, 1, x1, y0, 1, x1, y1, 1, x0, y1, 2))
        else:
            self.clips = ops

    def paint(self):
        if self.src is None:
            _l.kp_paint(self._c, _at(self.rgba), self.over, _at(self.clips), len(self.clips))
        else:
            (s, x, y), (k, tx, ty) = self.src, self.k
            _l.kp_blit(self._c, s._c, x * k + tx, y * k + ty, k, _at(self.clips), len(self.clips))

    def push_group(self):
        x0, y0, x1, y1 = self.box or (0, 0, self.surface.w, self.surface.h)
        x0, y0, x1, y1 = (int(v) for v in (max(0, x0), max(0, y0), min(self.surface.w, x1), min(self.surface.h, y1)))
        _l.kp_group(self._c, x0, y0, max(1, x1 - x0), max(1, y1 - y0))
        self.save()

    def pop_group(self): self.restore(); return self
    def pop_group_to_source(self): self.restore()
    def paint_with_alpha(self, a): _l.kp_ungroup(self._c, a, 0, 0, 0, 0)

    def mask(self, _group):
        r, g, b, a = self.rgba
        _l.kp_ungroup(self._c, a, r, g, b, 1)


cairo = types.SimpleNamespace(ImageSurface=Surface, Context=Context, LinearGradient=Gradient, FORMAT_ARGB32=0, FORMAT_A8=2, OPERATOR_SOURCE="source",
                              OPERATOR_OVER="over", LINE_CAP_ROUND="round", LINE_JOIN_ROUND="round", FILTER_BILINEAR=0)


# ── Pango ────────────────────────────────────────────────────────────────────
class _Extents:
    __slots__ = ("x", "y", "width", "height")

    def __init__(self, w, h):
        self.x = self.y = 0
        self.width, self.height = w, h


class Layout:
    def __init__(self, text, family, size, weight, width, tnum, track, mid):
        out = (ct.c_float * 3)()
        if _fc is not None:
            family = _family_for(family, int(weight))
            if not text.isascii():
                _cover(text)
        self._l = _l.kp_layout(text.encode("utf8", "replace").replace(b"\0", b""), family.encode(), size, int(weight), -1.0 if width is None else width, int(mid), int(tnum), track, out)
        if not self._l:
            raise RuntimeError("no fonts loaded")
        self.ext = _Extents(-(-out[0] // 1), out[1] + out[2])

    def __del__(self):
        if getattr(self, "_l", None):
            _l.kp_layout_free(self._l)
            self._l = None

    def get_pixel_extents(self):
        return self.ext, self.ext


def show_layout(cr, lo):
    _tag, x, y = cr.ops[-3:]
    cr.ops = array("f")
    _l.kp_text(cr._c, lo._l, x, y, _at(cr.rgba), _at(cr.fade), _at(cr.box))


Pango = types.SimpleNamespace(Weight=types.SimpleNamespace(NORMAL=400, MEDIUM=500, SEMIBOLD=600, BOLD=700))
PangoCairo = types.SimpleNamespace(show_layout=show_layout, update_layout=lambda cr, lo: None)


# ── Rsvg ─────────────────────────────────────────────────────────────────────
class _Box:
    x = y = width = height = 0.0


class Handle:
    def __init__(self, path): self.path = path.encode()

    @classmethod
    def new_from_file(cls, path): return cls(path)

    def render_document(self, cr, vp):
        k, tx, ty = cr.k
        return bool(_l.kp_svg(cr._c, self.path, vp.x * k + tx, vp.y * k + ty, vp.width * k, vp.height * k, _at(cr.clips), len(cr.clips)))


Rsvg = types.SimpleNamespace(Handle=Handle, Rectangle=_Box)
