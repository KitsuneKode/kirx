"""Quick terminal (Rex's), backed by kitty's native `kitten quick-access-terminal` (layer-shell on Wayland, floating on X11).

Pure helpers (no kitty imports): validated configuration persisted in `$KITTYMUX_STATE/quickterm.json` and argv construction for
`kitten quick-access-terminal`. Unit-tested in tests/test_quickterm.py."""
from __future__ import annotations

import json
import os

INSTANCE_GROUP = "kittymux-quick"
CONFIG_NAME = "quickterm.json"
EDGES = ("top", "bottom", "left", "right", "center-sized", "background")
LINES_RANGE = (5, 80)
COLS_RANGE = (40, 240)
MARGIN_RANGE = (0, 200)
OPACITY_RANGE = (0.3, 1.0)

DEFAULTS = {
    "edge": "top",
    "lines": 18,
    "columns": 90,
    "hide_on_focus_loss": True,
    "margin_top": 8,
    "margin_left": 16,
    "margin_right": 16,
    "margin_bottom": 0,
    "background_opacity": 0.94,
}


def config_path(state_dir: str) -> str:
    return os.path.join(state_dir, CONFIG_NAME)


def _clamp_int(val, lo: int, hi: int, default: int) -> int:
    if isinstance(val, bool):
        return default
    try:
        n = int(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _clamp_float(val, lo: float, hi: float, default: float) -> float:
    if isinstance(val, bool):
        return default
    try:
        x = float(val)
    except (TypeError, ValueError):
        return default
    if x != x:  # NaN
        return default
    return round(max(lo, min(hi, x)), 2)


def _bool(val, default: bool) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("1", "true", "yes", "on"):
            return True
        if low in ("0", "false", "no", "off"):
            return False
    return default


def normalize(raw) -> dict:
    """Return a clean, clamped quick-terminal configuration dict."""
    src = raw if isinstance(raw, dict) else {}
    edge = str(src.get("edge") or DEFAULTS["edge"]).strip().lower()
    if edge not in EDGES:
        edge = DEFAULTS["edge"]
    return {
        "edge": edge,
        "lines": _clamp_int(src.get("lines"), *LINES_RANGE, DEFAULTS["lines"]),
        "columns": _clamp_int(src.get("columns"), *COLS_RANGE, DEFAULTS["columns"]),
        "hide_on_focus_loss": _bool(src.get("hide_on_focus_loss"), DEFAULTS["hide_on_focus_loss"]),
        "margin_top": _clamp_int(src.get("margin_top"), *MARGIN_RANGE, DEFAULTS["margin_top"]),
        "margin_left": _clamp_int(src.get("margin_left"), *MARGIN_RANGE, DEFAULTS["margin_left"]),
        "margin_right": _clamp_int(src.get("margin_right"), *MARGIN_RANGE, DEFAULTS["margin_right"]),
        "margin_bottom": _clamp_int(src.get("margin_bottom"), *MARGIN_RANGE, DEFAULTS["margin_bottom"]),
        "background_opacity": _clamp_float(src.get("background_opacity"), *OPACITY_RANGE, DEFAULTS["background_opacity"]),
    }


def load(state_dir: str) -> dict:
    try:
        with open(config_path(state_dir), encoding="utf-8") as f:
            return normalize(json.load(f))
    except (OSError, ValueError):
        return dict(DEFAULTS)


def save(state_dir: str, cfg: dict) -> dict:
    clean = normalize(cfg)
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    path = config_path(state_dir)
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(clean, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)
    return clean


def reset(state_dir: str) -> None:
    try:
        os.unlink(config_path(state_dir))
    except FileNotFoundError:
        pass


def apply_setting(cfg: dict, key: str, value: str) -> dict:
    """Update one setting by CLI name. Raises ValueError on bad key or value."""
    out = normalize(cfg)
    k = key.strip().lower().replace("_", "-")
    v = value.strip()
    if k == "edge":
        low = v.lower()
        if low not in EDGES:
            raise ValueError(f"edge must be one of: {', '.join(EDGES)}")
        out["edge"] = low
    elif k == "lines":
        if not v.isascii() or not v.isdecimal():
            raise ValueError(f"lines must be an integer ({LINES_RANGE[0]}..{LINES_RANGE[1]})")
        n = int(v)
        if not (LINES_RANGE[0] <= n <= LINES_RANGE[1]):
            raise ValueError(f"lines must be between {LINES_RANGE[0]} and {LINES_RANGE[1]}")
        out["lines"] = n
    elif k == "columns":
        if not v.isascii() or not v.isdecimal():
            raise ValueError(f"columns must be an integer ({COLS_RANGE[0]}..{COLS_RANGE[1]})")
        n = int(v)
        if not (COLS_RANGE[0] <= n <= COLS_RANGE[1]):
            raise ValueError(f"columns must be between {COLS_RANGE[0]} and {COLS_RANGE[1]}")
        out["columns"] = n
    elif k in ("hide-on-focus-loss", "auto-hide"):
        low = v.lower()
        if low not in ("on", "off", "true", "false", "yes", "no", "1", "0"):
            raise ValueError("hide-on-focus-loss must be on or off")
        out["hide_on_focus_loss"] = low in ("on", "true", "yes", "1")
    elif k == "opacity":
        try:
            x = float(v)
        except ValueError as exc:
            raise ValueError(f"opacity must be a number ({OPACITY_RANGE[0]}..{OPACITY_RANGE[1]})") from exc
        if x != x or not (OPACITY_RANGE[0] <= x <= OPACITY_RANGE[1]):
            raise ValueError(f"opacity must be between {OPACITY_RANGE[0]} and {OPACITY_RANGE[1]}")
        out["background_opacity"] = round(x, 2)
    elif k in ("margin-top", "margin-left", "margin-right", "margin-bottom"):
        if not v.isascii() or not v.isdecimal():
            raise ValueError(f"{k} must be a non-negative integer")
        n = int(v)
        if not (MARGIN_RANGE[0] <= n <= MARGIN_RANGE[1]):
            raise ValueError(f"{k} must be between {MARGIN_RANGE[0]} and {MARGIN_RANGE[1]}")
        out[k.replace("-", "_")] = n
    else:
        raise ValueError("unknown setting: use edge, lines, columns, hide-on-focus-loss, opacity, margin-top/left/right/bottom")
    return out


def build_argv(cfg: dict, *, cwd: str | None = None, cmd: list[str] | None = None,
               instance_group: str = INSTANCE_GROUP, detach: bool = True,
               theme_conf: str | None = None, kitten_bin: str = "kitten") -> list[str]:
    """Build the `kitten quick-access-terminal` command line."""
    c = normalize(cfg)
    argv = [
        kitten_bin,
        "quick-access-terminal",
        f"--instance-group={instance_group}",
        "--config=NONE",
        "-o", f"edge={c['edge']}",
        "-o", f"lines={c['lines']}",
        "-o", f"columns={c['columns']}",
        "-o", f"hide_on_focus_loss={'yes' if c['hide_on_focus_loss'] else 'no'}",
        "-o", f"margin_top={c['margin_top']}",
        "-o", f"margin_left={c['margin_left']}",
        "-o", f"margin_right={c['margin_right']}",
        "-o", f"margin_bottom={c['margin_bottom']}",
        "-o", f"background_opacity={c['background_opacity']}",
        "-o", "kitty_override=tab_bar_style=hidden",
        "-o", "kitty_override=confirm_os_window_close=0",
        "-o", "kitty_override=allow_remote_control=socket-only",
    ]
    if theme_conf and os.path.isfile(theme_conf) and "\n" not in theme_conf:
        argv += ["-o", f"kitty_override=include {theme_conf}"]
    if detach:
        argv.append("--detach")
    if cwd and os.path.isdir(cwd):
        argv += ["-o", f"kitty_override=cwd={cwd}"]
    if cmd:
        argv += ["--", *cmd]
    return argv
