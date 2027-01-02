"""Coloured brand logo metadata and lookup for rounded app tiles. Pure: no kitty or cairo imports.

The SVG files and upstream provenance (including brand guideline URLs where known) live together in
`assets/logos/` (`assets/logos/sources.json`). Programs without a coloured logo in `assets/logos/`
either reuse their existing monochrome mark from `assets/icons/` (e.g. Amp, Goose, Factory Droid)
or fall back to the neutral shell tile. Missing logos are never invented.
"""
from __future__ import annotations

import functools
import hashlib
import os
from typing import NamedTuple

import kittymux_agents
import kittymux_files
import kittymux_theme as th

_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
LOGOS_DIR = os.path.join(_ROOT, "assets", "logos")
ICONS_DIR = os.path.join(_ROOT, "assets", "icons")

SHELL_GROUND = 0x56606B
SHELL_MARK = 0xFFFFFF
DARK_WHITE_GROUND = 0xF1F2F4     # pure white tiles soften a touch on dark themes so they do not glare


@functools.cache
def _marks():
    return kittymux_files.read_json(os.path.join(_ROOT, "assets", "marks.json"), {})


def mark_data(path: str) -> bytes:
    """Only pass the exact shipped bytes to either in-process SVG parser."""
    digest = _marks().get(os.path.relpath(path, os.path.join(_ROOT, "assets")))
    if digest:
        with open(path, "rb") as f:
            data = f.read(MANIFEST_BYTES)
        if hashlib.sha256(data).hexdigest() == digest:
            return data
    raise ValueError("unknown or damaged mark")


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
# Kept as literals so importing this module never fails while an older kittymux_agents is mid-upgrade.
_REPO_GROUNDS = {
    "amp": 0xF5C2E7,
    "antigravity": 0x3186FF,
    "auggie": 0x4FD1C5,
    "factorydroid": 0xEE6018,
    "goose": 0xE0A458,
    "junie": 0xFE315D,
    "kilo": 0xF0E442,
    "t3code": 0x3B2A8C,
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


MANIFEST_BYTES = 256 * 1024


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
    return kittymux_files.read_json(os.path.join(LOGOS_DIR, "sources.json"), {}, limit=MANIFEST_BYTES)


def _spec_for_key(key: str) -> LogoSpec | None:
    entry = manifest().get(key)
    if not isinstance(entry, dict):
        return None
    ground = _hex(entry.get("ground"))
    if ground is None:
        return None
    mark = _hex(entry.get("mark"))
    dark_ground = ((ground >> 16) & 255) < 140 and ground != 0xFFFFFF
    files = entry.get("files") or {}
    fname = files.get("dark" if dark_ground else "light") or files.get("light") or ""
    svg = os.path.join(LOGOS_DIR, fname) if fname else ""
    if not svg or not os.path.isfile(svg):
        return None
    scale = float(entry.get("scale") or 0.68)
    full_bleed = bool(entry.get("full_bleed"))
    return LogoSpec(key, svg, ground, mark, 1.0 if full_bleed else scale, full_bleed)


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
    names = []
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
            names.append(name)
    # The text sidebar's order, whatever order the processes come in. node goes last: pnpm or vite say more than the
    # runtime they start.
    rank = kittymux_agents._TOOL_RANK
    return _TOOL_LOGOS[min(names, key=lambda n: (n in ("node", "npx"), rank.get(n, len(rank)), n))] if names else ""


def stack(panes) -> tuple[str, ...]:
    """Logos of a tab's other panes from (agent, logo), in pane order: agents, then tools, then shells. Never by state,
    because a tile does not move when an agent starts or stops."""
    return tuple(logo for _agent, logo in sorted(panes, key=lambda p: 0 if p[0] else 1 if p[1] else 2))


@functools.lru_cache(maxsize=128)
def spec_for(name: str) -> LogoSpec:
    """Tile specification for a logo key, agent name, or brand basename; unknown names return SHELL_SPEC."""
    raw = str(name or "").strip().lower()
    if not raw or raw == "shell":
        return SHELL_SPEC
    key = _ALIASES.get(raw, raw)
    spec = _spec_for_key(key)
    if spec is not None:
        return spec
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
