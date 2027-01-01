"""kittymux_ui — styled span primitives for the text-mode card (pure: no kitty imports, unit-tested under system python).

A surface asks `Kit` for styled spans (`S`) and lines fitted to an exact cell width. Every colour comes from the live `Palette`
(kittymux_theme), so a theme change restyles every surface at once."""
from __future__ import annotations

import functools
from typing import Callable, NamedTuple

import kittymux_theme as T


class S(NamedTuple):
    """One styled run: `fg` / `bg` are 0xRRGGBB (None = leave to the renderer), flags are plain bools."""
    text: str
    fg: int | None = None
    bg: int | None = None
    bold: bool = False
    dim: bool = False


Line = list


def line_cells(line: Line, cells: Callable[[str], int] = len) -> int:
    return sum(cells(s.text) for s in line)


@functools.lru_cache(maxsize=2048)
def _ink(color: int, on: int, minimum: float) -> int:
    return T.ensure_contrast(color, on, minimum)


def fit(text: str, width: int, cells: Callable[[str], int] = len) -> str:
    """`text` cut to `width` cells with a trailing … (cells: the renderer's width function)."""
    if width <= 0:
        return ""
    if cells(text) <= width:
        return text
    out, used = "", 0
    for ch in text:
        w = cells(ch)
        if used + w > width - 1:
            break
        out += ch
        used += w
    return out + "…"


class Kit:
    """The span primitives, bound to one palette and one width function (`cells`: the renderer's wcswidth)."""

    def __init__(self, p: T.Palette, cells: Callable[[str], int] = len, rounded: bool = True):
        self.p, self.cells, self.rounded = p, cells, rounded

    def tone(self, name: str) -> int:
        p = self.p
        return {"calm": p.done, "ok": p.ok or p.done, "work": p.working, "warm": p.waiting, "hot": p.alert, "accent": p.accent, "text": p.text, "muted": p.muted,
                "faint": p.faint}.get(name, p.muted)

    def ink(self, color: int, on: int, minimum: float = 4.5) -> int:
        """`color` nudged until it reads on `on` (text is held to 4.5:1 wherever it sits)."""
        return _ink(color, on, minimum)

    def spread(self, left: list, right: list, width: int, bg: int) -> list:
        """`left` at the left edge, `right` at the right one; the right side gives way first when they meet."""
        lw, rw = line_cells(left, self.cells), line_cells(right, self.cells)
        if lw + rw + 1 > width:
            right, rw = [], 0
        return self.fit_line(left + [S(" " * max(0, width - lw - rw), None, bg)] + right, width, bg)

    def blank(self, width: int, bg: int) -> Line:
        return [S(" " * width, None, bg)] if width > 0 else []

    def fit_line(self, spans: Line, width: int, bg: int) -> Line:
        """Exactly `width` cells: the line that does not fit is cut with an ellipsis, the line that is short is padded with `bg`."""
        if width <= 0:
            return []
        out, used = [], 0
        for s in spans:
            room = width - used
            if room <= 0:
                break
            w = self.cells(s.text)
            if w <= room:
                out.append(s)
                used += w
            else:
                out.append(s._replace(text=fit(s.text, room, self.cells)))
                used = width
                break
        if used < width:
            out.append(S(" " * (width - used), None, bg))
        return out
