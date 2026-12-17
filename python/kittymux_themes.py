"""Theme picker for kitty: discover user themes, kitty's cached themes and built-in presets; render picker rows with colour swatches;
persist the active theme safely to `$KITTYMUX_STATE/theme.conf` (strictly colour directives only — never arbitrary kitty config).

Pure helpers (no kitty imports); unit-tested in tests/test_themes.py."""
from __future__ import annotations

import os
import re
import zipfile
from dataclasses import dataclass

import kittymux_palette as P

THEME_CONF = "theme.conf"
THEME_NAME = "theme-name"
POLARITIES = ("all", "dark", "light")

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_SAFE_KEYS = frozenset({
    "background", "foreground", "cursor", "cursor_text_color",
    "selection_background", "selection_foreground", "url_color",
    "active_border_color", "inactive_border_color", "bell_border_color",
    "active_tab_foreground", "active_tab_background",
    "inactive_tab_foreground", "inactive_tab_background",
    "tab_bar_background", "tab_bar_margin_color",
    "mark1_foreground", "mark1_background",
    "mark2_foreground", "mark2_background",
    "mark3_foreground", "mark3_background",
    *(f"color{i}" for i in range(16)),
})


@dataclass(frozen=True)
class Theme:
    name: str
    polarity: str          # "dark" | "light"
    source: str            # "builtin" | "custom" | "kitty"
    colors: dict[str, str]

    @property
    def bg(self) -> str:
        return self.colors.get("background", "#1e1e2e")

    @property
    def fg(self) -> str:
        return self.colors.get("foreground", "#cdd6f4")

    @property
    def accent(self) -> str:
        return self.colors.get("active_border_color") or self.colors.get("color4") or self.fg

    @property
    def swatches(self) -> tuple[str, ...]:
        """Four representative swatch colours: background, foreground, accent, secondary."""
        c = self.colors
        sec = c.get("color2") or c.get("color5") or c.get("color6") or self.fg
        return (self.bg, self.fg, self.accent, sec)


def _luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    if len(h) != 6:
        return 0.0
    try:
        r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return 0.0
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def polarity_of(bg_hex: str) -> str:
    return "light" if _luminance(bg_hex) >= 0.45 else "dark"


def parse_conf(text: str) -> dict[str, str]:
    """Extract only safe kitty colour keys with valid #RRGGBB values from theme config text."""
    out: dict[str, str] = {}
    for raw in (text or "").splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        parts = stripped.split()
        if len(parts) < 2:
            continue
        key, val = parts[0].strip(), parts[1].strip()
        if key in _SAFE_KEYS and _HEX_RE.match(val):
            out[key] = val.lower()
    return out


def render_conf(theme: Theme) -> str:
    """Emit a safe kitty colour snippet containing only whitelisted #RRGGBB directives."""
    lines = [f"# kittymux theme: {P._text(theme.name, 80)}"]
    for key in sorted(theme.colors):
        val = theme.colors[key]
        if key in _SAFE_KEYS and _HEX_RE.match(val):
            lines.append(f"{key} {val.lower()}")
    return "\n".join(lines) + "\n"


def _make_builtin(name: str, bg: str, fg: str, accent: str, cursor: str, sel_bg: str, sel_fg: str, ansi16: tuple[str, ...]) -> Theme:
    colors = {
        "background": bg,
        "foreground": fg,
        "cursor": cursor,
        "cursor_text_color": bg,
        "selection_background": sel_bg,
        "selection_foreground": sel_fg,
        "active_border_color": accent,
        "url_color": accent,
    }
    for i, col in enumerate(ansi16[:16]):
        colors[f"color{i}"] = col
    return Theme(name=name, polarity=polarity_of(bg), source="builtin", colors=colors)


BUILTINS: tuple[Theme, ...] = (
    _make_builtin(
        "kirX Dark", "#14161a", "#e6edf3", "#58a6ff", "#58a6ff", "#264f78", "#e6edf3",
        ("#1c2026", "#f85149", "#3fb950", "#d29922", "#58a6ff", "#bc8cff", "#39c5cf", "#b1bac4",
         "#6e7681", "#ff7b72", "#56d364", "#e3b341", "#79c0ff", "#d2a8ff", "#56d4dd", "#f0f6fc"),
    ),
    _make_builtin(
        "kirX Light", "#f6f8fa", "#1f2328", "#0969da", "#0969da", "#b6e3ff", "#1f2328",
        ("#24292f", "#cf222e", "#116329", "#4d2d00", "#0969da", "#8250df", "#1b7c83", "#6e7781",
         "#57606a", "#a40e26", "#1a7f37", "#633c01", "#218bff", "#a475f9", "#3192aa", "#8c959f"),
    ),
    _make_builtin(
        "Catppuccin Mocha", "#1e1e2e", "#cdd6f4", "#89b4fa", "#f5e0dc", "#585b70", "#cdd6f4",
        ("#45475a", "#f38ba8", "#a6e3a1", "#f9e2af", "#89b4fa", "#f5c2e7", "#94e2d5", "#bac2de",
         "#585b70", "#f38ba8", "#a6e3a1", "#f9e2af", "#89b4fa", "#f5c2e7", "#94e2d5", "#a6adc8"),
    ),
    _make_builtin(
        "Catppuccin Latte", "#eff1f5", "#4c4f69", "#1e66f5", "#dc8a78", "#acb0be", "#4c4f69",
        ("#5c5f77", "#d20f39", "#40a02b", "#df8e1d", "#1e66f5", "#ea76cb", "#179299", "#acb0be",
         "#6c6f85", "#d20f39", "#40a02b", "#df8e1d", "#1e66f5", "#ea76cb", "#179299", "#bcc0cc"),
    ),
    _make_builtin(
        "Tokyo Night", "#1a1b26", "#c0caf5", "#7aa2f7", "#c0caf5", "#283457", "#c0caf5",
        ("#15161e", "#f7768e", "#9ece6a", "#e0af68", "#7aa2f7", "#bb9af7", "#7dcfff", "#a9b1d6",
         "#414868", "#f7768e", "#9ece6a", "#e0af68", "#7aa2f7", "#bb9af7", "#7dcfff", "#c0caf5"),
    ),
    _make_builtin(
        "Tokyo Day", "#e1e2e7", "#3760bf", "#2e7de9", "#3760bf", "#b7c1e3", "#3760bf",
        ("#b4b5b9", "#f52a65", "#587539", "#8c6c3e", "#2e7de9", "#9854f1", "#007197", "#6172b0",
         "#a1a6c5", "#f52a65", "#587539", "#8c6c3e", "#2e7de9", "#9854f1", "#007197", "#3760bf"),
    ),
    _make_builtin(
        "Gruvbox Dark", "#282828", "#ebdbb2", "#83a598", "#ebdbb2", "#504945", "#ebdbb2",
        ("#282828", "#cc241d", "#98971a", "#d79921", "#458588", "#b16286", "#689d6a", "#a89984",
         "#928374", "#fb4934", "#b8bb26", "#fabd2f", "#83a598", "#d3869b", "#8ec07c", "#ebdbb2"),
    ),
    _make_builtin(
        "Gruvbox Light", "#fbf1c7", "#3c3836", "#076678", "#3c3836", "#d5c4a1", "#3c3836",
        ("#fbf1c7", "#cc241d", "#98971a", "#d79921", "#458588", "#b16286", "#689d6a", "#7c6f64",
         "#928374", "#9d0006", "#79740e", "#b57614", "#076678", "#8f3f71", "#427b58", "#3c3836"),
    ),
    _make_builtin(
        "Rosé Pine", "#191724", "#e0def4", "#c4a7e7", "#524f67", "#403d52", "#e0def4",
        ("#26233a", "#eb6f92", "#31748f", "#f6c177", "#9ccfd8", "#c4a7e7", "#ebbcba", "#e0def4",
         "#6e6a86", "#eb6f92", "#31748f", "#f6c177", "#9ccfd8", "#c4a7e7", "#ebbcba", "#e0def4"),
    ),
    _make_builtin(
        "Rosé Pine Dawn", "#faf4ed", "#575279", "#907aa9", "#cecacd", "#dfdad9", "#575279",
        ("#f2e9e1", "#b4637a", "#286983", "#ea9d34", "#56949f", "#907aa9", "#d7827e", "#575279",
         "#9893a5", "#b4637a", "#286983", "#ea9d34", "#56949f", "#907aa9", "#d7827e", "#575279"),
    ),
    _make_builtin(
        "Nord", "#2e3440", "#d8dee9", "#88c0d0", "#d8dee9", "#4c566a", "#eceff4",
        ("#3b4252", "#bf616a", "#a3be8c", "#ebcb8b", "#81a1c1", "#b48ead", "#88c0d0", "#e5e9f0",
         "#4c566a", "#bf616a", "#a3be8c", "#ebcb8b", "#81a1c1", "#b48ead", "#8fbcbb", "#eceff4"),
    ),
    _make_builtin(
        "Kanagawa", "#1f1f28", "#dcd7ba", "#7e9cd8", "#c8c093", "#2d4f67", "#c8c093",
        ("#090618", "#c34043", "#76946a", "#c0a36e", "#7e9cd8", "#957fb8", "#6a9589", "#c8c093",
         "#727169", "#e82424", "#98bb6c", "#e6c384", "#7fb4ca", "#938aa9", "#7aa89f", "#dcd7ba"),
    ),
    _make_builtin(
        "Dracula", "#282a36", "#f8f8f2", "#bd93f9", "#f8f8f2", "#44475a", "#f8f8f2",
        ("#21222c", "#ff5555", "#50fa7b", "#f1fa8c", "#bd93f9", "#ff79c6", "#8be9fd", "#f8f8f2",
         "#6272a4", "#ff6e6e", "#69ff94", "#ffffa5", "#d6acff", "#ff92df", "#a4ffff", "#ffffff"),
    ),
    _make_builtin(
        "One Dark", "#282c34", "#abb2bf", "#61afef", "#528bff", "#3e4451", "#abb2bf",
        ("#282c34", "#e06c75", "#98c379", "#e5c07b", "#61afef", "#c678dd", "#56b6c2", "#abb2bf",
         "#5c6370", "#e06c75", "#98c379", "#e5c07b", "#61afef", "#c678dd", "#56b6c2", "#ffffff"),
    ),
    _make_builtin(
        "Solarized Dark", "#002b36", "#839496", "#268bd2", "#93a1a1", "#073642", "#93a1a1",
        ("#073642", "#dc322f", "#859900", "#b58900", "#268bd2", "#d33682", "#2aa198", "#eee8d5",
         "#002b36", "#cb4b16", "#586e75", "#657b83", "#839496", "#6c71c4", "#93a1a1", "#fdf6e3"),
    ),
    _make_builtin(
        "Solarized Light", "#fdf6e3", "#657b83", "#268bd2", "#586e75", "#eee8d5", "#586e75",
        ("#073642", "#dc322f", "#859900", "#b58900", "#268bd2", "#d33682", "#2aa198", "#eee8d5",
         "#002b36", "#cb4b16", "#586e75", "#657b83", "#839496", "#6c71c4", "#93a1a1", "#fdf6e3"),
    ),
)


def _discover_dir(folder: str, seen: dict[str, Theme]) -> None:
    if not folder or not os.path.isdir(folder):
        return
    try:
        entries = sorted(os.listdir(folder))
    except OSError:
        return
    for name in entries:
        if not name.endswith(".conf"):
            continue
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                colors = parse_conf(f.read(32768))
        except OSError:
            continue
        if "background" not in colors or "foreground" not in colors:
            continue
        label = name[:-5].replace("_", " ").strip()
        if not label:
            continue
        key = label.lower()
        if key not in seen:
            seen[key] = Theme(name=label, polarity=polarity_of(colors["background"]), source="custom", colors=colors)


def _discover_kitty_zip(cache_dir: str, seen: dict[str, Theme], limit: int = 80) -> None:
    zpath = os.path.join(cache_dir, "kitty-themes", "themes.zip")
    if not os.path.isfile(zpath):
        return
    added = 0
    try:
        with zipfile.ZipFile(zpath) as zf:
            for member in sorted(zf.namelist()):
                if added >= limit or not member.endswith(".conf") or "/themes/" not in member:
                    continue
                base = os.path.basename(member)[:-5].replace("_", " ").strip()
                if not base or base.lower() in seen:
                    continue
                try:
                    raw = zf.read(member)[:16384].decode("utf-8", "replace")
                except Exception:
                    continue
                colors = parse_conf(raw)
                if "background" in colors and "foreground" in colors:
                    seen[base.lower()] = Theme(name=base, polarity=polarity_of(colors["background"]), source="kitty", colors=colors)
                    added += 1
    except (OSError, zipfile.BadZipFile):
        return


def discover(extra_dirs: list[str] | None = None, cache_dir: str | None = None) -> list[Theme]:
    """Return all available themes: custom user themes first, then built-ins, then kitty's local cache."""
    seen: dict[str, Theme] = {}
    dirs = list(extra_dirs) if extra_dirs is not None else [
        os.path.join(os.environ.get("KITTY_CONFIG_DIRECTORY") or os.path.expanduser("~/.config/kitty"), "themes"),
        os.path.expanduser("~/.config/kitty/themes"),
    ]
    for d in dirs:
        _discover_dir(d, seen)
    for t in BUILTINS:
        if t.name.lower() not in seen:
            seen[t.name.lower()] = t
    cdir = cache_dir if cache_dir is not None else os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "kitty")
    if cdir:
        _discover_kitty_zip(cdir, seen)
    order = {"custom": 0, "builtin": 1, "kitty": 2}
    return sorted(seen.values(), key=lambda t: (order.get(t.source, 9), t.polarity != "dark", t.name.lower()))


_OLD_NAMES = {"rex dark": "kirX Dark", "rex light": "kirX Light"}


def find_theme(name: str, themes: list[Theme] | None = None) -> Theme | None:
    target = (name or "").strip().lower()
    if not target:
        return None
    pool = themes if themes is not None else discover()
    for t in pool:
        if t.name.lower() == target:
            return t
    if target in _OLD_NAMES:
        return next((t for t in pool if t.name == _OLD_NAMES[target]), None)
    return None


def conf_path(state_dir: str) -> str:
    return os.path.join(state_dir, THEME_CONF)


def name_path(state_dir: str) -> str:
    return os.path.join(state_dir, THEME_NAME)


def current_name(state_dir: str) -> str:
    try:
        with open(name_path(state_dir), encoding="utf-8") as f:
            name = P._text(f.read().strip(), 80)
            if name.lower() in _OLD_NAMES:
                theme = find_theme(name)
                if theme:
                    return theme.name
            return name
    except OSError:
        return ""


def write_active(state_dir: str, theme: Theme) -> str:
    """Persist `theme` to `$KITTYMUX_STATE/theme.conf` and `theme-name` atomically. Returns the written conf path."""
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    for path, content in ((conf_path(state_dir), render_conf(theme)), (name_path(state_dir), theme.name + "\n")):
        tmp = f"{path}.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp, path)
    return conf_path(state_dir)


def clear_active(state_dir: str) -> None:
    for path in (conf_path(state_dir), name_path(state_dir)):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass


def items(themes: list[Theme], *, active: str = "", polarity: str = "all") -> list[dict]:
    """Palette items for the Theme Picker card, grouped by Custom / Dark / Light with colour swatches."""
    out = []
    act = (active or "").strip().lower()
    for t in themes:
        if polarity in ("dark", "light") and t.polarity != polarity:
            continue
        group = "Custom" if t.source == "custom" else ("Dark" if t.polarity == "dark" else "Light")
        detail = "active" if act and t.name.lower() == act else (t.source if t.source != "builtin" else "")
        it = P._item(group, t.name, detail, ("●", "accent" if act and t.name.lower() == act else "muted"),
                     f"{t.polarity} {t.source}", t.polarity, {"op": "theme-set", "name": t.name})
        it["swatches"] = t.swatches
        out.append(it)
    if act:
        reset_it = P._item("Actions", "Reset to kitty.conf theme", "clear kirX theme override",
                           ("↺", "muted"), "reset default", "", {"op": "theme-reset"})
        out.append(reset_it)
    order = {"Custom": 0, "Dark": 1, "Light": 2, "Actions": 3}
    return sorted(out, key=lambda it: order.get(it["group"], 9))
