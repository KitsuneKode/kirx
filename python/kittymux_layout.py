#!/usr/bin/env python3
# kittymux layout — per-kitty-instance tab bar layout you can switch on the fly.
#
# Kitty options belong to a *process*, so the unit here is one kitty instance (all of
# its OS windows share it). The layout — edge, mode, width — lives in
# $KITTYMUX_STATE/layout-<kitty pid>.json and is applied by kitty itself through
#
#     geninclude /path/to/kittymux_layout.py        (last include in kitty.conf)
#
# which kitty runs on every (re)load and whose stdout it treats as config. That is what
# makes the choice survive `reload config` — no more "override lost on next reload".
# New instances start from layout-default.json (`kittymux layout default`), else BUILTIN.
#
# Pure Python, no kitty imports: unit-tested under system python3.

import json
import os
import re
import sys
import tempfile
from dataclasses import asdict, dataclass

EDGES = ("left", "right", "bottom", "top")
MODES = ("full", "compact", "hidden")
WIDTH_MIN, WIDTH_MAX, WIDTH_STEP = 8, 60, 2      # tab_title_max_length; bar cols = value + 8
COMPACT_WIDTH = 1                                # → a 9-column rail
DEFAULT_WIDTH = 20                               # → 28 columns (kitty's own default)


@dataclass(frozen=True)
class Layout:
    edge: str = "left"
    mode: str = "full"
    width: int = DEFAULT_WIDTH

    def normalized(self) -> "Layout":
        edge = self.edge if self.edge in EDGES else "left"
        mode = self.mode if self.mode in MODES else "full"
        try:
            width = int(self.width)
        except (TypeError, ValueError):
            width = DEFAULT_WIDTH
        return Layout(edge, mode, max(WIDTH_MIN, min(WIDTH_MAX, width)))


BUILTIN = Layout("left", "full", DEFAULT_WIDTH)

PRESETS: dict[str, tuple[Layout, str]] = {
    "sidebar":       (Layout("left", "full"),                "vertical list: title, branch, status"),
    "rail":          (Layout("left", "compact"),             "slim icon rail — logo, 4-char title, status"),
    "right-sidebar": (Layout("right", "full"),               "the sidebar on the right edge"),
    "bottom":        (Layout("bottom", "full"),              "classic horizontal bar at the bottom"),
    "top":           (Layout("top", "full"),                 "horizontal bar at the top"),
    "zen":           (Layout("left", "hidden"),              "hide the bar entirely (toggle back any time)"),
}


def is_vertical(layout: Layout) -> bool:
    return layout.edge in ("left", "right")


def render_conf(layout: Layout) -> str:
    """kitty config text for a layout (this is what geninclude prints)."""
    lay = layout.normalized()
    lines = [f"tab_bar_edge {lay.edge}"]
    if lay.mode == "hidden":
        lines.append("tab_bar_min_tabs 9999")                     # never enough tabs → bar hidden
    else:
        lines.append("tab_bar_min_tabs 2")
        if is_vertical(lay):
            lines.append("tab_title_max_length %d" % (COMPACT_WIDTH if lay.mode == "compact" else lay.width))
        else:
            lines.append("tab_title_max_length 0")
    return "\n".join(lines) + "\n"


# ── options that only exist in newer kitty ───────────────────────────────────
# A kitty that does not know an option reports a config error on every reload, and the kitty RUNNING
# on this machine may be older than the files on disk (a package update under a live session). So
# these lines are emitted only when the version of the kitty process asking says it understands them.
DETECT_URL_MIN = (0, 49, 2)          # detect_url_regex
PANE_TITLE_MIN = (0, 49, 2)          # window_title_template with `{custom}` (window_title_bar.py's draw_window_title) — verified on 0.49.2
# kitty's own default template with `{title}` swapped for `{custom or title}`: no hook file, a failing hook or the switch off leave `{custom}` empty,
# and the pane title bar must then show the usual title — never a blank bar
PANE_TITLE_TEMPLATE = '"{fmt.fg.red}{bell_symbol}{activity_symbol}{fmt.fg.window}{custom or title}"'
DIM_SHADER_MIN = (0, 49, 2)          # custom shaders learnt central_area / active_window_padding here (custom_shaders itself is 0.49.0)
DIM_FLAG = "dim-inactive"            # $KITTYMUX_STATE/dim-inactive present → in a split, the panes you are not in step back
CARDS_SHADER_MIN = (0, 49, 0)        # custom_shaders
CARDS_FLAG = "bar-cards"             # $KITTYMUX_STATE/bar-cards present → the bar's cards finished in pixels (assets/shaders)
GLASS_FLAG = "bar-cards-glass"       # $KITTYMUX_STATE/bar-cards-glass → the bar's own pixels go translucent (text stays opaque)
# the shipped pipeline, by absolute path (kitty resolves its shaders next to it); realpath: the config dir links here.
# when cards are on, the geninclude writes a copy into the state dir with this kitty's cell height and fill colours.
CARDS_PIPELINE = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "assets", "shaders", "kittymux-cards.pipeline")
PXBAR_PIPELINE = os.path.join(os.path.dirname(CARDS_PIPELINE), "kittymux-pxbar.pipeline")   # the pixel tab bar's hover (pxbar switch)
PXBAR_CARD_PIPELINE = os.path.join(os.path.dirname(CARDS_PIPELINE), "kittymux-pxbar-card.pipeline")   # the same, with the card beside the rail (pxcard)
PXBAR_COMPACT_PIPELINE = os.path.join(os.path.dirname(CARDS_PIPELINE), "kittymux-pxbar-compact.pipeline")   # compact density: hover & cross, hairline instead of card
# split focus (the dim switch): siblings step back, the pane you are in gets a rim on its shared edges; only while the OS window has
# focus, never with one pane. Replaces kitty's `inactive_text_alpha`, which also fades a lone pane and every pane of an unfocused window.
SPLITDIM_PIPELINE = os.path.join(os.path.dirname(CARDS_PIPELINE), "kittymux-splitdim.pipeline")
PANEFOCUS_SLANG = os.path.join(os.path.dirname(CARDS_PIPELINE), "kittymux-panefocus.slang")


def panefocus_pipeline_text(rgb: int) -> str:
    """Rex's active-pane outline in this highlight colour (gamma-encoded 0..1 floats, as the shader blends in that space)."""
    r, g, b = ((rgb >> 16) & 255) / 255, ((rgb >> 8) & 255) / 255, (rgb & 255) / 255
    return ("# kittymux panefocus, written by the geninclude with your highlight colour (active_border_color)\n"
            "startgroup\n    animation_step 0\n"
            f"    var float HL_R = {r:.4f}\n    var float HL_G = {g:.4f}\n    var float HL_B = {b:.4f}\n"
            "    shaders kittymux-panefocus\nendgroup\n")


def panefocus_pipeline(sdir: str, rgb: int) -> str | None:
    """Write the pipeline into `sdir`/shaders beside a link to the shipped slang (kitty finds a pipeline's shaders next to it);
    rewritten only when the text changes. None on any I/O failure: the panes then keep kitty's own square border."""
    try:
        dest = os.path.join(sdir, "shaders")
        os.makedirs(dest, mode=0o700, exist_ok=True)
        link = os.path.join(dest, "kittymux-panefocus.slang")
        if not (os.path.islink(link) and os.path.realpath(link) == os.path.realpath(PANEFOCUS_SLANG)):
            if os.path.lexists(link):
                os.unlink(link)
            os.symlink(PANEFOCUS_SLANG, link)
        path, text = os.path.join(dest, "kittymux-panefocus.pipeline"), panefocus_pipeline_text(rgb)
        try:
            old = open(path, encoding="utf-8").read()
        except OSError:
            old = None
        if old != text:
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(path + ".tmp", path)
        return path
    except OSError:
        return None

DENSITIES = ("comfortable", "compact")
DENSITY_DEFAULT = "comfortable"
DENSITY_ENV = "KITTYMUX_DENSITY"
DENSITY_FILE = "density"


# POSIX-ERE for `path/to/file.py:42[:7]`; kittymux_openref.DETECT_REGEX must stay identical (a unit test pins it —
# this file runs as a geninclude script and cannot import its neighbours)
DETECT_URL_REGEX = r"[[:alnum:]_./~-]+\.[[:alnum:]]+:[0-9]+(:[0-9]+)?"


def have_slangc(env=None) -> bool:
    """kitty compiles custom shaders with the slang compiler: $SLANGC if set, else the one kitty itself resolves (official
    bundles ship their own next to the executable; distro builds use `slangc` on PATH). Without it every reload logs a failure."""
    import shlex
    import shutil
    import subprocess
    env = os.environ if env is None else env
    argv: list = []
    try:
        if env.get("SLANGC"):
            argv = shlex.split(env["SLANGC"])
        else:
            try:
                from kitty.constants import slangc          # inside kitty's own interpreter
                argv = list(slangc())
            except Exception:                               # the CLI: ask kitty which one it would use
                out = subprocess.run(["kitty", "+runpy", "from kitty.constants import slangc; print(chr(10).join(slangc()))"],
                                     capture_output=True, text=True, timeout=8).stdout
                argv = out.split("\n")[:1] if out.strip() else []
    except (ValueError, OSError, subprocess.SubprocessError):
        return False
    if not argv:
        return False
    exe = argv[0]
    return (os.path.isfile(exe) and os.access(exe, os.X_OK)) if "/" in exe else shutil.which(exe) is not None


def _import_here(name: str):
    """Import a neighbour. This file is a geninclude: its directory is not on sys.path, and it must not raise."""
    import sys
    folder = os.path.dirname(os.path.realpath(__file__))
    if folder and folder not in sys.path:
        sys.path.insert(0, folder)
    return __import__(name)


def cards_cell_height() -> int:
    """The asking kitty's cell height in pixels, or 0 when this is not running inside kitty (the shader then guesses)."""
    try:
        from kitty.fast_data_types import get_boss, viewport_for_window
        boss = get_boss()
        for osw in list(getattr(boss, "os_window_map", {}) or {}):
            h = int(viewport_for_window(osw)[5])
            if h > 0:
                return h
    except Exception:
        return 0
    return 0


def cards_fills():
    """The eight OSC 9;4 fill colours, or None when kitty's palette cannot be read (the shader then rounds only the active card)."""
    try:
        from kitty.fast_data_types import get_options
        from kitty.rgb import color_as_int
        o = get_options()
        bg = None
        for cand in (getattr(o, "tab_bar_background", None), getattr(o, "background", None)):
            if cand is None:
                continue
            try:
                bg = color_as_int(cand)
            except Exception:
                continue
            if isinstance(bg, int):
                break
        if not isinstance(bg, int):
            return None
        theme = _import_here("kittymux_theme")
        colors = theme.colors_from_options(o, bg, color_as_int)
        if not colors:
            return None
        return _import_here("kittymux_cards").fill_rgbs(theme.from_colors(colors))
    except Exception:
        return None


def cards_pipeline(sdir: str) -> str:
    """Pipeline path for the custom_shaders line. A generated copy carries this kitty's cell height, glass flag and
    fill colours; any failure falls back to the shipped pipeline (hover still works, glass and the extra fills do not)."""
    try:
        glass = os.path.exists(os.path.join(sdir, GLASS_FLAG))
        return _import_here("kittymux_cards").install_pipeline(
            sdir, os.path.dirname(CARDS_PIPELINE), glass, cards_cell_height(), cards_fills())
    except Exception:
        return CARDS_PIPELINE


def _trail_on(sdir: str) -> bool:
    try:
        return bool(_import_here("kittymux_switches").enabled("trail", sdir))
    except Exception:
        return False


def _pxbar_on(sdir: str) -> bool:
    try:
        return bool(_import_here("kittymux_switches").enabled("pxbar", sdir))
    except Exception:
        return False


def _card_padding_on(sdir: str) -> bool:
    try:
        return bool(_import_here("kittymux_switches").enabled("card-padding", sdir))
    except Exception:
        return False


def resolve_density(sdir: str | None = None, env=None) -> tuple[str, str]:
    """Resolve UI density (`comfortable` or `compact`): env KITTYMUX_DENSITY > $KITTYMUX_STATE/density > default."""
    e = os.environ if env is None else env
    raw_env = (e.get(DENSITY_ENV) or "").strip().lower()
    if raw_env in DENSITIES:
        return raw_env, "env"
    d = state_dir() if sdir is None else sdir
    if d:
        try:
            with open(os.path.join(d, DENSITY_FILE), encoding="utf-8", errors="replace") as f:
                raw_file = f.read(64).strip().lower()
            if raw_file in DENSITIES:
                return raw_file, "file"
        except OSError:
            pass
    return DENSITY_DEFAULT, "default"


def density(sdir: str | None = None, env=None) -> str:
    """Return the active UI density (`comfortable` or `compact`)."""
    return resolve_density(sdir, env)[0]


def set_density(value: str, sdir: str | None = None) -> str:
    """Persist `value` (`comfortable` or `compact`) in `$KITTYMUX_STATE/density` cleanly."""
    val = (value or "").strip().lower()
    if val not in DENSITIES:
        raise ValueError(f"unknown density {value!r} (expected one of: {', '.join(DENSITIES)})")
    d = state_dir() if sdir is None else sdir
    os.makedirs(d, mode=0o700, exist_ok=True)
    path = os.path.join(d, DENSITY_FILE)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(val + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return val


def _pxbar_pipeline(sdir: str | None = None, dens: str | None = None) -> str:
    """The pxbar pipeline: compact uses no inset card; comfortable uses the card pipeline when pxcard is on, else rail frame."""
    d = dens if dens in DENSITIES else density(sdir)
    if d == "compact" and os.path.exists(PXBAR_COMPACT_PIPELINE):
        return PXBAR_COMPACT_PIPELINE
    try:
        card = bool(_import_here("kittymux_switches").enabled("pxcard", sdir))
    except Exception:
        card = False
    return PXBAR_CARD_PIPELINE if card and os.path.exists(PXBAR_CARD_PIPELINE) else PXBAR_PIPELINE


PXBAR_MIN_PADDING = (6.0, 8.0, 6.0, 8.0)      # pt (top, right, bottom, left): clears CARD_M + CARD_R and holds kitty's native divider (8 pt = 10.7 px >= EDGE_MIN_PAD_PX)
# The terminal card's gap is kitty's window MARGIN, not padding: a program may set its own padding (nvim plugins set it to 0 on
# start) and then its first row slid under the card's edge. 6 pt is at least kittymux-pxbar.slang CARD_M (5 logical px) at the
# largest picture scale (UI_SCALE_MAX 1.5): 5 × 1.5 px = 5.6 pt. No left margin: the card rests on the bar.
CARD_MARGIN_PT = (6.0, 6.0, 6.0, 0.0)
# Opt-in (`card-padding` switch / `preset rex`): Rex's tighter padding inside the card (3 pt down, 8 pt across). By default the
# user's own `window_padding_width` is preserved and only lifted to PXBAR_MIN_PADDING when smaller.
CARD_PADDING_PT = (3.0, 8.0, 3.0, 8.0)    # 8 pt = 10.7 px at 1x: room for kitty's native divider (EDGE_MIN_PAD_PX) on the bar's side

# Rex's "cursor shaders": when the cursor jumps (a new prompt, a split, an editor's motion) a short trail follows it. kitty
# 0.37 draws it natively; only jumps of 3+ cells trail, and it settles in about 0.1–0.35 s, so typing never smears.
CURSOR_TRAIL_MIN = (0, 37, 0)

# Rex's pane headers: a row above a pane with its mark and name ("Hide Pane Headers", "Always Show Pane Headers"). kitty draws
# them as window title bars (kittymux_panetitle fills them); dragging one moves the pane. In card mode they show once a tab is
# split, unless the state file says otherwise. Values: always | splits | never.
HEADER_MODES = ("always", "splits", "never")
HEADER_FILE = "pane-headers"
HEADER_MIN_WINDOWS = {"always": 1, "splits": 2, "never": 0}


def header_mode(sdir: str) -> str:
    try:
        with open(os.path.join(sdir, HEADER_FILE), encoding="utf-8") as f:
            v = f.read().strip()
        return v if v in HEADER_MODES else "splits"
    except OSError:
        return "splits"


def set_header_mode(mode: str, sdir: str) -> str:
    """Save a mode (`cycle` takes the next one); returns the mode now in force."""
    if mode == "cycle":
        mode = HEADER_MODES[(HEADER_MODES.index(header_mode(sdir)) + 1) % len(HEADER_MODES)]
    if mode not in HEADER_MODES:
        raise ValueError(mode)
    os.makedirs(sdir, mode=0o700, exist_ok=True)
    with open(os.path.join(sdir, HEADER_FILE), "w", encoding="utf-8") as f:
        f.write(mode + "\n")
    return mode
CURSOR_TRAIL_CONF = ("cursor_trail 3", "cursor_trail_decay 0.1 0.35", "cursor_trail_start_threshold 3")
_MAX_CONF_BYTES = 262_144                     # 256 KiB cap: never do unbounded reads on kitty's main thread
_MAX_GLOB_MATCHES = 64                        # a globinclude naming more files than this is not read (padding unknown)
_MAX_GLOB_ENTRIES = 4096                      # nor one that would examine more directory entries than this
_MAX_GLOB_DEPTH = 64                          # nor one whose ** would go deeper than this many folders


def _parse_pad_directive(text: str, directive: str, default: tuple[float, float, float, float],
                         allow_negative: bool = False) -> tuple[float, float, float, float]:
    pad = default
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        parts = line.split()
        if not parts or parts[0] != directive:
            continue
        vals = []
        for tok in parts[1:5]:
            try:
                v = float(tok)
                vals.append(v if allow_negative else max(0.0, v))
            except ValueError:
                vals = []
                break
        if len(vals) == 1:
            pad = (vals[0], vals[0], vals[0], vals[0])
        elif len(vals) == 2:
            pad = (vals[0], vals[1], vals[0], vals[1])
        elif len(vals) == 3:
            pad = (vals[0], vals[1], vals[2], vals[1])
        elif len(vals) == 4:
            pad = (vals[0], vals[1], vals[2], vals[3])
    return pad


def parse_padding(text: str) -> tuple[float, float, float, float]:
    """Parse the last `window_padding_width` directive in a kitty.conf snippet into (top, right, bottom, left) floats."""
    return _parse_pad_directive(text, "window_padding_width", (0.0, 0.0, 0.0, 0.0), allow_negative=False)


def parse_single_window_padding(text: str) -> tuple[float, float, float, float]:
    """Parse `single_window_padding_width` (negative inherits `window_padding_width` in kitty)."""
    return _parse_pad_directive(text, "single_window_padding_width", (-1.0, -1.0, -1.0, -1.0), allow_negative=True)


_MAX_INCLUDE_DEPTH = 8


class _TooBig(Exception):
    pass


def _bounded_glob(pattern: str) -> list[str]:
    """Files a globinclude names, sorted, matched one path segment at a time as kitty's Path.glob does (`*` within a name,
    `**` any depth including none, symlinked folders not followed); raises _TooBig past _MAX_GLOB_ENTRIES directory entries
    examined, _MAX_GLOB_DEPTH folders deep (never Python's recursion limit) or _MAX_GLOB_MATCHES files, so kitty's main thread never waits on a big folder."""
    import fnmatch
    import glob as _glob
    parts = []
    for p in pattern.split(os.sep):
        if p and not (p == "**" and parts and parts[-1] == "**"):
            parts.append(p)
    if len(parts) > _MAX_GLOB_DEPTH:
        raise _TooBig
    hits: list[str] = []
    examined = 0

    def entries(d: str) -> list:
        nonlocal examined
        out = []
        try:
            with os.scandir(d) as it:
                for e in it:
                    examined += 1
                    if examined > _MAX_GLOB_ENTRIES:
                        raise _TooBig
                    out.append(e)
        except OSError:
            return []
        return out

    def walk(base: str, i: int, depth: int = 0) -> None:
        if depth > _MAX_GLOB_DEPTH:
            raise _TooBig
        if i == len(parts):
            if os.path.isfile(base):
                hits.append(base)
                if len(hits) > _MAX_GLOB_MATCHES:
                    raise _TooBig
            return
        part = parts[i]
        if part == "**":
            walk(base, i + 1, depth)
            for e in entries(base):
                if e.is_dir(follow_symlinks=False):
                    walk(os.path.join(base, e.name), i, depth + 1)
            return
        if not _glob.has_magic(part):
            walk(os.path.join(base, part), i + 1, depth + 1)
            return
        for e in entries(base):
            if fnmatch.fnmatchcase(e.name, part):
                walk(os.path.join(base, e.name), i + 1, depth + 1)

    walk(os.sep if os.path.isabs(pattern) else os.curdir, 0)
    return sorted(set(hits))


def _read_conf_state(cfg_dir: str | None = None) -> tuple[str | None, bool]:
    """(text, complete): kitty.conf with its `include` and `globinclude` files spliced in where kitty reads them (a relative
    path against the directory of the file that names it, `**` as kitty's Path.glob, `~` and variables expanded; `geninclude`
    and `envinclude` are not run). (None, True) when kitty.conf is missing or unreadable; (None, False) when any file would take
    the whole past `_MAX_CONF_BYTES`, so the padding is unknown, not zero. A missing or unreadable included file is skipped, as kitty does."""
    cdir = cfg_dir or os.environ.get("KITTY_CONFIG_DIRECTORY") or os.path.expanduser("~/.config/kitty")
    seen: set[str] = set()
    used = 0

    def where(arg: str, base: str) -> str:
        p = os.path.expanduser(os.path.expandvars(arg))
        return p if os.path.isabs(p) else os.path.join(base, p)

    def read(path: str, depth: int) -> str:
        nonlocal used
        real = os.path.realpath(path)
        if real in seen or depth > _MAX_INCLUDE_DEPTH:
            return ""
        seen.add(real)
        budget = _MAX_CONF_BYTES - used
        if os.stat(path).st_size > budget:
            raise _TooBig
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read(budget + 1)
        used += len(text.encode("utf-8", errors="replace"))
        if used > _MAX_CONF_BYTES:
            raise _TooBig
        out = []
        for raw in text.splitlines(keepends=True):
            parts = raw.split("#", 1)[0].split(None, 1)
            if len(parts) == 2 and parts[0] in ("include", "globinclude"):
                arg = parts[1].strip()
                base = os.path.dirname(os.path.abspath(path))
                target = where(arg, base)
                for p in (_bounded_glob(target) if parts[0] == "globinclude" else [target]):
                    try:
                        out.append(read(p, depth + 1) + "\n")
                    except OSError:
                        pass
                continue
            out.append(raw)
        return "".join(out)

    try:
        return read(os.path.join(cdir, "kitty.conf"), 0), True
    except _TooBig:
        return None, False
    except OSError:
        return None, True


def _read_conf_bounded(cfg_dir: str | None = None) -> str | None:
    """kitty.conf with its includes (see _read_conf_state); None when it is missing, unreadable or too big to read whole."""
    return _read_conf_state(cfg_dir)[0]


def configured_padding(cfg_dir: str | None = None) -> tuple[float, float, float, float]:
    """Read the user's configured `window_padding_width` from kitty.conf (never raises)."""
    text = _read_conf_bounded(cfg_dir)
    return parse_padding(text) if text is not None else (0.0, 0.0, 0.0, 0.0)


SINGLE_INHERITS = -0.1          # kitty: a single_window_padding_width side at or below this inherits window_padding_width


def _pts(values) -> str:
    return " ".join(str(int(v)) if v == int(v) else f"{v:g}" for v in values)


def conf_value(text: str | None, key: str) -> str:
    """The last `key value` in kitty config text (kitty's rule: a later line wins), "" when it is not set."""
    out = ""
    for raw in (text or "").splitlines():
        parts = raw.strip().split(None, 1)                # kitty comments are whole lines; a colour itself starts with #
        if len(parts) == 2 and parts[0] == key:
            out = parts[1].split()[0]
    return out


def card_chrome_conf(background: str = "", foreground: str = "") -> list[str]:
    """Border and pane-header colours for card mode. Non-zero window_margin_width makes kitty draw every window's border
    (draw_minimal_borders gives way to it): inactive panes take the background's colour so they vanish instead of boxing
    each split in kitty's default gray; pane headers carry the pane's own background with quieter text on inactive panes."""
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", background or ""):
        return []
    fg = foreground if re.fullmatch(r"#[0-9a-fA-F]{6}", foreground or "") else "#c0c0c0"
    quiet = _mix(fg, background, 0.55)
    return [
        "inactive_border_color " + background,
        "window_title_bar_align left",
        "window_title_bar_active_background " + background,
        "window_title_bar_inactive_background " + background,
        "window_title_bar_active_foreground " + fg,
        "window_title_bar_inactive_foreground " + quiet,
    ]


def card_spacing_conf(background: str = "", foreground: str = "") -> list[str]:
    """kitty lines for a terminal drawn as a card with opt-in compact Rex padding (`card-padding` switch): the gap around the
    card is window margin (no program can take it away), the space inside it is the card's own compact padding, and inactive
    split borders take the background's colour."""
    out = ["window_margin_width " + _pts(CARD_MARGIN_PT), "single_window_margin_width -1",
           "window_padding_width " + _pts(CARD_PADDING_PT), "single_window_padding_width -1"]
    out.extend(card_chrome_conf(background, foreground))
    return out


def _mix(a: str, b: str, w: float) -> str:
    """`a` over `b` at weight `w`, as #rrggbb."""
    x, y = int(a[1:], 16), int(b[1:], 16)
    return "#" + "".join(f"{round(((x >> s) & 255) * w + ((y >> s) & 255) * (1 - w)):02x}" for s in (16, 8, 0))


def pxbar_padding_conf(existing: tuple[float, float, float, float] | None = None,
                       existing_single: tuple[float, float, float, float] | None = None) -> str:
    """Ensure the terminal pane has enough padding for pxbar's rounded card frame without shrinking larger user padding."""
    if existing is None or existing_single is None:
        text, complete = _read_conf_state()
        if not complete:
            return ""
        if existing is None:
            existing = parse_padding(text) if text is not None else (0.0, 0.0, 0.0, 0.0)
        if existing_single is None:
            existing_single = parse_single_window_padding(text) if text is not None else (-1.0, -1.0, -1.0, -1.0)
    fmt = lambda v: str(int(v)) if v == int(v) else f"{v:g}"
    out = []
    if not all(c >= m for c, m in zip(existing, PXBAR_MIN_PADDING)):
        merged = tuple(max(c, m) for c, m in zip(existing, PXBAR_MIN_PADDING))
        out.append("window_padding_width " + " ".join(fmt(v) for v in merged))
    # kitty uses a single_window_padding_width side when it is > -0.1 (window.py), else it inherits window_padding_width:
    # lift an explicit side below the minimum, keep the inheriting ones as they are (CodeRabbit on #49: -0.0625 is explicit)
    if any(SINGLE_INHERITS < c < m for c, m in zip(existing_single, PXBAR_MIN_PADDING)):
        merged_single = tuple(c if c <= SINGLE_INHERITS else max(c, m) for c, m in zip(existing_single, PXBAR_MIN_PADDING))
        out.append("single_window_padding_width " + " ".join(fmt(v) for v in merged_single))
    return "".join(line + "\n" for line in out)


def _read_theme_text(sdir: str) -> str:
    """Read kirX's persisted theme override (`$KITTYMUX_STATE/theme.conf`) bounded to `_MAX_CONF_BYTES`, else ''."""
    if not sdir:
        return ""
    path = os.path.join(sdir, "theme.conf")
    try:
        if os.stat(path).st_size > _MAX_CONF_BYTES:
            return ""
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(_MAX_CONF_BYTES)
    except OSError:
        return ""


def gated_conf(version: tuple, sdir: str, slangc: bool = False,
               existing_padding: tuple[float, float, float, float] | None = None,
               existing_single_padding: tuple[float, float, float, float] | None = None,
               dens: str | None = None) -> str:
    """Config lines for features the asking kitty supports. `version` is that kitty's (major, minor, patch);
    `slangc` says the shader compiler is installed (custom shaders cannot build without it)."""
    resolved = dens if dens in DENSITIES else density(sdir)
    lines = []
    if version >= DETECT_URL_MIN:
        lines.append(f"detect_url_regex {DETECT_URL_REGEX}")
    if version >= PANE_TITLE_MIN:
        lines.append(f"window_title_template {PANE_TITLE_TEMPLATE}")
    if version >= CURSOR_TRAIL_MIN and _trail_on(sdir):
        lines.extend(CURSOR_TRAIL_CONF)               # the trail switch: kitty's own cursor_trail, nothing runs while the cursor rests
    shaders = []                                     # ONE custom_shaders line: a second one would replace the first
    pxbar_shader = False
    conf_text: str | None = None
    conf_complete = True
    colour_text = ""
    if version >= DIM_SHADER_MIN and slangc and os.path.exists(os.path.join(sdir, DIM_FLAG)) and os.path.exists(SPLITDIM_PIPELINE):
        shaders.append(SPLITDIM_PIPELINE)             # first: the bar's card shader then sees the panes as they will look
    if version >= CARDS_SHADER_MIN and slangc and _pxbar_on(sdir) and os.path.exists(PXBAR_PIPELINE):
        if resolved == "comfortable":                       # Rex's rounded highlight on the pane you are in (kitty's square one goes)
            conf_text, conf_complete = _read_conf_state()
            theme_text = _read_theme_text(sdir)
            colour_text = (conf_text or "") + ("\n" + theme_text if theme_text else "")
            hl = conf_value(colour_text, "active_border_color")
            focus = panefocus_pipeline(sdir, int(hl[1:], 16)) if re.fullmatch(r"#[0-9a-fA-F]{6}", hl) else panefocus_pipeline(sdir, 0x6194FF)
            if focus:
                shaders.append(focus)
                lines.append("active_border_color none")
        shaders.append(_pxbar_pipeline(sdir, resolved))    # the pixel tab bar draws its own cards in comfortable density
        pxbar_shader = (resolved == "comfortable")         # compact density uses a 1px hairline divider, no inset card padding floor
    elif version >= CARDS_SHADER_MIN and slangc and os.path.exists(os.path.join(sdir, CARDS_FLAG)) and os.path.exists(CARDS_PIPELINE):
        shaders.append(cards_pipeline(sdir))
    if shaders:
        lines.append("custom_shaders " + " ".join(shaders))
    if pxbar_shader and version >= PANE_TITLE_MIN:
        lines.append(f"window_title_bar_min_windows {HEADER_MIN_WINDOWS[header_mode(sdir)]}")
    if pxbar_shader:
        bg, fg = conf_value(colour_text, "background"), conf_value(colour_text, "foreground")
        if _card_padding_on(sdir):
            lines.extend(card_spacing_conf(bg, fg))
        else:
            lines.append("window_margin_width " + _pts(CARD_MARGIN_PT))
            lines.append("single_window_margin_width -1")
            if (existing_padding is not None and existing_single_padding is not None) or conf_complete:
                ep = existing_padding if existing_padding is not None else (parse_padding(conf_text) if conf_text is not None else (0.0, 0.0, 0.0, 0.0))
                es = existing_single_padding if existing_single_padding is not None else (parse_single_window_padding(conf_text) if conf_text is not None else (-1.0, -1.0, -1.0, -1.0))
                for pad_line in pxbar_padding_conf(ep, es).splitlines():
                    if pad_line.strip():
                        lines.append(pad_line.strip())
            lines.extend(card_chrome_conf(bg, fg))
    return "".join(line + "\n" for line in lines)


# ── attention requests that would steal focus ────────────────────────────────
# A bell in an unfocused window makes kitty ask the window manager for attention (window_alert_on_bell, on Wayland an xdg-activation
# request). Compositors configured to honour such requests by FOCUSING the window — Hyprland's `misc:focus_on_activate` — turn every bell
# (an agent's own terminal bell, kittymux's "needs you" hint) into a forced focus change, switching workspace if need be. That is the
# worst possible notification UX, so when we can see the compositor would do it we switch the request off instead of triggering it.
def hypr_focus_on_activate(run=None, env=None) -> bool | None:
    """True/False for Hyprland's `misc:focus_on_activate`; None when this is not Hyprland or it cannot be read (then nothing is assumed)."""
    import subprocess
    env = os.environ if env is None else env
    if not env.get("HYPRLAND_INSTANCE_SIGNATURE"):
        return None
    try:
        out = (run or subprocess.run)(["hyprctl", "getoption", "misc:focus_on_activate", "-j"], capture_output=True, text=True, timeout=1.0)
        return bool(json.loads(out.stdout).get("int", 0))
    except Exception:
        return None


def attention_allowed(sdir: str, steals: bool | None, env=None) -> bool:
    """May kittymux ask the window manager for attention? Not when that would steal focus — unless the user insists
    (the `attention` switch: KITTYMUX_ATTENTION=1 or the file `attention-on` in the state dir)."""
    env = os.environ if env is None else env
    try:
        # this file is a geninclude (kitty runs it while it reads kitty.conf): its own directory is not on sys.path, and it must NEVER raise, or the whole config fails to load
        import sys
        here = globals().get("__file__")
        folder = os.path.dirname(os.path.realpath(here)) if here else ""
        if folder and folder not in sys.path:
            sys.path.insert(0, folder)
        import kittymux_switches
        if kittymux_switches.enabled("attention", sdir, env):
            return True
    except Exception:
        pass                                  # cannot read the switch: the safe answer below (a bell that would steal focus stays off)
    return not steals


def attention_conf(sdir: str, steals: bool | None) -> str:
    """kitty config that stops kitty's own bell→attention request when the compositor would answer it by taking focus."""
    if attention_allowed(sdir, steals):
        return ""
    return ("# kittymux: your compositor focuses windows that ask for attention (Hyprland misc:focus_on_activate), so a bell would steal focus\n"
            "window_alert_on_bell no\n")


def kitty_version() -> tuple:
    """(major, minor, patch) of the kitty asking for config; (0, 0, 0) when it cannot be told (nothing gated is emitted)."""
    forced = os.environ.get("KITTYMUX_KITTY_VERSION")
    if forced:
        try:
            return tuple(int(x) for x in forced.split(".")[:3])
        except ValueError:
            return (0, 0, 0)
    try:
        from kitty.constants import version        # only importable inside kitty's own interpreter
        return tuple(version)
    except Exception:
        return (0, 0, 0)


# ── transitions ──────────────────────────────────────────────────────────────
def cycle(value: str, options: tuple, step: int = 1) -> str:
    i = options.index(value) if value in options else 0
    return options[(i + step) % len(options)]


def next_mode(layout: Layout) -> Layout:
    lay = layout.normalized()
    return Layout(lay.edge, cycle(lay.mode, MODES), lay.width)


def next_edge(layout: Layout) -> Layout:
    lay = layout.normalized()
    edge = cycle(lay.edge, ("left", "bottom", "top", "right"))
    return Layout(edge, lay.mode, lay.width)


def adjust_width(layout: Layout, delta: int) -> Layout:
    lay = layout.normalized()
    # resizing implies you want to see the bar: leave compact/hidden for the full sidebar
    mode = "full" if lay.mode != "full" else lay.mode
    return Layout(lay.edge, mode, max(WIDTH_MIN, min(WIDTH_MAX, lay.width + delta))).normalized()


def preset(name: str) -> Layout | None:
    hit = PRESETS.get(name)
    return hit[0] if hit else None


def apply_command(layout: Layout, cmd: str, arg: str = "") -> Layout:
    """Pure state transition for `kittymux layout <cmd> [arg]`. Raises ValueError with a
    human message on bad input."""
    lay = layout.normalized()
    if cmd == "mode":
        if arg in ("", "cycle"):
            return next_mode(lay)
        if arg in MODES:
            return Layout(lay.edge, arg, lay.width)
        raise ValueError(f"mode must be one of {', '.join(MODES)} or cycle")
    if cmd == "edge":
        if arg in ("", "cycle"):
            return next_edge(lay)
        if arg in EDGES:
            return Layout(arg, lay.mode, lay.width)
        raise ValueError(f"edge must be one of {', '.join(EDGES)} or cycle")
    if cmd == "width":
        if arg[:1] in ("+", "-") and arg[1:].isdigit():
            return adjust_width(lay, int(arg))
        if arg.isdigit():
            return Layout(lay.edge, "full", int(arg)).normalized()
        raise ValueError("width takes +N, -N or a number")
    if cmd == "preset":
        hit = preset(arg)
        if hit is None:
            raise ValueError(f"unknown preset '{arg}' — choose from {', '.join(PRESETS)}")
        return hit
    raise ValueError(f"unknown layout command '{cmd}'")


def describe(layout: Layout) -> str:
    lay = layout.normalized()
    if lay.mode == "hidden":
        return f"bar hidden ({lay.edge} when shown)"
    if lay.mode == "compact":
        return f"{lay.edge} rail"
    return f"{lay.edge} bar" + (f", width {lay.width}" if is_vertical(lay) else "")


# ── drag-to-resize maths (used by kittymux_barsize) ───────────────────────────
BAR_PADDING_COLS = 8          # measured: a vertical bar is tab_title_max_length + 8 columns wide
MAX_WINDOW_FRACTION = 1 / 3   # kitty itself caps a vertical bar at a third of the window (measured: 43 of 130 cols)


def max_width_for(window_cols: int) -> int:
    """Largest tab_title_max_length whose bar fits kitty's one-third-of-the-window cap (and the hard cap)."""
    if window_cols <= 0:
        return WIDTH_MAX
    return max(WIDTH_MIN, min(WIDTH_MAX, int(window_cols * MAX_WINDOW_FRACTION) - BAR_PADDING_COLS))


def width_from_pointer(x_px: float, cell_w: float, window_px: float, edge: str) -> int:
    """tab_title_max_length for a vertical bar whose inner edge is dragged to pixel `x_px`
    (measured from the window's left edge). Clamped: never below WIDTH_MIN, never above
    the hard cap or a third of the window."""
    if cell_w <= 0:
        return DEFAULT_WIDTH
    cols = (window_px - x_px) / cell_w if edge == "right" else x_px / cell_w
    window_cols = int(window_px // cell_w)
    n = int(round(cols)) - BAR_PADDING_COLS
    return max(WIDTH_MIN, min(max_width_for(window_cols), n))


COMPACT_MAX_COLS = 12       # a vertical bar at most this wide is the slim rail (one-line rows)
TOGGLE_CELLS = 5            # the collapse/expand button: its hit area starts this many cells from the bar's inner edge
HEADER_ROWS = 2             # the header is two rows tall (a ~44 px target, like a touch button) when the bar is tall enough
HEADER_MIN_LINES = 8
DIVIDER_CELLS = 1.0         # the visible divider is the seam between the bar's last two columns: this many cells inside its inner edge
GRAB_CELLS = 1.0            # resize hit area: this many cells EITHER side of the divider = exactly the two divider columns (~30 px at a 15 px
                            # cell, like a comfortable touch target), centred on the lines you see, never reaching into the tab content
GRAB_MIN_PX = 12.0          # …and never thinner than this each side, so a small font still has a usable target


def header_rows(bar_lines: int, max_title_lines: int, compact: bool = False) -> int:
    """Rows of the first tab's header: two when the bar is tall enough AND kitty lets a tab be tall enough.
    kitty caps every tab's height at `tab_title_max_lines`; a tab that draws more spills into the blank
    spacer row (no gap, no divider), so the header must fit inside the cap: header + title + subtitle."""
    needed = 3 if compact else 4
    return HEADER_ROWS if bar_lines >= HEADER_MIN_LINES and max_title_lines >= needed else 1


def toggle_collapsed(layout: Layout) -> Layout:
    """The sidebar's collapse button: full → slim rail, rail or hidden → full (width kept)."""
    lay = layout.normalized()
    return Layout(lay.edge, "compact" if lay.mode == "full" else "full", lay.width)


def in_toggle_zone(x_px: float, y_px: float, left: float, right: float, top: float,
                   cell_w: float, cell_h: float, compact: bool, rows: int = HEADER_ROWS, slop: float = 0.0) -> bool:
    """Pointer on the collapse/expand button: the header (`rows` rows) of a vertical bar, the last
    TOGGLE_CELLS cells (the whole width on the slim rail). It stops short of the inner edge so the
    resize grab zone keeps working there. `slop` grows the zone (px) on every side but that edge:
    used for the release, so a press that wobbled a little still counts."""
    if not (top - slop <= y_px < top + rows * cell_h + slop):
        return False
    start = (left if compact else right - TOGGLE_CELLS * cell_w) - slop
    return start <= x_px < right - (DIVIDER_CELLS + GRAB_CELLS) * cell_w      # stops where the divider's hit area starts


NATIVE_EDGE_MIN = (0, 49, 2)   # the kitty whose border internals (Border tuple, border_type edges, Boss.drag_resize_*) this was verified against
EDGE_MIN_PAD_PX = 10        # the native divider lives in the pane's side padding: with less than this there is no room (cell divider is used)
EDGE_HIT_MIN_PX = 12        # kitty's own border hit area is ~tolerance wide; ours is a comfortable strip


def edge_geometry(side: str, region_left: float, region_right: float, cell_w: float, pad_px: float):
    """Where the natively drawn divider and its hit strip go, in pixels, for a vertical bar on `side` ("left"/"right").
    `region_left`/`region_right` bound the pane area (kitty's "central" region, which starts where the bar ends); `pad_px` is the
    panes' padding on the bar's side. Returns {"lines": [(x0, x1, tone), …], "hit": (x0, x1)} — tone 700 is the line at the bar,
    950 the one beside it — or None when the padding cannot hold it. Everything sits inside the padding, so it never covers text."""
    if side not in ("left", "right") or pad_px < EDGE_MIN_PAD_PX or cell_w <= 0:
        return None
    line = int(max(3, min(round(cell_w / 4), pad_px // 3)))
    hit_w = int(min(pad_px, max(EDGE_HIT_MIN_PX, 2 * line + 6)))
    if side == "left":
        x = int(region_left)
        return {"lines": [(x, x + line, 700), (x + line, x + 2 * line, 950)], "hit": (x, x + hit_w)}
    r = int(region_right)
    return {"lines": [(r - line, r, 700), (r - 2 * line, r - line, 950)], "hit": (r - hit_w, r)}


def in_grab_zone(x_px: float, bar_edge_px: float, cell_w: float, zone_cells: float = GRAB_CELLS, native: bool = False) -> bool:
    """Pointer on the divider (or within the hit slop around it): centred on the visible lines, which sit DIVIDER_CELLS inside the
    bar's inner edge. (The old zone was centred on the edge itself, so most of it was the part of the divider you do not see.)"""
    centre = bar_edge_px - (0.0 if native else DIVIDER_CELLS) * cell_w      # native: the lines are on the pane side, the bar-side zone hugs the edge
    return abs(x_px - centre) <= max(GRAB_MIN_PX, cell_w * zone_cells)


# ── vertical-bar hit testing (used by kittymux_barsize) ───────────────────────
def drag_target(extents, dragged_id: int, target_id: int, row: float) -> int:
    """Which tab counts as "under the pointer" while `dragged_id` is being dragged. kitty swaps the dragged
    tab with whatever tab is under the pointer the moment it touches ANY of its rows; with tabs of different
    heights each swap shifts the layout under the pointer and the order cascades. So a tab only counts once
    the pointer has passed its MIDPOINT in the direction of travel; before that the dragged tab itself does
    (kitty then does nothing). `extents` is [(tab_id, first_row, last_row)] in the current order; `row` is the
    pointer's row as a float (rows span [first, last + 1))."""
    if not target_id or target_id <= 0 or target_id == dragged_id:
        return target_id
    order = [e[0] for e in extents]
    if dragged_id not in order or target_id not in order:
        return target_id
    first, last = next((a, b) for t, a, b in extents if t == target_id)
    mid = (first + last + 1) / 2
    below = order.index(target_id) > order.index(dragged_id)
    passed = row >= mid if below else row < mid
    return target_id if passed else dragged_id



def snap_tab_id(extents, row: int) -> int:
    """Tab id for a pointer on `row` of a vertical bar, forgiving the blank spacer lines kitty puts
    between tabs. `extents` is [(tab_id, first_row, last_row)] top to bottom.

    Kitty's own lookup only knows a tab's own rows. A pointer on a spacer row is "no tab", and while
    dragging a tab that case falls through to "swap with the LAST tab" — so a third of the positions
    in a two-line-per-tab bar threw the dragged tab to the end of the list. A row between two tabs
    belongs to the nearer one (a tie goes to the lower tab); rows above the first or below the last
    tab, and synthetic entries (id <= 0, e.g. the "+" button), stay "no tab"."""
    real = [(t, a, b) for (t, a, b) in extents if t > 0]
    if not real:
        return 0
    for t, a, b in real:
        if a <= row <= b:
            return t
    if row < real[0][1] or row > real[-1][2]:
        return 0
    for prev, nxt in zip(real, real[1:]):
        if prev[2] < row < nxt[1]:
            return prev[0] if row - prev[2] < nxt[1] - row else nxt[0]
    return 0


# ── storage ──────────────────────────────────────────────────────────────────
def state_dir() -> str:
    return os.environ.get("KITTYMUX_STATE") or os.path.join(
        os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "kittymux")


def _path(sdir: str, pid: int | None) -> str:
    return os.path.join(sdir, "layout-default.json" if pid is None else f"layout-{pid}.json")


def _read(path: str) -> Layout | None:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return Layout(data.get("edge", "left"), data.get("mode", "full"), data.get("width", DEFAULT_WIDTH)).normalized()
    except (OSError, ValueError, AttributeError):
        return None


def load(sdir: str, pid: int) -> Layout | None:
    """Instance layout → saved default → None. None means "the user never chose one":
    we then emit nothing and their own kitty.conf stays in charge (no surprise flips)."""
    return _read(_path(sdir, pid)) or _read(_path(sdir, None))


def legacy_edge(config_dir: str) -> str | None:
    """The edge a pre-layout install set via include-tab-edge.conf, if any."""
    try:
        with open(os.path.join(config_dir, "include-tab-edge.conf"), encoding="utf-8") as f:
            for line in reversed(f.read().splitlines()):
                parts = line.split()
                if len(parts) == 2 and parts[0] == "tab_bar_edge" and parts[1] in EDGES:
                    return parts[1]
    except OSError:
        pass
    return None


def base_layout(sdir: str, pid: int, config_dir: str) -> Layout:
    """What a change should start from: the saved layout, else the user's existing edge."""
    saved = load(sdir, pid)
    if saved is not None:
        return saved
    return Layout(legacy_edge(config_dir) or "bottom", "full", DEFAULT_WIDTH)


def _write(sdir: str, pid: int | None, layout: Layout) -> str:
    """Atomic, private (0600) write. pid=None writes the default."""
    os.makedirs(sdir, mode=0o700, exist_ok=True)
    path = _path(sdir, pid)
    fd, tmp = tempfile.mkstemp(dir=sdir, prefix=".layout-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(asdict(layout.normalized()), f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def _pin_path(sdir: str) -> str:
    return os.path.join(sdir, "layout-default.pinned")


def save(sdir: str, pid: int | None, layout: Layout) -> str:
    """Save a kitty instance's layout (pid) — or the default for new windows (pid=None).
    Unless a default was pinned (`kittymux layout default`), an instance's choice also becomes the
    default, so a NEW kitty starts the way you last left one; each running kitty keeps its own."""
    path = _write(sdir, pid, layout)
    if pid is not None and not os.path.exists(_pin_path(sdir)):
        _write(sdir, None, layout)
    return path


def pin_default(sdir: str, layout: Layout) -> None:
    """Make `layout` THE default for new kitty windows, whatever any instance does later."""
    _write(sdir, None, layout)
    with open(_pin_path(sdir), "w", encoding="utf-8"):
        pass


def clear_default(sdir: str) -> None:
    """Forget the default and un-pin: new windows follow the user's kitty.conf until a layout is chosen."""
    for path in (_path(sdir, None), _pin_path(sdir)):
        try:
            os.unlink(path)
        except OSError:
            pass


def cleanup_stale(sdir: str) -> int:
    """Remove stale instance layouts; keep them when process liveness is unknown."""
    if not os.path.isdir("/proc"):
        return 0
    removed = 0
    try:
        names = os.listdir(sdir)
    except OSError:
        return 0
    for name in names:
        prefix = next((p for p in (COVER_PREFIX, ATTACH_PREFIX) if name.startswith(p) and name[len(p):].isdigit()), "")
        if prefix:
            kitty = int(name[len(prefix):])
            # only a record whose KITTY is gone: a live kitty's dead-owner record is swept by that kitty's scanner, which then redraws
            if not _same(kitty, _cover_record(sdir, kitty, prefix)[2]):
                try:
                    os.unlink(os.path.join(sdir, name))
                    removed += 1
                except OSError:
                    pass
            continue
        if name.startswith("layout-") and name.endswith(".json") and name != "layout-default.json":
            try:
                pid = int(name[len("layout-"):-len(".json")])
            except ValueError:
                continue
            if not os.path.exists(f"/proc/{pid}"):
                try:
                    os.unlink(os.path.join(sdir, name))
                    removed += 1
                except OSError:
                    pass
    return removed


# ── the pixel panel covers the bar ───────────────────────────────────────────
# The pixel Agents panel lists every tab, so while it shows, the cell bar of the kitty it watches is hidden: the panel writes
# bar-covered-<kitty pid> holding its own pid and reloads that kitty. A cover whose panel is gone is ignored (and swept), so a
# crashed panel can never leave a kitty without its bar for longer than the next reload. Switch: `pxcover` (default on).
COVER_PREFIX = "bar-covered-"
# An attached bar client over this kitty's vertical bar: while its owner lives, the bar keeps its place and
# its background but draws no tabs, so the client's pixels sit on kitty's own bar instead of beside a second copy of it. Same record as
# a cover (owner pid, owner start, kitty start), so a dead or reused owner never counts.
ATTACH_PREFIX = "bar-attached-"


def _cover_path(sdir: str, pid: int, prefix: str = COVER_PREFIX) -> str:
    return os.path.join(sdir, f"{prefix}{int(pid)}")


def _alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.path.isdir("/proc"):
        return os.path.exists(f"/proc/{pid}")
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _started(pid: int) -> str:
    """The process's start time (clock ticks since boot, /proc/<pid>/stat field 22): with the pid, an identity a reused pid cannot fake.
    '' when it cannot be read (no /proc): the pid alone then decides."""
    try:
        with open(f"/proc/{int(pid)}/stat", encoding="ascii", errors="replace") as f:
            return f.read(4096).rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError, ValueError):
        return ""


def _same(pid: int, started: str) -> bool:
    """`pid` is alive and, when a start time was recorded, is the very process that recorded it."""
    if not _alive(pid):
        return False
    return not started or not os.path.isdir("/proc") or _started(pid) == started


def _cover_record(sdir: str, pid: int, prefix: str = COVER_PREFIX) -> tuple[int, str, str]:
    """(owner pid, owner start, kitty start) of a cover; (0, '', '') for none or a bad file (bounded read: a cover is a few bytes)."""
    try:
        with open(_cover_path(sdir, pid, prefix), encoding="ascii", errors="replace") as f:
            raw = f.read(65)
    except OSError:
        return 0, "", ""
    parts = raw.split()
    if len(raw) > 64 or not parts or not all(p.isdigit() for p in parts):
        return 0, "", ""
    owner = int(parts[0])
    return owner, (parts[1] if len(parts) > 1 else ""), (parts[2] if len(parts) > 2 else "")


def _cover_owner(sdir: str, pid: int, prefix: str = COVER_PREFIX) -> int:
    return _cover_record(sdir, pid, prefix)[0]


def cover(sdir: str, kitty: int, owner: int, prefix: str = COVER_PREFIX) -> bool:
    """Hide kitty `kitty`'s bar while process `owner` (the panel) lives. True when that changed anything."""
    if _cover_owner(sdir, kitty, prefix) == owner:
        return False
    os.makedirs(sdir, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=sdir, prefix=".cover-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(" ".join(x for x in (str(int(owner)), _started(owner), _started(kitty)) if x))
        os.chmod(tmp, 0o600)
        os.replace(tmp, _cover_path(sdir, kitty, prefix))
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return True


def uncover(sdir: str, kitty: int, owner: int, prefix: str = COVER_PREFIX) -> bool:
    """Give the bar back, if `owner` is the one hiding it. True when a cover was removed (the kitty needs a reload)."""
    if _cover_owner(sdir, kitty, prefix) != owner:
        return False
    try:
        os.unlink(_cover_path(sdir, kitty, prefix))
        return True
    except OSError:
        return False


def _live_cover(sdir: str, kitty: int, prefix: str = COVER_PREFIX) -> bool:
    owner, owner_start, kitty_start = _cover_record(sdir, kitty, prefix)
    return _same(owner, owner_start) and _same(kitty, kitty_start)


def sweep_cover(sdir: str, kitty: int, prefix: str = COVER_PREFIX) -> bool:
    """Drop a cover whose panel is gone (killed, crashed). True when one was dropped: that kitty must reload for its bar."""
    if not os.path.exists(_cover_path(sdir, kitty, prefix)) or _live_cover(sdir, kitty, prefix):
        return False
    try:
        os.unlink(_cover_path(sdir, kitty, prefix))
        return True
    except OSError:
        return False


def covered(sdir: str, kitty: int) -> bool:
    """A live panel (the very process that wrote the cover) hides this very kitty's bar (not a later process with its pid)."""
    return _live_cover(sdir, kitty)


def attach(sdir: str, kitty: int, owner: int) -> bool:
    """The client (process `owner`) now draws over kitty `kitty`'s vertical bar. True when that changed anything."""
    return cover(sdir, kitty, owner, ATTACH_PREFIX)


def detach(sdir: str, kitty: int, owner: int) -> bool:
    """The client lets the bar draw itself again. True when a record was removed."""
    return uncover(sdir, kitty, owner, ATTACH_PREFIX)


def attached(sdir: str, kitty: int) -> bool:
    """A live client (the very process that attached) draws over this very kitty's bar: the bar draws no tabs."""
    return _live_cover(sdir, kitty, ATTACH_PREFIX)


def sweep_attached(sdir: str, kitty: int) -> bool:
    """Drop an attach record whose client is gone. True when one was dropped: that kitty's bar must redraw its tabs."""
    return sweep_cover(sdir, kitty, ATTACH_PREFIX)


def cover_switch_on(sdir: str, env=None) -> bool:
    """The `pxcover` switch (default on), read from the catalog the way `attention_allowed` does. Unreadable: on (a live
    panel's cover stays honoured; a dead one never is)."""
    env = os.environ if env is None else env
    try:
        here = globals().get("__file__")
        folder = os.path.dirname(os.path.realpath(here)) if here else ""
        if folder and folder not in sys.path:
            sys.path.insert(0, folder)
        import kittymux_switches
        return kittymux_switches.enabled("pxcover", sdir, env)
    except Exception:
        return True


def cover_conf(sdir: str, kitty: int, env=None) -> str:
    """The line that hides the bar while a live panel covers it; it comes after the layout's own, so it wins."""
    return "tab_bar_min_tabs 9999\n" if covered(sdir, kitty) and cover_switch_on(sdir, env) else ""


def theme_conf(sdir: str) -> str:
    """Include kittymux's persisted colour theme when the user picked one via `kittymux theme`."""
    path = os.path.join(sdir, "theme.conf")
    if os.path.isfile(path) and "\n" not in path and "\r" not in path:
        return f"include {path}\n"
    return ""


def kitty_pid() -> int:
    """PID of the kitty process asking for config. geninclude .py scripts run in kitty's
    embedded interpreter (getpid); a spawned script sees kitty as its parent."""
    forced = os.environ.get("KITTYMUX_LAYOUT_PID")
    if forced and forced.isdigit():
        return int(forced)
    for pid in (os.getpid(), os.getppid()):
        try:
            with open(f"/proc/{pid}/comm") as f:
                if f.read().strip().startswith("kitty"):
                    return pid
        except OSError:
            continue
    return os.getpid()


def main() -> int:
    """geninclude entry point: print this instance's layout as kitty config. Must
    return (never sys.exit): it runs in kitty's process."""
    sdir = state_dir()
    cleanup_stale(sdir)
    pid = kitty_pid()
    layout = load(sdir, pid)
    if layout is not None:                     # nothing saved → print nothing, change nothing
        sys.stdout.write(render_conf(layout))
    sys.stdout.write(cover_conf(sdir, pid))    # after the layout: the pixel panel's cover wins while it shows
    sys.stdout.write(theme_conf(sdir))         # chosen theme override (only when saved via `kittymux theme`)
    sys.stdout.write(gated_conf(kitty_version(), sdir, have_slangc()))
    sys.stdout.write(attention_conf(sdir, hypr_focus_on_activate()))
    return 0


if __name__ == "__main__":
    # NOT `raise SystemExit`: as a geninclude script this runs inside kitty's own
    # interpreter, where SystemExit would quit kitty itself.
    main()
