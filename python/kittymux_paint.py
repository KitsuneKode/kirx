"""What the pictures are painted with: text (pango), marks (rsvg) and shapes (cairo) at any scale, in the theme's colours. The sidebar
(kittymux_barpx) and the card (kittymux_cardpx) share it, so they are one system. No kitty imports."""
from __future__ import annotations

import atexit
import functools
import gc
import importlib
import math
import os
import sys
import types
import weakref
from collections import OrderedDict


def _load_pango():
    """gi looks up two names in asyncio while it loads, for programs with an event loop. Loading asyncio for them is 30 ms of
    every new window and every card, so gi gets a stand-in with those names; anything else it asks for is the real module's."""
    def real(name):
        if name.startswith("__"):                # the import system looking at the stand-in
            raise AttributeError(name)
        if sys.modules.get("asyncio") is stand_in:
            del sys.modules["asyncio"]
        return getattr(importlib.import_module("asyncio"), name)

    stand_in = types.ModuleType("asyncio")
    stand_in.__getattr__ = real
    stand_in.InvalidStateError = type("InvalidStateError", (Exception,), {})
    stand_in._get_running_loop = lambda: None
    sys.modules.setdefault("asyncio", stand_in)
    try:
        import gi
        for name, version in (("Pango", "1.0"), ("PangoCairo", "1.0"), ("Rsvg", "2.0")):
            gi.require_version(name, version)
        from gi.repository import Pango, PangoCairo, Rsvg
    finally:
        if sys.modules.get("asyncio") is stand_in:
            del sys.modules["asyncio"]
    return Pango, PangoCairo, Rsvg


Pango, PangoCairo, Rsvg = _load_pango()
import cairo  # noqa: E402

import kittymux_logos as logos  # noqa: E402
import kittymux_theme as th  # noqa: E402

PAINTER = "cairo"
SOURCE, ROUND_CAP, ROUND_JOIN = cairo.OPERATOR_SOURCE, cairo.LINE_CAP_ROUND, cairo.LINE_JOIN_ROUND
REGULAR, MEDIUM, SEMIBOLD = 400, 500, 600
Error = cairo.Error


def Surface(w: int, h: int):
    return cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)


def Coverage(w: int, h: int):
    return cairo.ImageSurface(cairo.FORMAT_A8, w, h)


Canvas = cairo.Context

ICONS = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "assets", "icons")

INK_GROW_MAX = 1.5       # a mark drawn small inside its own box (goose fills 70 %) grows to fill it, at most this much
WIDE_REACH = 1.15        # a very wide mark (Go: 100 % x 38 %) may run this far past the box's width, so it is not a sliver

TILE_SIZE = 20.0         # logical pt: rounded app tile side
TILE_R = 5.5             # logical pt: rounded tile corner radius
TILE_RIM = 0.5           # logical pt: inset inner rim stroke width
TILE_RIM_DARK = 0.141    # #ffffff24 on dark themes
TILE_RIM_LIGHT = 0.122   # #0000001f on light themes
SHEET_RIM_LIGHT = 0.24   # a white sheet behind another tile has no mark to show where it ends
STACK_STEP = 7.0         # logical pt: 20 - 13 overlap per extra tile in a stack
STACK_RING = 1.5         # logical pt: gap ring around front tiles in the row's background
STACK_MAX = 5            # most tiles drawn for a multi-pane tab


# what release() has to empty, across reloads of this file
_RT = sys.modules.setdefault("_kittymux_paint_rt", types.SimpleNamespace(resources=weakref.WeakSet(), hooked=False))


def release() -> None:
    """Let go of every cairo font. A process with kitty inside resets cairo on its way out (cairo_debug_reset_static_data), and cairo
    aborts when a font is still held: by a layout we kept, by the frames of an error that ended the process, or by pango's shared font
    map. The last is replaced with an empty one, because gi takes no None."""
    for resources in list(_RT.resources):
        resources.clear()
    sys.last_exc = sys.last_value = sys.last_traceback = None
    PangoCairo.FontMap.set_default(PangoCairo.FontMap.new())
    gc.collect()


@functools.lru_cache(maxsize=128)
def ink_box(path: str, mtime: float = 0.0) -> tuple[float, float, float, float]:
    """(x0, y0, x1, y1): where a mark's visible ink sits in its own square, as fractions of it. Measured once per file
    (`mtime` keys a changed file), so every mark is sized by what you see, not by the padding its author left around it."""
    n = 96
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, n, n)
    vp = Rsvg.Rectangle()
    vp.x, vp.y, vp.width, vp.height = 0, 0, n, n
    Rsvg.Handle.new_from_file(path).render_document(cairo.Context(surf), vp)
    surf.flush()
    data, stride = surf.get_data(), surf.get_stride()
    xs, ys = [], []
    for y in range(n):
        row = data[y * stride:y * stride + n * 4]
        hit = [x for x in range(n) if row[x * 4 + 3] > 24]
        if hit:
            xs += (hit[0], hit[-1])
            ys.append(y)
    if not xs:
        return 0.0, 0.0, 1.0, 1.0
    return min(xs) / n, min(ys) / n, (max(xs) + 1) / n, (max(ys) + 1) / n


def ink_fit(box: tuple[float, float, float, float]) -> tuple[float, float, float]:
    """(scale, cx, cy) for a mark whose ink is `box`: the scale that makes its longer side fill the square (never smaller, at
    most INK_GROW_MAX; a very wide mark reaches WIDE_REACH across), and the ink's centre, which is put on the square's centre."""
    x0, y0, x1, y1 = box
    w, h = max(1e-3, x1 - x0), max(1e-3, y1 - y0)
    k = 1.0 / max(w, h)
    if w >= 1.6 * h:
        k = max(k, WIDE_REACH / w)
    return max(1.0, min(INK_GROW_MAX, k)), (x0 + x1) / 2, (y0 + y1) / 2

UI_FONT = "Inter, SF Pro Text, Cantarell, sans-serif"
MONO_FONT = "JetBrains Mono, SF Mono, monospace"


def rgb(c: int, a: float = 1.0) -> tuple[float, float, float, float]:
    return ((c >> 16 & 255) / 255, (c >> 8 & 255) / 255, (c & 255) / 255, a)


# A fourth-power superellipse. Reach farther along the edge to retain the
# visual radius. Two cubics per quadrant approximate x^4 + y^4 = 1 to
# within 0.00077 of the reach. The diagonal tangent has slope -1.
CORNER_REACH = 1.55
DIAGONAL = 2 ** -.25
EDGE_HANDLE = .4385


def rrect(cr, x, y, w, h, r, *, scale=1.0, inset=0.0):
    """Device coordinates. Pass a positive inset for a rim, negative for a gap
    ring. Measure the transition from the parent so the centres stay put."""
    half = min(h, w) * .5
    r = min(r, half)
    cr.new_sub_path()
    if r >= half or r + inset < TILE_R * scale - 1e-6:
        cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
        cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
        cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
        cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    else:
        a = min(half, (r + inset) * CORNER_REACH - inset)
        b = a * (1 - EDGE_HANDLE)
        d = a * (1 - DIAGONAL)
        far = 2 * d  # both controls on the edge: zero curvature at the join
        u, v = x + w, y + h
        cr.move_to(u - a, y)
        cr.curve_to(u - b, y, u - far, y, u - d, y + d)
        cr.curve_to(u, y + far, u, y + b, u, y + a)
        cr.line_to(u, v - a)
        cr.curve_to(u, v - b, u, v - far, u - d, v - d)
        cr.curve_to(u - far, v, u - b, v, u - a, v)
        cr.line_to(x + a, v)
        cr.curve_to(x + b, v, x + far, v, x + d, v - d)
        cr.curve_to(x, v - far, x, v - b, x, v - a)
        cr.line_to(x, y + a)
        cr.curve_to(x, y + b, x, y + far, x + d, y + d)
        cr.curve_to(x + far, y, x + b, y, x + a, y)
    cr.close_path()


TILE_CACHE_LIMIT = 64       # about 3 KB each at 1.33x


def _linear_mark(handle, vp, px, ground, mark):
    """Area-sample the SVG mask, then mix the two flat colours in linear light.

    At half size each bilinear sample is the mean of four coverage samples.
    For constant ink and ground, averaging coverage before mixing is exact.
    The rounded clip and rim still belong to the destination tile.
    """
    mask = cairo.ImageSurface(cairo.FORMAT_A8, 2 * px, 2 * px)
    cr = cairo.Context(mask)
    cr.scale(2, 2)
    handle.render_document(cr, vp)
    tile = cairo.ImageSurface(cairo.FORMAT_ARGB32, px, px)
    cr = cairo.Context(tile)
    cr.scale(.5, .5)
    cr.set_source_surface(mask)
    cr.get_source().set_filter(cairo.FILTER_BILINEAR)
    cr.paint()
    tile.flush()
    data = tile.get_data()
    # Native ARGB32, including on big-endian hosts.
    alpha = 3 if sys.byteorder == "little" else 0
    coverage = bytes(data[alpha::4])

    def srgb(value):
        s = 12.92 * value if value <= .0031308 else 1.055 * value ** (1 / 2.4) - .055
        return round(255 * s)

    for i in range(3):
        ink, bg = (th._lin((c >> (8 * i)) & 255) for c in (mark, ground))
        ramp = bytes(srgb(bg + (ink - bg) * a / 255) for a in range(256))
        data[i if alpha else 3 - i::4] = coverage.translate(ramp)
    data[alpha::4] = b"\xff" * len(coverage)
    tile.mark_dirty()
    return tile


class Resources:
    """Bounded, window-owned Pango/SVG/tile caches. No context or timer survives the window."""
    def __init__(self, limit=256):
        self.limit = max(1, limit)
        self.layout_context = None
        self.layouts, self.fonts, self.icons, self.tiles = OrderedDict(), OrderedDict(), OrderedDict(), OrderedDict()
        _RT.resources.add(self)

    def clear(self) -> None:
        for cache in (self.layouts, self.fonts, self.icons, self.tiles):
            cache.clear()

    def get(self, cache, key, create, limit=None):
        if key not in cache:
            cache[key] = create()
            if len(cache) > (limit or self.limit):
                cache.popitem(last=False)
        cache.move_to_end(key)
        return cache[key]


class Painter:
    def __init__(self, cr, scale: float, pal: th.Palette, resources=None):
        self.cr, self.s, self.p = cr, scale, pal
        self.dark = th.luminance(pal.bg) < 0.4
        self.resources = resources or Resources()
        # The same window paints into fresh image surfaces. Reuse Pango's
        # layout and its measured box while the drawing context is equivalent.
        target = cr.get_target()
        context = (tuple(cr.get_matrix()), target.get_device_scale(), target.get_font_options(), cr.get_font_options())
        if context != self.resources.layout_context:
            self.resources.layouts.clear()
            self.resources.layout_context = context

    # text ------------------------------------------------------------------------------------------------------------
    def measured(self, text, size, weight=REGULAR, family=UI_FONT, width=None, tnum=False, track=0.0, mid=False):
        w = int(weight)
        key = (text, size, w, family, width, tnum, track, mid, self.s)
        return self.resources.get(self.resources.layouts, key,
                                  lambda: self._layout(text, size, w, family, width, tnum, track, mid))

    def layout(self, text, size, weight=REGULAR, family=UI_FONT, width=None, tnum=False, track=0.0, mid=False):
        return self.measured(text, size, weight, family, width, tnum, track, mid)[0]

    def size(self, line) -> tuple[int, int]:
        """A line's width and height, device pixels."""
        logical = line.get_pixel_extents()[1]
        return logical.width, logical.height

    def show(self, line, x, y, color, alpha=1.0, fade=None):
        """Draw a line with its top left corner at (x, y), device pixels. `fade`: (from, to), where its colour runs out."""
        rgba = rgb(color, alpha)
        if fade is None:
            self.cr.set_source_rgba(*rgba)
        else:
            grad = cairo.LinearGradient(fade[0], 0, fade[1], 0)
            grad.add_color_stop_rgba(0, *rgba)
            grad.add_color_stop_rgba(1, *rgba[:3], 0.0)
            self.cr.set_source(grad)
        self.cr.move_to(x, y)
        PangoCairo.show_layout(self.cr, line)
        self.cr.new_path()

    def edges(self, text, size, *, family=MONO_FONT) -> list[float]:
        """Device-pixel x offset for each character boundary 0..len(text)."""
        lo, _ = self.measured(text, size, family=family)
        out, offset = [], 0
        for c in text + " ":
            out.append(lo.get_cursor_pos(offset)[0].x / Pango.SCALE)
            offset += len(c.encode())
        return out

    def _layout(self, text, size, weight, family, width, tnum, track, mid=False):
        lo = PangoCairo.create_layout(self.cr)
        def font():
            fd = Pango.FontDescription.from_string(family)
            fd.set_weight(Pango.Weight(weight))
            fd.set_absolute_size(size * self.s * Pango.SCALE)
            return fd
        fd = self.resources.get(self.resources.fonts, (family, weight, size, self.s), font)
        lo.set_font_description(fd)
        attrs = Pango.AttrList()
        if tnum:
            attrs.insert(Pango.attr_font_features_new("tnum"))
        if track:
            attrs.insert(Pango.attr_letter_spacing_new(int(track * self.s * Pango.SCALE)))
        lo.set_attributes(attrs)
        lo.set_text(text, -1)
        if width is not None:
            lo.set_width(int(max(1, width) * self.s * Pango.SCALE))
            lo.set_ellipsize(Pango.EllipsizeMode.MIDDLE if mid else Pango.EllipsizeMode.END)   # middle: a branch keeps its end
        return lo, lo.get_pixel_extents()[1]

    def text(self, x, cy, text, size, color, alpha=1.0, **kw):
        """Draw text vertically centred on cy (logical px); returns its logical width."""
        lo, logical = self.measured(text, size, **kw)
        self.show(lo, x * self.s, cy * self.s - logical.height / 2, color, alpha)
        return logical.width / self.s

    def text_w(self, text, size, **kw):
        _, logical = self.measured(text, size, **kw)
        return logical.width / self.s

    # surfaces --------------------------------------------------------------------------------------------------------
    def veil(self, level: float) -> tuple[int, float]:
        """A lighter surface on a dark bar (white at `level`), a slightly darker one on a light bar."""
        return (0xFFFFFF, level) if self.dark else (0x000000, level * 0.75)

    def fill_rrect(self, x, y, w, h, r, color, alpha=1.0, *, inset=0.0):
        s = self.s
        rrect(self.cr, x * s, y * s, w * s, h * s, r * s, scale=s, inset=inset * s)
        self.cr.set_source_rgba(*rgb(color, alpha))
        self.cr.fill()

    def stroke_rrect(self, x, y, w, h, r, color, alpha=1.0, width=1.5, *, inset=0.0):
        s = self.s
        rrect(self.cr, x * s, y * s, w * s, h * s, r * s, scale=s, inset=inset * s)
        self.cr.set_source_rgba(*rgb(color, alpha))
        self.cr.set_line_width(width * s)
        self.cr.stroke()

    def icon(self, name, x, y, size, color, alpha=1.0):
        path = os.path.join(ICONS, f"{name}.svg")
        if not os.path.exists(path):
            return False
        s, cr = self.s, self.cr
        try:
            st = os.stat(path)
            ver = (st.st_mtime_ns, st.st_size)
        except OSError:
            ver = (0, 0)
        handle = self.resources.get(self.resources.icons, (path, ver), lambda: Rsvg.Handle.new_from_file(path))
        try:
            k, cx, cy = ink_fit(ink_box(path, ver))
        except Exception:
            k, cx, cy = 1.0, 0.5, 0.5
        full = size * k
        vp = Rsvg.Rectangle()
        vp.x, vp.y, vp.width, vp.height = (x + size / 2 - cx * full) * s, (y + size / 2 - cy * full) * s, full * s, full * s
        # A group takes the whole clip by default. Keep each small header
        # mask local even when drawing into a full-height sidebar atlas.
        cr.save()
        cr.rectangle(math.floor(vp.x) - 1, math.floor(vp.y) - 1, math.ceil(vp.width) + 3, math.ceil(vp.height) + 3)
        cr.clip()
        cr.push_group()
        handle.render_document(cr, vp)
        mask = cr.pop_group()
        cr.restore()
        cr.set_source_rgba(*rgb(color, alpha))
        cr.mask(mask)
        return True

    def dot(self, cx, cy, r, color, alpha=1.0, ring=False):
        s, cr = self.s, self.cr
        cr.new_path()        # Pango leaves a current point behind; arc() would join a line from it
        cr.arc(cx * s, cy * s, r * s, 0, 2 * math.pi)
        cr.set_source_rgba(*rgb(color, alpha))
        if ring:
            cr.set_line_width(1.3 * s)
            cr.stroke()
        else:
            cr.fill()

    # rounded brand tiles ---------------------------------------------------------------------------------------------
    def _tile_surface(self, name: str, size: float = TILE_SIZE, sheet: bool = False):
        """Render a rounded brand tile once per (logo, device-px size, theme) and cache it in self.resources.tiles.
        `sheet`: only its colour and edge, for a tile that another one covers."""
        spec = logos.spec_for(name)
        px = max(1, int(round(size * self.s)))
        key = (spec.key, px, self.dark, sheet)

        def build():
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, px, px)
            cr = cairo.Context(surf)
            k = px / size
            # All app sizes scale from the same tile, including the 18 px top bar.
            tile_scale = px / TILE_SIZE
            r = TILE_R * tile_scale
            ground = logos.ground_for(spec, self.dark)
            cr.save()
            rrect(cr, 0, 0, px, px, r, scale=tile_scale)
            cr.clip()
            cr.set_source_rgba(*rgb(ground, 1.0))
            cr.paint()
            if sheet:
                pass
            elif spec.key == "shell" or not spec.svg:
                # Drawn shell prompt (matches brand3/icons/index.html viewBox 0 0 14 14)
                w = spec.scale * px
                ox = (px - w) / 2
                u = w / 14.0
                cr.new_path()
                cr.move_to(ox + 3.0 * u, ox + 4.0 * u)
                cr.line_to(ox + 6.0 * u, ox + 7.0 * u)
                cr.line_to(ox + 3.0 * u, ox + 10.0 * u)
                cr.move_to(ox + 7.5 * u, ox + 10.5 * u)
                cr.line_to(ox + 11.5 * u, ox + 10.5 * u)
                cr.set_source_rgba(*rgb(spec.mark if spec.mark is not None else logos.SHELL_MARK, 1.0))
                cr.set_line_width(1.6 * u)
                cr.set_line_cap(cairo.LINE_CAP_ROUND)
                cr.set_line_join(cairo.LINE_JOIN_ROUND)
                cr.stroke()
            else:
                try:
                    st = os.stat(spec.svg)
                    ver = (st.st_mtime_ns, st.st_size)
                except OSError:
                    ver = (0, 0)
                handle = Rsvg.Handle.new_from_file(spec.svg)      # the finished tile is cached, so the file is not kept
                vp = Rsvg.Rectangle()
                if spec.full_bleed:
                    vp.x, vp.y, vp.width, vp.height = 0.0, 0.0, float(px), float(px)
                elif spec.svg.startswith(ICONS + os.sep):
                    try:
                        fit_k, cx, cy = ink_fit(ink_box(spec.svg, ver))
                    except Exception:
                        fit_k, cx, cy = 1.0, 0.5, 0.5
                    box = spec.scale * px
                    full = box * fit_k
                    vp.x, vp.y = px / 2 - cx * full, px / 2 - cy * full
                    vp.width, vp.height = full, full
                else:
                    w = spec.scale * px
                    vp.x, vp.y, vp.width, vp.height = (px - w) / 2, (px - w) / 2, w, w
                if spec.mark is not None:
                    cr.set_source_surface(_linear_mark(handle, vp, px, ground, spec.mark))
                    cr.paint()
                else:
                    handle.render_document(cr, vp)
            cr.restore()
            # Inset half-point rim
            rim_w = TILE_RIM * k
            rrect(cr, rim_w / 2, rim_w / 2, px - rim_w, px - rim_w, max(0.0, r - rim_w / 2), scale=tile_scale, inset=rim_w / 2)
            if self.dark:
                cr.set_source_rgba(1.0, 1.0, 1.0, TILE_RIM_DARK)
            else:
                cr.set_source_rgba(0.0, 0.0, 0.0, SHEET_RIM_LIGHT if sheet else TILE_RIM_LIGHT)
            cr.set_line_width(rim_w)
            cr.stroke()
            surf.flush()
            return surf

        return self.resources.get(self.resources.tiles, key, build, TILE_CACHE_LIMIT)

    def tile(self, x: float, y: float, name: str, size: float = TILE_SIZE, sheet: bool = False) -> None:
        """Stamp a cached rounded brand tile at logical (x, y)."""
        surf = self._tile_surface(name, size, sheet)
        self.cr.set_source_surface(surf, round(x * self.s), round(y * self.s))
        self.cr.paint()

    def tile_stack(self, x: float, y: float, names, row_bg: int, *, size: float = TILE_SIZE, step: float = STACK_STEP,
                   ring: float = STACK_RING, limit: int = STACK_MAX, alpha: float = 1.0) -> tuple[float, int]:
        """Draw the front tile over plain sheets in the other tiles' colours, a `row_bg` gap between. Returns (logical width, count)."""
        items = tuple(names[:max(1, limit)]) if names else ("",)
        n = len(items)
        s = self.s
        px = max(1, round(size * s))
        gap = ring * s
        r_ring = TILE_R * (px / TILE_SIZE) + gap
        for i in range(n - 1, -1, -1):
            tx = x + i * step
            if i < n - 1:
                self.cr.save()
                if alpha < 1.0:
                    self.cr.set_operator(cairo.OPERATOR_SOURCE)
                rrect(self.cr, round(tx * s) - gap, round(y * s) - gap, px + 2 * gap, px + 2 * gap,
                      r_ring, scale=px / TILE_SIZE, inset=-gap)
                self.cr.set_source_rgba(*rgb(row_bg, alpha))
                self.cr.fill()
                self.cr.restore()
            self.tile(tx, y, items[i], size, sheet=i > 0)
        return size + (n - 1) * step, n


if not _RT.hooked:
    # A card, or any other process that draws, ends in Python's own exit unless it left earlier. kitty itself is earlier still:
    # kittymux_pxbar.hook_exit.
    _RT.hooked = True
    atexit.register(release)
