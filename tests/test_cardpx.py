"""Palette and Activity card rounded brand tiles and multi-pane stacks."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
try:
    import kittymux_activity as A
    import kittymux_barpx as B
    import kittymux_cardpx as CP
    import kittymux_palette as P
    import kittymux_theme as th
except (ImportError, ValueError):
    CP = None

from test_barpx import decode_png


def dark_pal():
    return th.from_colors({
        "background": 0x0D1116,
        "foreground": 0xDCE0E5,
        "active_border_color": 0x4C9DF3,
        "color9": 0xF0645C,
    })


class PaletteMarksTest(unittest.TestCase):
    def test_tabs_from_ls_collects_all_panes_with_focused_pane_first(self):
        import kittymux_palette as P

        data = [{
            "id": 1,
            "tabs": [{
                "id": 10,
                "title": "Split work",
                "is_focused": True,
                "active_window_history": [22, 21],
                "windows": [
                    {"id": 21, "title": "nvim", "cwd": "/code/web", "cmdline": ["nvim"],
                     "foreground_processes": [{"cmdline": ["nvim", "a.py"]}]},
                    {"id": 22, "title": "claude", "cwd": "/code/web", "cmdline": ["claude"],
                     "foreground_processes": [{"cmdline": ["claude"]}]},
                    {"id": 23, "title": "sh", "cwd": "/code/web", "cmdline": ["sh"],
                     "foreground_processes": [{"cmdline": ["sh"]}]},
                ],
            }],
        }]
        tabs = P.tabs_from_ls(data, {}, 22, 100.0)
        self.assertEqual(len(tabs), 1)
        self.assertEqual(tabs[0]["marks"], ["claude", "neovim", ""])
        items = P.from_tabs(tabs)
        self.assertEqual(items[0]["marks"], ("claude", "neovim", ""))


@unittest.skipIf(CP is None, "cairo/pango/rsvg not available")
class CardTileRenderTest(unittest.TestCase):
    def test_palette_and_activity_render_coloured_tiles_and_stacks(self):
        pal = dark_pal()
        tab_items = P.from_tabs([
            {"id": 1, "title": "Multi", "cwd": "/code/web", "panes": 2, "state": "waiting", "agent": "claude",
             "marks": ["claude", "docker"], "current": False},
            {"id": 2, "title": "Shell", "cwd": "/code/api", "panes": 1, "state": "", "agent": "",
             "marks": [""], "current": True},
        ])
        card = CP.render(tab_items, "", 0, 0, pal, 900, 700, 1.0)
        _, _, px = decode_png(card.png)
        y0, y1, _idx = card.hits[0]
        left = B.PAD + B.STEP
        cy = (y0 + y1) // 2
        # Row 0: Claude (#d97757) front tile + Docker (#1d63ed) peeking behind it, separated by selected row bg
        front = [px[y][x][:3] for y in range(cy - 8, cy + 8) for x in range(left + 2, left + B.TILE - 2)]
        back = [px[y][x][:3] for y in range(cy - 7, cy + 7) for x in range(left + B.TILE + 2, left + B.TILE + 6)]
        self.assertTrue(any(abs(r - 0xD9) <= 4 and abs(g - 0x77) <= 4 and abs(b - 0x57) <= 4 for r, g, b in front))
        self.assertTrue(any(abs(r - 0x1D) <= 4 and abs(g - 0x63) <= 4 and abs(b - 0xED) <= 4 for r, g, b in back))
        sel_bg = px[cy][B.INSET + 2][:3]
        self.assertEqual(px[cy][left + B.TILE][:3], sel_bg)

        # Activity page: Codex tile uses softened white (#f1f2f4) on dark theme
        act_items = A.items([
            {"pid": 1, "w": 2, "agent": "codex", "state": "waiting", "tab": "Migrate", "cwd": "/code/api", "since": 10},
        ], [], 200.0)
        act_card = CP.render(act_items, "", 0, 0, pal, 900, 700, 1.0, title="Activity")
        _, _, apx = decode_png(act_card.png)
        ay0, ay1, _ = act_card.hits[0]
        acy = (ay0 + ay1) // 2
        region = [apx[y][x][:3] for y in range(acy - 8, acy + 8) for x in range(left + 2, left + B.TILE - 2)]
        self.assertTrue(any(abs(r - 0xF1) <= 4 and abs(g - 0xF2) <= 4 and abs(b - 0xF4) <= 4 for r, g, b in region))


if __name__ == "__main__":
    unittest.main()
