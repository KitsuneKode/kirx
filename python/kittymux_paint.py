"""What the pictures are painted with: text, marks and shapes at any scale, in the theme's colours. The sidebar (kittymux_barpx) and the
card (kittymux_cardpx) share it, so they are one system. No kitty imports.

Sizes, colours and rules are all here. Two modules know how to put ink on a surface, and only this one imports them: kittymux_paintcairo
(Cairo, Pango, librsvg) and kittymux_paintrust (kirX's own library, for a kitty whose Python has none of those). A caller uses `Surface`,
`Coverage`, `Canvas` and the constants below, never a name of theirs. Importing this fails when neither works; then kirX draws text."""
from __future__ import annotations

import atexit
import contextlib
import functools
import gc
import math
import os
import sys
import types
import weakref
from collections import OrderedDict

import kittymux_logos as logos
import kittymux_switches
import kittymux_theme as th


def _cairo():
    import kittymux_paintcairo
    return kittymux_paintcairo


def _rust():
    import kittymux_paintrust
    return kittymux_paintrust


def _choose(want: str):
    """(the painter, why it is not the first choice). `auto` uses Rust when its library is built, else Cairo, else text.
    `rust` may fall back to Cairo; `cairo` takes nothing, so it stays the way back (or shows text without Cairo)."""
    missing = []
    for find in {"auto": (_rust, _cairo), "rust": (_rust, _cairo), "cairo": (_cairo,)}[want]:
        try:
            return find(), "; ".join(missing)
        except (ImportError, ValueError) as e:           # ValueError: gi without Pango's or librsvg's description
            missing.append(str(e))
    raise ImportError("; ".join(missing))


GONE = False               # kittymux_reload: this module says it must not stay in use
try:
    _back, WHY = _choose(kittymux_switches.painter()[0])
except ImportError:
    # A library that is broken for a moment leaves the picture that is there. Cairo asked for by name, where it is not, is a choice of text.
    GONE = kittymux_switches.painter()[0] == "cairo"
    raise
PAINTER = _back.NAME
Surface, Coverage, Canvas = _back.surface, _back.coverage, _back.canvas
SOURCE, ROUND_CAP, ROUND_JOIN = _back.SOURCE, _back.ROUND_CAP, _back.ROUND_JOIN      # set_operator, set_line_cap, set_line_join
REGULAR, MEDIUM, SEMIBOLD = 400, 500, 600
Error = _back.Error        # the painter could not draw it: show text

ICONS = logos.ICONS_DIR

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
    if "gi.repository.PangoCairo" in sys.modules:       # also when Rust draws now: a kitty that was switched over still has Cairo's fonts
        with contextlib.suppress(ImportError):          # Pango alone: nothing was drawn with it
            _cairo().release()
    gc.collect()


@functools.lru_cache(maxsize=128)
def ink_box(path: str) -> tuple[float, float, float, float]:
    """The bounds of visible ink as fractions of the mark’s square, measured once per build."""
    n = 96
    surf = Surface(n, n)
    _back.draw_mark(Canvas(surf), _back.mark(path), 0, 0, n, n)
    surf.flush()
    data, stride = bytes(surf.get_data()), surf.get_stride()
    x0, y0, x1, y1 = n, n, -1, -1
    for y in range(n):
        alpha = data[y * stride + 3:y * stride + n * 4:4]
        if max(alpha) <= 24:
            continue
        if y < y0:
            y0 = y
        y1 = y
        for x, v in enumerate(alpha):
            if v > 24:
                if x < x0:
                    x0 = x
                break
        for x in range(n - 1, x1, -1):
            if alpha[x] > 24:
                x1 = x
                break
    if x1 < 0:
        return 0.0, 0.0, 1.0, 1.0
    return x0 / n, y0 / n, (x1 + 1) / n, (y1 + 1) / n


def ink_fit(box: tuple[float, float, float, float]) -> tuple[float, float, float]:
    """(scale, cx, cy) for a mark whose ink is `box`: the scale that makes its longer side fill the square (never smaller, at
    most INK_GROW_MAX; a very wide mark reaches WIDE_REACH across), and the ink's centre, which is put on the square's centre."""
    x0, y0, x1, y1 = box
    w, h = max(1e-3, x1 - x0), max(1e-3, y1 - y0)
    k = 1.0 / max(w, h)
    if w >= 1.6 * h:
        k = max(k, WIDE_REACH / w)
    return max(1.0, min(INK_GROW_MAX, k)), (x0 + x1) / 2, (y0 + y1) / 2

UI_FONT = "SF Pro Text, Inter, Cantarell, sans-serif"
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


def _linear_mark(handle, frame, px, ground, mark):
    """Area-sample the SVG mask, then mix the two flat colours in linear light.

    For constant ink and ground, averaging coverage before mixing is exact.
    The rounded clip and rim still belong to the destination tile.
    """
    coverage = _back.mark_cover(handle, *frame, px)
    tile = Surface(px, px)
    data = tile.get_data()
    # Native ARGB32, including on big-endian hosts.
    alpha = 3 if sys.byteorder == "little" else 0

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
    """Bounded, window-owned text/SVG/tile caches. No context or timer survives the window."""
    def __init__(self, limit=256):
        self.limit = max(1, limit)
        self.layouts, self.icons, self.tiles = OrderedDict(), OrderedDict(), OrderedDict()
        _RT.resources.add(self)

    def clear(self) -> None:
        for cache in (self.layouts, self.icons, self.tiles):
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

    # text ------------------------------------------------------------------------------------------------------------
    def layout(self, text, size, weight=REGULAR, family=UI_FONT, width=None, tnum=False, mid=False, plain=False):
        """A line of text, set once and kept. `mid`: cut in the middle, so that a branch keeps its end. `plain`: a command someone is asked to
        allow. Every character shows, as itself and in the order it runs: no -> or != as one sign, nothing hidden, nothing that turns the line around."""
        if plain and not (text.isascii() and text.isprintable()):
            from kittymux_requests import in_order, visible
            text = in_order(visible(text))
        key = (text, size, weight, family, width, tnum, mid, plain, self.s)
        return self.resources.get(self.resources.layouts, key, lambda: _back.line(
            self.cr, text, size * self.s, weight, family, None if width is None else max(1, width) * self.s, tnum, mid, plain))

    def size(self, line) -> tuple[float, int]:
        """A line's width and height, device pixels."""
        return _back.size(self.cr, line)

    def show(self, line, x, y, color, alpha=1.0, fade=None):
        """Draw a line with its top left corner at (x, y), device pixels. `fade`: (from, to), where its colour runs out."""
        _back.show(self.cr, line, x, y, rgb(color, alpha), fade)

    def text(self, x, cy, text, size, color, alpha=1.0, **kw):
        """Draw text vertically centred on cy (logical px); returns its logical width."""
        lo = self.layout(text, size, **kw)
        w, h = self.size(lo)
        self.show(lo, x * self.s, cy * self.s - h / 2, color, alpha)
        return w / self.s

    def whole(self, x, cy, text, size, color, room, **kw):
        """`text`, smaller when `room` is too narrow for it: what someone is asked to allow is never cut. The boxes of letters no font has do
        not shrink like letters, so it measures again, and refuses the picture when it still does not fit: whoever asked shows text."""
        for _ in range(4):
            w = self.text_w(text, size, plain=True, **kw)
            if w <= room:
                return self.text(x, cy, text, size, color, plain=True, **kw)
            size *= 0.98 * max(1, room) / w
        raise Error("a command that does not fit its card")

    def text_w(self, text, size, **kw):
        return self.size(self.layout(text, size, **kw))[0] / self.s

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
        try:
            handle = self.resources.get(self.resources.icons, path, lambda: _back.mark(path))
            k, cx, cy = ink_fit(ink_box(path))
        except (OSError, ValueError, Error):
            return False
        s = self.s
        full = size * k
        _back.draw_mark(self.cr, handle, (x + size / 2 - cx * full) * s, (y + size / 2 - cy * full) * s, full * s, full * s, rgb(color, alpha))
        return True

    def dot(self, cx, cy, r, color, alpha=1.0, ring=False):
        s, cr = self.s, self.cr
        cr.new_path()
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
            surf = Surface(px, px)
            cr = Canvas(surf)
            k = px / size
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
                cr.set_line_cap(ROUND_CAP)
                cr.set_line_join(ROUND_JOIN)
                cr.stroke()
            else:
                try:
                    handle = _back.mark(spec.svg)
                    if spec.svg.startswith(ICONS + os.sep):
                        fit_k, cx, cy = ink_fit(ink_box(spec.svg))
                except (OSError, ValueError, Error):
                    return self._tile_surface("shell", size)
                if spec.full_bleed:
                    frame = 0.0, 0.0, float(px), float(px)
                elif spec.svg.startswith(ICONS + os.sep):
                    box = spec.scale * px
                    full = box * fit_k
                    frame = px / 2 - cx * full, px / 2 - cy * full, full, full
                else:
                    w = spec.scale * px
                    frame = (px - w) / 2, (px - w) / 2, w, w
                if spec.mark is not None:
                    cr.set_source_surface(_linear_mark(handle, frame, px, ground, spec.mark))
                    cr.paint()
                else:
                    _back.draw_mark(cr, handle, *frame)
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
                    self.cr.set_operator(SOURCE)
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
