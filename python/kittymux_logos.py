"""Coloured brand logo metadata and lookup for rounded app tiles. Pure: no kitty or cairo imports.

The SVG files and upstream provenance (including brand guideline URLs where known) live together in
`assets/logos/` (`assets/logos/sources.json`). Programs without a coloured logo in `assets/logos/`
either reuse their existing monochrome mark from `assets/icons/` (e.g. Amp, Goose, Factory Droid)
or fall back to the neutral shell tile. Missing logos are never invented.
"""
from __future__ import annotations

import functools
import json
import os
from typing import NamedTuple

import kittymux_agents
import kittymux_theme as th

_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
LOGOS_DIR = os.path.join(_ROOT, "assets", "logos")
ICONS_DIR = os.path.join(_ROOT, "assets", "icons")

SHELL_GROUND = 0x56606B
SHELL_MARK = 0xFFFFFF
DARK_WHITE_GROUND = 0xF1F2F4     # pure white tiles soften a touch on dark themes so they do not glare


class LogoSpec(NamedTuple):
    key: str
    svg: str                     # absolute SVG path, or "" for the drawn shell prompt
    ground: int                  # 0xRRGGBB tile background (before dark-mode white softening)
    mark: int | None             # 0xRRGGBB tint for one-colour mask, or None to keep the SVG's own colours
    scale: float                 # optical size as a fraction of the tile side
    full_bleed: bool = False     # True when the SVG fills the whole rounded tile


SHELL_SPEC = LogoSpec("shell", "", SHELL_GROUND, SHELL_MARK, 0.62, False)

# Agents whose coloured tile uses a more specific logo than the icon font's brand_of() basename.
_AGENT_OVERRIDES = {
    "codex": "codex",
    "vibe": "mistral",
}

# Tool commands mapped to coloured logos in assets/logos/ (or repo assets/icons/).
# Tools with no logo (ssh, nano, emacs, htop, man, ...) stay "" -> shell tile.
_TOOL_LOGOS = {
    "nvim": "neovim",
    "vim": "vim",
    "vi": "vim",
    "git": "git",
    "lazygit": "git",
    "tig": "git",
    "gitui": "git",
    "gh": "github",
    "docker": "docker",
    "docker-compose": "docker",
    "podman": "docker",
    "lazydocker": "docker",
    "kubectl": "kubernetes",
    "k9s": "kubernetes",
    "helm": "kubernetes",
    "kubectx": "kubernetes",
    "kubens": "kubernetes",
    "stern": "kubernetes",
    "psql": "postgresql",
    "pgcli": "postgresql",
    "redis-cli": "redis",
    "cargo": "rust",
    "rustc": "rust",
    "go": "go",
    "python": "python",
    "python3": "python",
    "ipython": "python",
    "uv": "python",
    "uvx": "python",
    "pytest": "python",
    "pip": "python",
    "pip3": "python",
    "node": "nodedotjs",
    "npx": "nodedotjs",
    "bun": "bun",
    "bunx": "bun",
    "deno": "deno",
    "npm": "npm",
    "pnpm": "pnpm",
    "yarn": "yarn",
    "ruby": "ruby",
    "irb": "ruby",
    "rails": "ruby",
    "tsc": "typescript",
    "tsx": "typescript",
    "vite": "vite",
    "next": "nextjs",
    "vercel": "vercel",
    "wrangler": "cloudflare",
    "t3": "t3code",
    "t3code": "t3code",
}

# Marks that only exist as monochrome SVGs in assets/icons/ (not in assets/logos/):
# their existing repo brand colour serves as the tile ground, with a contrast-checked ink mark.
_REPO_GROUNDS = {
    "amp": kittymux_agents.AGENTS["amp"].brand,
    "antigravity": kittymux_agents.AGENTS["antigravity"].brand,
    "auggie": kittymux_agents.AGENTS["auggie"].brand,
    "factorydroid": kittymux_agents.AGENTS["droid"].brand,
    "goose": kittymux_agents.AGENTS["goose"].brand,
    "junie": kittymux_agents.AGENTS["junie"].brand,
    "kilo": kittymux_agents.AGENTS["kilo"].brand,
    "t3code": kittymux_agents.TOOL_TINTS["t3code"],
}

_ALIASES = {
    "mistralvibe": "mistral",
    "gemini": "googlegemini",
    "cursor-agent": "cursor",
    "kiro-cli": "kiro",
    "agy": "antigravity",
    "droid": "factorydroid",
    "vibe": "mistral",
}


def _hex(value: str | None) -> int | None:
    if not value:
        return None
    s = value.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    return int(s, 16)


@functools.lru_cache(maxsize=1)
def manifest() -> dict:
    """Read assets/logos/sources.json once per process."""
    path = os.path.join(LOGOS_DIR, "sources.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


@functools.lru_cache(maxsize=1)
def _specs() -> dict[str, LogoSpec]:
    out: dict[str, LogoSpec] = {}
    for key, entry in manifest().items():
        ground = _hex(entry.get("ground"))
        if ground is None:
            continue
        mark = _hex(entry.get("mark"))
        dark_ground = ((ground >> 16) & 255) < 140 and ground != 0xFFFFFF
        files = entry.get("files") or {}
        fname = files.get("dark" if dark_ground else "light") or files.get("light") or ""
        svg = os.path.join(LOGOS_DIR, fname) if fname else ""
        if not svg or not os.path.isfile(svg):
            continue
        scale = float(entry.get("scale") or 0.68)
        full_bleed = bool(entry.get("full_bleed"))
        out[key] = LogoSpec(key, svg, ground, mark, 1.0 if full_bleed else scale, full_bleed)
    return out


def ground_for(spec: LogoSpec, dark: bool) -> int:
    """Actual tile background RGB for a dark or light UI theme."""
    return DARK_WHITE_GROUND if dark and spec.ground == 0xFFFFFF else spec.ground


def key_for_agent(agent: str) -> str:
    """Logo key for an agent CLI name, or '' when it has none (aider, crush)."""
    name = str(agent or "").strip().lower()
    if not name:
        return ""
    if name in _AGENT_OVERRIDES:
        return _AGENT_OVERRIDES[name]
    brand = kittymux_agents.brand_of(name)
    return _ALIASES.get(brand, brand)


def key_for_tool(tool: str) -> str:
    """Logo key for a recognised tool command name, or '' (shell tile)."""
    name = str(tool or "").strip().lower()
    return _TOOL_LOGOS.get(name, "")


def logo_for_cmdlines(cmdlines) -> str:
    """Best logo key for a pane's foreground command lines: agent first, else recognised tool, else '' (shell)."""
    for cmdline in cmdlines or ():
        agent = kittymux_agents.agent_in(cmdline)
        if agent:
            return key_for_agent(agent)
    for cmdline in cmdlines or ():
        argv, _shift = kittymux_agents.command_argv(cmdline)
        if "--" in argv:
            argv = argv[argv.index("--") + 1:]
        while argv and os.path.basename(argv[0]).lower() in kittymux_agents._WRAPPERS:
            argv = argv[1:]
        if not argv:
            continue
        name = os.path.basename(argv[0]).lower().lstrip("-")
        if name in _TOOL_LOGOS:
            return _TOOL_LOGOS[name]
    tool = kittymux_agents.tool_in(cmdlines or ())
    return key_for_tool(tool) if tool else ""


def spec_for(name: str) -> LogoSpec:
    """Tile specification for a logo key, agent name, or brand basename; unknown names return SHELL_SPEC."""
    raw = str(name or "").strip().lower()
    if not raw or raw == "shell":
        return SHELL_SPEC
    key = _ALIASES.get(raw, raw)
    specs = _specs()
    if key in specs:
        return specs[key]
    if key in _REPO_GROUNDS:
        svg = os.path.join(ICONS_DIR, f"{key}.svg")
        if os.path.isfile(svg):
            ground = _REPO_GROUNDS[key]
            mark = 0xFFFFFF if th.contrast(0xFFFFFF, ground) >= th.contrast(0x111111, ground) else 0x111111
            return LogoSpec(key, svg, ground, mark, 0.66, False)
    return SHELL_SPEC


def unchecked_brands() -> tuple[str, ...]:
    """Sorted logo keys in assets/logos/sources.json whose brand usage rules URL is not recorded."""
    return tuple(sorted(k for k, v in manifest().items() if not v.get("brand")))
