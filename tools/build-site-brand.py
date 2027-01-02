#!/usr/bin/env python3
"""Build the site's kirX lockup, icons and synthetic sidebar using the product's own renderer."""

import shutil
import sys
from pathlib import Path

import cairo
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))

import kittymux_barpx as bar  # noqa: E402
import kittymux_groups as groups  # noqa: E402
import kittymux_paint as paint  # noqa: E402
import kittymux_theme as theme  # noqa: E402

PUBLIC = ROOT / "site" / "public"
BRAND = PUBLIC / "brand"
SOURCE = ROOT / "assets" / "brand"


def main():
    img = Image.open(SOURCE / "mascot.png").convert("RGBA")
    for name, size in (("favicon-32", 32), ("favicon-64", 64), ("apple-touch-icon", 180), ("icon-192", 192), ("icon-512", 512)):
        img.resize((size, size), Image.Resampling.LANCZOS).save(PUBLIC / f"{name}.png", optimize=True)
    for name in ("lockup", "mark-paper"):
        shutil.copyfile(SOURCE / f"{name}.svg", BRAND / f"{name}.svg")

    rows = [
        groups.Row(1, "Fix empty search", "orchard", active=True, state="working", mark="codex", stack=("neovim",)),
        groups.Row(2, "Snapshots", "orchard", state="waiting", mark="claude", meta="Run bun test -u?"),
        groups.Row(3, "Check contrast", "orchard", state="done", mark="googlegemini"),
        groups.Row(4, "search.ts", "orchard", mark="neovim"),
        groups.Row(5, "Add query filters", "api", state="working", mark="cursor"),
        groups.Row(6, "Retry imports", "api", state="error", mark="claude", meta="Build failed"),
        groups.Row(7, "Review the schema", "api", state="done", mark="opencode"),
        groups.Row(8, "git status", "api", mark="git"),
    ]
    for name, bg, fg, blue, green, red in (
        ("light", 0xFFFFFF, 0x1F2328, 0x0969DA, 0x1A7F37, 0xD1242F),
        ("dark", 0x0D1116, 0xDCE0E5, 0x4C9DF3, 0x56D364, 0xFF7B72),
    ):
        pal = theme.from_colors(dict(background=bg, foreground=fg, active_border_color=blue, color10=green, color9=red))
        shot = bar.render(groups.group(rows), pal, 255, 565, scale=2)
        (PUBLIC / "assets" / "shots" / f"bar-{name}.png").write_bytes(shot.png)

    # Match the tiles on the dark hero. Use the same marks even when the page changes theme.
    tiles = BRAND / "tiles"
    tiles.mkdir(exist_ok=True)
    for mark in sorted({row.mark for row in rows} | {""}):
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 80, 80)
        paint.Painter(cairo.Context(surface), 4, pal).tile(0, 0, mark, 20)
        surface.write_to_png(str(tiles / f"{mark or 'shell'}.png"))


if __name__ == "__main__":
    main()
