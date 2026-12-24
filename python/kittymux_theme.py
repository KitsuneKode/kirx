# kittymux theme tokens — every UI colour derives from the live kitty theme.
#
# Pure Python, plain 0xRRGGBB ints, NO kitty imports: importable from the tab
# bar (inside kitty), the sidebar kitten (separate process) and unit tests.
# Tag colours with kitty's as_rgb() ONLY at the draw call site.

import colorsys
import functools
import hashlib
import os
import re
from dataclasses import dataclass


def blend(fg: int, bg: int, w: float) -> int:
    """Mix fg over bg with weight w for fg (0 → bg, 1 → fg)."""
    w = max(0.0, min(1.0, w))
    out = 0
    for shift in (16, 8, 0):
        f, b = (fg >> shift) & 0xFF, (bg >> shift) & 0xFF
        out |= int(round(f * w + b * (1 - w))) << shift
    return out


# Tailwind-style tone scale: a shade is the base darkened toward black (500 = the base itself; 950 is nearly black) or, below 500,
# lightened toward white. Derived from the live theme's own colours, so every theme gets a matching pair, never a fixed grey.
_SHADE_TOWARD = {50: (0xFFFFFF, 0.90), 100: (0xFFFFFF, 0.80), 200: (0xFFFFFF, 0.62), 300: (0xFFFFFF, 0.40), 400: (0xFFFFFF, 0.20),
                 500: (0, 0.0), 600: (0, 0.20), 700: (0, 0.40), 800: (0, 0.60), 900: (0, 0.75), 950: (0, 0.88)}


def shade(base: int, level: int) -> int:
    """`base` at Tailwind tone `level` (50…950): 700 is a firm mid-dark, 950 close to black."""
    target, w = _SHADE_TOWARD.get(level, (0, 0.0))
    return blend(target, base, w)


def dim(rgb: int, factor: float = 0.55) -> int:
    r, g, b = (rgb >> 16) & 0xFF, (rgb >> 8) & 0xFF, rgb & 0xFF
    return (int(r * factor) << 16) | (int(g * factor) << 8) | int(b * factor)


def _lin(c: int) -> float:
    s = c / 255.0
    return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4


def raised(p: Palette) -> int:
    """The surface of something that floats over a pane: a little lighter than it on a dark theme, white on a light one."""
    return blend(p.fg, p.bg, 0.065) if luminance(p.bg) < 0.4 else 0xFFFFFF


def luminance(rgb: int) -> float:
    r, g, b = (rgb >> 16) & 0xFF, (rgb >> 8) & 0xFF, rgb & 0xFF
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(a: int, b: int) -> float:
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


FAINT_MIN, MUTED_MIN = 3.6, 4.6     # the text tiers' floors on the theme's own background (WCAG: 3:1 for large/tertiary, 4.5:1 body)


def tier(fg: int, bg: int, weight: float, minimum: float) -> int:
    """A text tier: fg mixed over bg at `weight`, raised toward fg (the theme's own hue) until it reaches `minimum` on bg."""
    w = weight
    while w < 1.0 and contrast(blend(fg, bg, w), bg) < minimum:
        w = round(w + 0.01, 2)
    return blend(fg, bg, min(w, 1.0))


def ensure_contrast(fg: int, bg: int, minimum: float = 3.0) -> int:
    """Nudge fg away from bg (toward white on dark, black on light) until the
    WCAG contrast ratio reaches `minimum`. Unchanged if already sufficient."""
    if contrast(fg, bg) >= minimum:
        return fg
    target = 0xFFFFFF if luminance(bg) < 0.5 else 0x000000
    other = 0x000000 if target == 0xFFFFFF else 0xFFFFFF       # a mid-tone background (a solid accent block) may only be reachable the other way
    for end in (target, other):
        for step in range(1, 21):
            cand = blend(end, fg, step * 0.05)
            if contrast(cand, bg) >= minimum:
                return cand
    return target if contrast(target, bg) >= contrast(other, bg) else other


HUE_SLOTS = 24                 # 15° apart before the state hues are kept clear

# A project colour is a TINT, not a second accent: the state colours (needs-you, running, done) stay the loudest thing in the bar.
_TINT_SAT = (0.30, 0.45)       # HLS saturation band (the accent's own, scaled down, clamped into it)
_TINT_LIGHT_ON_DARK = (0.58, 0.70)    # on a dark bar: between the muted and the bright text
_TINT_LIGHT_ON_LIGHT = (0.30, 0.42)   # on a light bar: mid-dark; the contrast nudge settles the rest


def hue_slot(name: str) -> int:
    """Which of HUE_SLOTS hues a project name gets. SHA-1, not hash(): Python salts str hashes per process,
    and a project must keep its colour across restarts and between the bar and the sheet."""
    return int.from_bytes(hashlib.sha1(name.encode("utf-8", "replace")).digest()[:4], "big") % HUE_SLOTS


AVOID_GAP = 24 / 360           # a project hue stays this far (as a fraction of the colour wheel) from every colour in `avoid`
_MIN_FREE_SLOTS = 8            # …unless that would leave fewer than this many hues: then only the first two `avoid` colours count


def _hls(rgb: int) -> tuple[float, float, float]:
    return colorsys.rgb_to_hls(((rgb >> 16) & 0xFF) / 255, ((rgb >> 8) & 0xFF) / 255, (rgb & 0xFF) / 255)


def _hue_gap(a: float, b: float) -> float:
    d = abs(a - b) % 1.0
    return min(d, 1.0 - d)


@functools.lru_cache(maxsize=512)
def project_hue(name: str, accent: int, bg: int, minimum: float = 4.5, avoid: tuple = ()) -> int:
    """A colour for a project: the theme's own accent with its hue turned by the project's slot, so every theme
    gets a matching family (never a fixed palette). Saturation and lightness follow the accent but are held to a
    calm tint band (_TINT_*), then it is nudged until it reads on `bg` at the given WCAG ratio — a hue is a second
    cue next to the project's name, never the only one. On a theme with no lightness room it degrades toward
    the text colour rather than failing.

    `avoid` lists colours a project must not be mistaken for — the caller passes the state colours
    (waiting, alert, working, done): a folder glyph must not read as "needs you" or "running". Slots whose hue
    falls within AVOID_GAP of one of them (grey ones have no hue and are ignored) are skipped; the project's
    slot then indexes into the slots that are left."""
    h0, light, sat = _hls(accent)
    taken = [_hls(c)[0] for c in avoid if _hls(c)[2] >= 0.15]
    free = list(range(HUE_SLOTS))
    for kept in (taken, taken[:2]):
        free = [s for s in range(HUE_SLOTS) if all(_hue_gap((h0 + s / HUE_SLOTS) % 1.0, t) >= AVOID_GAP for t in kept)]
        if len(free) >= _MIN_FREE_SLOTS:
            break
    else:
        free = free or list(range(HUE_SLOTS))
    h = (h0 + free[hue_slot(name) % len(free)] / HUE_SLOTS) % 1.0
    lo, hi = _TINT_LIGHT_ON_DARK if luminance(bg) < 0.4 else _TINT_LIGHT_ON_LIGHT
    r2, g2, b2 = colorsys.hls_to_rgb(h, min(hi, max(lo, light)), min(_TINT_SAT[1], max(_TINT_SAT[0], sat * 0.55)))
    candidate = (round(r2 * 255) << 16) | (round(g2 * 255) << 8) | round(b2 * 255)
    return ensure_contrast(candidate, bg, minimum)


@dataclass(frozen=True)
class Palette:
    bg: int
    fg: int
    text: int
    muted: int
    faint: int
    bar: int          # sidebar background (a step off the pane background)
    line: int         # separators between sidebar and panes
    surface: int      # hover / subtle fill
    surface_hi: int   # selected / active row fill
    accent: int
    working: int
    waiting: int      # needs the user
    done: int         # finished / unread output
    alert: int
    info: int
    border: int = 0   # the divider between sidebar and panes: kitty's own pane-border colour, so it reads as a split
    sep_700: int = 0  # the divider is two hairlines: this one (tone 700 of the theme's mid-grey) at the bar's inner edge…
    sep_950: int = 0  # …and this one (tone 950, nearly black) right next to it, towards the panes
    card: int = 0       # a card on the bar: one step off it (lighter on a dark theme, whiter on a light one)
    card_hi: int = 0    # a hovered / selected card
    track: int = 0      # the empty part of a gauge or toggle
    on_accent: int = 0  # text on a filled accent (an active tab, a primary button)


def _parse_hex(value: str) -> int | None:
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", value.strip())
    return int(m.group(1), 16) if m else None


def parse_kitty_colors(text: str) -> dict[str, int]:
    """Parse `kitty @ get-colors` output (`name #rrggbb` per line)."""
    out: dict[str, int] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        val = _parse_hex(parts[1])
        if val is not None:
            out[parts[0]] = val
    return out


def _surfaces(fg: int, bg: int, accent: int) -> dict[str, int]:
    """The card layers. A dark theme steps up toward the foreground; a light one lifts cards toward white and lets the
    track sit below the bar, so a card always reads as raised and a gauge always reads as a groove."""
    if luminance(bg) < 0.4:
        card, card_hi, track = blend(fg, bg, 0.10), blend(fg, bg, 0.16), blend(fg, bg, 0.22)
    else:
        card, card_hi, track = blend(0xFFFFFF, bg, 0.65), blend(fg, bg, 0.02), blend(fg, bg, 0.17)
    on_accent = max((bg, fg, 0x111111, 0xF5F5F5), key=lambda c: contrast(c, accent))
    return {"card": card, "card_hi": card_hi, "track": track, "on_accent": on_accent}


# kitty's compiled default for active_border_color, present even when a theme never set a border
# and even when borders are not drawn. It is not a theme accent.
_STOCK_BORDER = 0x00FF00
_STOCK_BELL = 0xFF5A00


def _accent_of(c: dict[str, int], fg: int) -> int:
    override = _parse_hex(os.environ.get("KITTYMUX_ACCENT", ""))
    if override is not None:
        return override
    border = c.get("active_border_color")
    if border is None and c.get("bell_border_color") != _STOCK_BELL:
        border = c.get("bell_border_color")        # the drawn panes switch kitty's own outline off and pass its colour on here (kittymux_layout.gated_conf)
    if isinstance(border, int) and border != _STOCK_BORDER:
        return border
    return c.get("color4", c.get("color12", fg))


def from_colors(c: dict[str, int]) -> Palette:
    """Build the palette from kitty colours: keys `background`, `foreground`,
    optional `active_border_color`, `inactive_border_color`, `color1`..`color15`. Never raises."""
    fg = c.get("foreground", 0xDDDDDD)
    bg = c.get("background", 0x000000)

    def ansi(n: int, fallback: int) -> int:
        return ensure_contrast(c.get(f"color{n}", fallback), bg, 3.0)

    accent = _accent_of(c, fg)
    return Palette(
        bg=bg, fg=fg, text=fg,
        muted=tier(fg, bg, 0.62, MUTED_MIN),
        faint=tier(fg, bg, 0.40, FAINT_MIN),
        bar=blend(0x000000, bg, 0.22) if 0.004 < luminance(bg) < 0.4 else blend(fg, bg, 0.05),     # the sidebar lies a step behind the panes
        line=blend(fg, bg, 0.24),
        surface=blend(fg, bg, 0.07),
        surface_hi=blend(fg, bg, 0.15),
        accent=ensure_contrast(accent, bg, 3.0),
        # one accent, and it means "needs you"; work goes on quietly, a finished run is plain text, only a failure is red
        working=tier(fg, bg, 0.62, MUTED_MIN),
        waiting=ensure_contrast(accent, bg, 3.0),
        done=fg,
        alert=ansi(9, fg),
        info=tier(fg, bg, 0.62, MUTED_MIN),
        border=ensure_contrast(c.get("inactive_border_color", blend(fg, bg, 0.24)), bg, 1.5),
        sep_700=shade(blend(fg, bg, 0.5), 700),
        sep_950=shade(blend(fg, bg, 0.5), 950),
        **_surfaces(fg, bg, ensure_contrast(accent, bg, 3.0)),
    )


def colors_from_options(o, background: int, as_int) -> dict[str, int]:
    """The colour dict `from_colors` wants, read from kitty's live options object `o` (inside kitty: no subprocess). `background` is the bar's
    own background (kitty's tab_bar_background or background); `as_int` turns kitty's Color into 0xRRGGBB. Never raises."""
    try:
        colors = {"background": background, "foreground": as_int(o.foreground)}
        abc = o.active_border_color
        if abc is not None:
            colors["active_border_color"] = as_int(abc)
        if o.bell_border_color is not None:
            colors["bell_border_color"] = as_int(o.bell_border_color)
        ibc = o.inactive_border_color
        if ibc is not None:
            colors["inactive_border_color"] = as_int(ibc)
        for n in range(1, 16):
            colors[f"color{n}"] = int(o.color_table[n]) & 0xFFFFFF
        return colors
    except Exception:
        return {}


def _hex(c: int) -> str:
    return f"#{c & 0xFFFFFF:06x}"


def fzf_args(p: Palette) -> list[str]:
    """fzf `--color` args (one per list item) matching the palette."""
    pairs = (
        ("bg", p.bg), ("bg+", p.surface_hi), ("fg", p.muted), ("fg+", p.text),
        ("hl", p.accent), ("hl+", p.accent), ("info", p.faint), ("prompt", p.info),
        ("pointer", p.accent), ("marker", p.done), ("spinner", p.waiting),
        ("header", p.faint), ("border", p.line), ("label", p.info),
        ("preview-bg", p.bar), ("preview-border", p.line),
    )
    return [f"--color={name}:{_hex(value)}" for name, value in pairs]


def palette_from_kitty(to: str | None = None) -> Palette:
    """Palette from the running kitty (`kitty @ get-colors`). `to` defaults to
    $KITTY_LISTEN_ON; on any failure returns the kitty-default palette (never raises)."""
    import subprocess
    target = to or os.environ.get("KITTY_LISTEN_ON")
    cmd = ["kitty", "@"] + (["--to", target] if target else []) + ["get-colors"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=1.5)
        colors = parse_kitty_colors(out.stdout) if out.returncode == 0 else {}
    except Exception:
        colors = {}
    return from_colors(colors)


def shell_vars(p: Palette) -> str:
    """`NAME=hex` assignments (no #) for shell overlays: eval "$(… --shell)"."""
    pairs = (("C_BORDER", p.line), ("C_PATH", p.accent), ("C_BR", p.done), ("C_SEP", p.faint),
             ("C_DIR", p.info), ("C_DIM", p.faint), ("C_TXT", p.text), ("C_OK", p.done),
             ("C_WARN", p.waiting), ("C_BAD", p.alert))
    return "; ".join(f"{name}={value & 0xFFFFFF:06x}" for name, value in pairs)


def main(argv: list[str]) -> int:
    """`kitty @ get-colors | kittymux_theme.py --fzf|--shell` (colours on stdin)."""
    import sys
    if "--fzf" in argv or "--shell" in argv:
        palette = from_colors(parse_kitty_colors(sys.stdin.read()))
        print("\n".join(fzf_args(palette)) if "--fzf" in argv else shell_vars(palette))
        return 0
    print("usage: kittymux_theme.py --fzf|--shell  (reads `kitty @ get-colors` on stdin)", file=sys.stderr)
    return 2


if __name__ == "__main__":
    import sys
    raise SystemExit(main(sys.argv[1:]))
