"""The drawing under kittymux_paint with Cairo, Pango and librsvg, where kitty's Python has them. kittymux_paintrust has the same names.
Nothing outside kittymux_paint imports either."""
from __future__ import annotations

import functools
import importlib
import sys
import types

import kittymux_logos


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

NAME = "cairo"
SOURCE, ROUND_CAP, ROUND_JOIN = cairo.OPERATOR_SOURCE, cairo.LINE_CAP_ROUND, cairo.LINE_JOIN_ROUND
Error = cairo.Error
canvas = cairo.Context


def surface(w: int, h: int):
    return cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)


def coverage(w: int, h: int):
    """One byte a pixel: how much ink there is, in no colour."""
    return cairo.ImageSurface(cairo.FORMAT_A8, w, h)


# ── text ─────────────────────────────────────────────────────────────────────
@functools.lru_cache(maxsize=64)
def _font(family: str, weight: int, px: float):
    fd = Pango.FontDescription.from_string(family)
    fd.set_weight(Pango.Weight(weight))
    fd.set_absolute_size(px * Pango.SCALE)
    return fd


def line(cr, text: str, px: float, weight: int, family: str, width: float | None, tnum: bool, mid: bool, plain: bool = False):
    """One line of text, set: `px` and `width` in device pixels. Longer than `width` it ends in "…", or has it in the middle.
    `plain`: every character by itself, no two drawn as one sign."""
    lo = PangoCairo.create_layout(cr)
    lo.set_font_description(_font(family, weight, px))
    attrs = Pango.AttrList()
    if tnum:
        attrs.insert(Pango.attr_font_features_new("tnum"))
    if plain:
        attrs.insert(Pango.attr_font_features_new("calt=0, liga=0, clig=0"))
    lo.set_attributes(attrs)
    lo.set_text(text, -1)
    if width is not None:
        lo.set_width(int(width * Pango.SCALE))
        lo.set_ellipsize(Pango.EllipsizeMode.MIDDLE if mid else Pango.EllipsizeMode.END)
    return lo


def size(cr, lo) -> tuple[float, int]:
    """Its width and height in device pixels (exact width avoids 1 px ceil cliffs on right-aligned labels)."""
    PangoCairo.update_layout(cr, lo)
    exact = lo.get_extents()[1]
    logical = lo.get_pixel_extents()[1]
    return exact.width / Pango.SCALE, logical.height


def show(cr, lo, x: float, y: float, rgba, fade: tuple[float, float] | None = None) -> None:
    """Draw it with its top left corner at (x, y), device pixels. `fade`: where the colour starts to run out, and where it has."""
    if fade is None:
        cr.set_source_rgba(*rgba)
    else:
        grad = cairo.LinearGradient(fade[0], 0, fade[1], 0)
        grad.add_color_stop_rgba(0, *rgba)
        grad.add_color_stop_rgba(1, *rgba[:3], 0.0)
        cr.set_source(grad)
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, lo)
    cr.new_path()        # Pango leaves a current point behind; arc() would join a line from it


# ── marks ────────────────────────────────────────────────────────────────────
def mark(path: str):
    return Rsvg.Handle.new_from_data(kittymux_logos.mark_data(path))


def draw_mark(cr, handle, x, y, w, h, rgba=None) -> None:
    """Fit an SVG into a box, in its own colours or as a shape in one."""
    vp = Rsvg.Rectangle()
    vp.x, vp.y, vp.width, vp.height = x, y, w, h
    if rgba is None:
        handle.render_document(cr, vp)
        return
    # A group takes the whole clip by default. Keep each small header
    # mask local even when drawing into a full-height sidebar atlas.
    cr.save()
    cr.rectangle(x // 1 - 1, y // 1 - 1, -(-w // 1) + 3, -(-h // 1) + 3)
    cr.clip()
    cr.push_group()
    handle.render_document(cr, vp)
    shape = cr.pop_group()
    cr.restore()
    cr.set_source_rgba(*rgba)
    cr.mask(shape)


def mark_cover(handle, x, y, w, h, side: int) -> bytes:
    """Its coverage of a square `side` pixels wide, each pixel the mean of four samples."""
    fine = cairo.ImageSurface(cairo.FORMAT_A8, 2 * side, 2 * side)
    cr = cairo.Context(fine)
    cr.scale(2, 2)
    draw_mark(cr, handle, x, y, w, h)
    small = cairo.ImageSurface(cairo.FORMAT_ARGB32, side, side)
    cr = cairo.Context(small)
    cr.scale(.5, .5)
    cr.set_source_surface(fine)
    cr.get_source().set_filter(cairo.FILTER_BILINEAR)
    cr.paint()
    small.flush()
    # Native ARGB32, including on big-endian hosts.
    return bytes(small.get_data()[3 if sys.byteorder == "little" else 0::4])


def release() -> None:
    """Let go of the fonts. kitty resets cairo on its way out (cairo_debug_reset_static_data), and cairo aborts when one is still held:
    Pango's shared font map kept those of every picture. It is replaced with an empty one, because gi takes no None."""
    _font.cache_clear()
    PangoCairo.FontMap.set_default(PangoCairo.FontMap.new())
