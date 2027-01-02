"""Palette and Activity card rounded brand tiles, multi-pane stacks, and palette target layout."""
import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
try:
    import kittymux_activity as A
    import kittymux_barpx as B
    import kittymux_cardpx as CP
    import kittymux_palette as P
    import kittymux_pxbar as PX
    import kittymux_theme as th
except (ImportError, ValueError):
    CP = None

from pictures import decode_png


def dark_pal():
    return th.from_colors({
        "background": 0x0D1116,
        "foreground": 0xDCE0E5,
        "active_border_color": 0x4C9DF3,
        "color9": 0xF0645C,
    })


def light_pal():
    return th.from_colors({
        "background": 0xFFFFFF,
        "foreground": 0x1F2328,
        "active_border_color": 0x0969DA,
        "color9": 0xCF222E,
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
    def test_what_your_enter_did_has_the_foot_to_itself(self):
        row = lambda help_: [dict(P._item("Answer", "Go to its pane", action={"op": "jump"}), help=help_)]              # noqa: E731
        draw = lambda items, **kw: CP.render(items, "", 0, 0, dark_pal(), 900, 700, 1.0, title="web", **kw).png      # noqa: E731
        said = "Claude uses it at once. No restart."
        self.assertEqual(draw(row("only its pane can allow"), keys=said, said=said), draw(row(said)))
        self.assertNotEqual(draw(row("only its pane can allow"), keys=said), draw(row(said)))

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
        sx, ssz, sstep, _ = B.stack_layout(2)
        tx = int(round(left + (sx - B.PAD)))
        # Row 0: Claude (#d97757) front tile + Docker (#1d63ed) peeking behind it, separated by selected row bg
        front = [px[y][x][:3] for y in range(cy - 6, cy + 6) for x in range(tx + 2, tx + int(round(ssz)) - 2)]
        back = [px[y][x][:3] for y in range(cy - 6, cy + 6) for x in range(tx + int(round(ssz)) + 2, tx + int(round(ssz + sstep)) - 1)]
        self.assertTrue(any(abs(r - 0xD9) <= 4 and abs(g - 0x77) <= 4 and abs(b - 0x57) <= 4 for r, g, b in front))
        self.assertTrue(any(abs(r - 0x1D) <= 4 and abs(g - 0x63) <= 4 and abs(b - 0xED) <= 4 for r, g, b in back))
        sel_bg = px[cy][B.INSET + 2][:3]
        self.assertEqual(px[cy][tx + int(round(ssz))][:3], sel_bg)

        # Activity page: Codex tile uses softened white (#f1f2f4) on dark theme and keeps 520px width
        act_items = A.items([
            {"pid": 1, "w": 2, "agent": "codex", "state": "waiting", "tab": "Migrate", "cwd": "/code/api", "since": 10},
        ], [], 200.0)
        act_card = CP.render(act_items, "", 0, 0, pal, 900, 700, 1.0, title="Activity")
        self.assertEqual(act_card.width, CP.WIDTH)
        _, _, apx = decode_png(act_card.png)
        ay0, ay1, _ = act_card.hits[0]
        self.assertEqual(ay1 - ay0, CP.ROW_H)
        acy = (ay0 + ay1) // 2
        region = [apx[y][x][:3] for y in range(acy - 8, acy + 8) for x in range(left + 2, left + B.TILE - 2)]
        self.assertTrue(any(abs(r - 0xF1) <= 4 and abs(g - 0xF2) <= 4 and abs(b - 0xF4) <= 4 for r, g, b in region))


@unittest.skipIf(CP is None, "cairo/pango/rsvg not available")
class PaletteParityRenderTest(unittest.TestCase):
    def sample_items(self):
        tabs = [
            {"id": 1, "title": "Write the migration tests", "cwd": "/code/api", "panes": 1, "state": "waiting", "agent": "codex", "marks": ["codex"], "current": False},
            {"id": 2, "title": "Split subagents for stats", "cwd": "/code/kirx", "panes": 2, "state": "working", "agent": "claude", "marks": ["claude", "neovim"], "current": False},
            {"id": 3, "title": "geometry.py", "cwd": "/code/kirx", "panes": 1, "state": "", "agent": "", "marks": ["neovim"], "current": True},
        ]
        key_map = {"newagent": "ctrl+alt+shift+g", "splitright": "ctrl+shift+enter", "float": "ctrl+alt+shift+equal", "activity": "ctrl+alt+g"}
        return P.build(tabs, [], key_map=key_map)

    def test_palette_dimensions_and_scale_follow_target_tokens(self):
        self.assertEqual(CP.PALETTE_WIDTH, 330)
        self.assertEqual(CP.PALETTE_ROW_H, 28)
        self.assertEqual(CP.RADIUS, 16)
        pal = dark_pal()
        items = self.sample_items()
        c1 = CP.render(items, "", 0, 0, pal, 1000, 800, 1.0, placeholder="Search tabs, agents and actions", palette=True)
        self.assertEqual(c1.width, 330)
        self.assertEqual(len(c1.hits), 8)
        for y0, y1, _idx in c1.hits:
            self.assertEqual(y1 - y0, 28)

        s = 1.375
        c2 = CP.render(items, "", 0, 0, pal, 1400, 1100, s, placeholder="Search tabs, agents and actions", palette=True)
        self.assertEqual(c2.width, int(round(330 * s)))
        for y0, y1, _idx in c2.hits:
            self.assertIn(y1 - y0, (int(28 * s), int(round(28 * s)), int(28 * s) + 1))

    def test_palette_stacked_pane_rows_align_titles_on_one_column(self):
        from unittest.mock import patch
        tabs = [
            {"id": 1, "title": "Pane one", "cwd": "/code/web", "panes": 1, "state": "", "agent": "claude", "marks": ["claude"], "current": False},
            {"id": 2, "title": "Pane two", "cwd": "/code/web", "panes": 2, "state": "", "agent": "claude", "marks": ["claude", "codex"], "current": False},
            {"id": 3, "title": "Pane three", "cwd": "/code/web", "panes": 3, "state": "", "agent": "claude", "marks": ["claude", "codex", "gemini"], "current": False},
            {"id": 4, "title": "Pane four", "cwd": "/code/web", "panes": 4, "state": "", "agent": "claude", "marks": ["claude", "codex", "gemini", "neovim"], "current": False},
            {"id": 5, "title": "Pane five", "cwd": "/code/web", "panes": 5, "state": "", "agent": "claude", "marks": ["claude", "codex", "gemini", "neovim", "docker"], "current": False},
        ]
        names = tuple(t["title"] for t in tabs)
        items = P.build(tabs, [], key_map={})
        for pal in (dark_pal(), light_pal()):
            for scale in (1.0, 4 / 3):
                with self.subTest(scale=scale):
                    with patch.object(CP.B, "_faded", wraps=CP.B._faded) as draw:
                        CP.render(items, "", 0, 0, pal, 1000, 800, scale, placeholder="Search", palette=True)
                    xs = [args[1] for args, _kw in draw.call_args_list if args[3] in names]
                    self.assertEqual(xs, [CP.PALETTE_PAD + B.TILE + CP.PALETTE_TILE_GAP] * len(names))

    def test_a_failed_tab_shows_its_mark_and_never_a_cross(self):
        from unittest.mock import patch
        tab = {"id": 1, "title": "build", "cwd": "/code/api", "panes": 1, "marks": [""]}
        for state, marks in (("error", 1), ("", 0)):
            with patch.object(CP.B, "cross", wraps=CP.B.cross) as cross, patch.object(CP.B, "alert", wraps=CP.B.alert) as alert:
                CP.render(P.build([dict(tab, state=state)], [], key_map={}), "", 0, 0, dark_pal(), 900, 700, 1.0, palette=True)
            self.assertEqual((alert.call_count, cross.call_count), (marks, 0), state)

    def test_scale_for_uses_ui_scale(self):
        self.assertEqual(CP.scale_for(19, font_pt=10.5, display_scale=1.0), 1.0)
        with unittest.mock.patch.object(PX, "font_points", return_value=10.5):
            for dpi in (120, 128, 144):
                s = dpi / 96
                self.assertEqual(CP.scale_for(25, font_pt=10.5, display_scale=s), s)
                self.assertEqual(PX.draw_scale(s), s)
        self.assertEqual(CP.scale_for(26, font_pt=14.5, display_scale=1.0), round(PX.ui_scale(14.5) * 36) / 36)
        # X11 DPI=128 (display_scale reported as 1.0, but cell_h grows by 4/3)
        self.assertEqual(CP.scale_for(25, font_pt=10.5, display_scale=1.0), 4 / 3)

    def test_window_centred_placement_clamps_to_host_pane(self):
        pal = dark_pal()
        items = self.sample_items()
        # 1240 px OS window, 240 px left sidebar -> 1000 px pane starting at x=240: centre is 620 -> card.x = 455 - 240 = 215
        c = CP.render(items, "", 0, 0, pal, 1000, 800, 1.0, palette=True, window_w=1240, pane_x=240)
        self.assertEqual(c.x, 215)
        self.assertEqual(240 + c.x + c.width // 2, 620)
        # Split pane [240..740] (500 px wide): window centre would poke past 740, so clamp inside pane with MARGIN
        split = CP.render(items, "", 0, 0, pal, 500, 800, 1.0, palette=True, window_w=1240, pane_x=240)
        self.assertGreaterEqual(split.x, CP.MARGIN)
        self.assertLessEqual(split.x + split.width, 500 - CP.MARGIN)
        # Very narrow pane (< 330 + 2*MARGIN): card shrinks to fit inside pane
        narrow = CP.render(items, "", 0, 0, pal, 280, 600, 1.0, palette=True, window_w=1240, pane_x=240)
        self.assertLessEqual(narrow.width, 280)
        self.assertGreaterEqual(narrow.x, 0)
        self.assertLessEqual(narrow.x + narrow.width, 280)

    def test_footer_hairline_and_card_border_render_on_both_themes(self):
        items = self.sample_items()
        for pal in (dark_pal(), light_pal()):
            c = CP.render(items, "", 0, 0, pal, 1000, 800, 1.0, placeholder="Search tabs, agents and actions", palette=True)
            _, h, px = decode_png(c.png)
            # Hairline above footer differs from card surface bg
            base_px = px[c.height // 2][2][:3]
            line_y = h - CP.PALETTE_FOOT_H
            line_px = px[line_y][c.width // 2][:3]
            self.assertNotEqual(line_px, base_px)
            # Card border at left mid-edge differs from card surface bg
            border_px = px[h // 2][0][:3]
            self.assertNotEqual(border_px, base_px)

    def test_a_label_given_exactly_its_own_width_is_not_faded(self):
        for scale in (1.0, 1.25, 4 / 3, 1.375, 1.5):
            surf = CP.dp.Surface(400, 60)
            pt = CP.dp.Painter(CP.dp.Canvas(surf), scale, dark_pal(), None)
            for text in ("Ctrl Shift Enter", "Ctrl Alt Enter", "api", "Ctrl Alt Shift G"):
                width = pt.text_w(text, CP.B.T_META, family=CP.B.UI)
                with self.subTest(scale=scale, text=text), unittest.mock.patch.object(pt, "show", wraps=pt.show) as show:
                    CP.B._faded(pt, 0, 20, text, CP.B.T_META, 0xFFFFFF, width, family=CP.B.UI)
                    self.assertIsNone(show.call_args.kwargs.get("fade"))
                    CP.B._faded(pt, 0, 20, text, CP.B.T_META, 0xFFFFFF, width - 4, family=CP.B.UI)
                    self.assertIsNotNone(show.call_args.kwargs.get("fade"))

    def test_every_page_has_an_edge_over_the_panes(self):
        for pal in (dark_pal(), light_pal()):
            c = CP.render(self.sample_items(), "", 0, 0, pal, 1000, 800, 1.0, title="Activity")
            _, h, px = decode_png(c.png)
            self.assertNotEqual(px[h // 2][0][:3], px[h // 2][2][:3])

    def test_long_name_fades_before_right_project_and_never_runs_into_it(self):
        pal = dark_pal()
        long_title = "Investigate the production database connection pool exhaustion under concurrent migration retries"
        items = P.build([
            {"id": 1, "title": long_title, "cwd": "/code/api", "panes": 1, "state": "", "agent": "claude", "marks": ["claude"], "current": False},
        ], [], key_map={})
        c = CP.render(items, "", 0, 0, pal, 1000, 800, 1.0, placeholder="Search tabs, agents and actions", palette=True)
        _, _, px = decode_png(c.png)
        y0, y1, _ = c.hits[0]
        # Selected row background at left edge of pill
        sel_bg = px[(y0 + y1) // 2][CP.PALETTE_INSET + 2][:3]
        # Measure width of "api" on right: there must be a clean empty gap of sel_bg pixels just before "api"
        # "api" ends at x = 330 - PALETTE_PAD; its width is ~18 px, so x around 330 - PALETTE_PAD - 24 must be clean sel_bg
        gap_x = c.width - CP.PALETTE_PAD - 26
        self.assertTrue(any(all(px[y][x][:3] == sel_bg for y in range(y0 + 4, y1 - 4)) for x in range(gap_x - 8, gap_x + 8)))

    def test_zero_results_and_thirty_tabs_stay_inside_pane(self):
        pal = dark_pal()
        items = self.sample_items()
        empty = CP.render(items, "zzzznothing", 0, 0, pal, 1000, 800, 1.0, placeholder="Search tabs, agents and actions",
                          note="Nothing matches “zzzznothing”.", palette=True)
        self.assertEqual(empty.hits, ())
        self.assertGreater(empty.height, CP.PALETTE_HEAD_H + CP.PALETTE_FOOT_H)

        many_tabs = [
            {"id": i + 1, "title": f"Tab number {i + 1}", "cwd": f"/code/proj{i % 4}", "panes": 1, "state": "", "agent": "", "marks": [""], "current": i == 29}
            for i in range(30)
        ]
        many = P.build(many_tabs, [], key_map={})
        for pick in (0, 15, 29):
            c = CP.render(many, "", pick, 0, pal, 1000, 700, 1.0, placeholder="Search tabs, agents and actions", palette=True)
            self.assertLessEqual(c.y + c.height, 700)
            self.assertIn(pick, [idx for _y0, _y1, idx in c.hits])

    def test_orphan_heading_and_half_clipped_rows_are_omitted_cleanly(self):
        pal = dark_pal()
        items = self.sample_items()
        # Room for Needs you (26+28) + Tabs (26+28+28) + Actions header (26) only — Actions' first row won't fit.
        c = CP.render(items, "", 0, 0, pal, 1000, 325, 1.0, placeholder="Search tabs, agents and actions", palette=True)
        # Card shrinks cleanly to the 3 whole rows (54 + 82 = 136 body) without drawing an orphan "Actions" heading
        self.assertEqual(len(c.hits), 3)
        self.assertEqual(c.height, CP.PALETTE_HEAD_H + 136 + CP.PALETTE_BODY_PAD + CP.PALETTE_FOOT_H)
        # Every hit band is a full 28 px row (no half-clipped bottom row)
        for y0, y1, _idx in c.hits:
            self.assertEqual(y1 - y0, CP.PALETTE_ROW_H)
        # Also check a height that would half-clip the 4th item
        c2 = CP.render(items, "", 0, 0, pal, 1000, 360, 1.0, placeholder="Search tabs, agents and actions", palette=True)
        for y0, y1, _idx in c2.hits:
            self.assertEqual(y1 - y0, CP.PALETTE_ROW_H)

    def test_two_headings_in_a_row_need_room_for_their_first_row(self):
        items = [P._item("Tabs", "one"), dict(P._item("Sessions", "two"), section="Rex")]
        chrome = CP.PALETTE_HEAD_H + CP.PALETTE_BODY_PAD + CP.PALETTE_FOOT_H
        heights = {}
        for h in range(200, 330, 2):
            c = CP.render(items, "", 0, 0, dark_pal(), 900, h, 1.0, palette=True)
            heights.setdefault(len(c.hits), set()).add(round(c.height - chrome))
        self.assertEqual(sorted(heights), [1, 2])
        self.assertEqual(len(heights[1]), 1, heights)          # one row, or all of it: never a heading on its own



@unittest.skipIf(CP is None, "cairo/pango/rsvg not available")
class AboveTests(unittest.TestCase):
    def test_limit_list_to_height_below_opening_top_on_every_page(self):
        items = P.build([dict(id=i+1, title=f"Shell {i}", cwd="/demo", current=False,
                              panes=1, state="", agent="") for i in range(40)], [])
        for scale in (1, 1.375):
            for palette in (True, False):
                for index in (0, 20, 39):
                    card = CP.render(items, "", index, 0, dark_pal(), 1240, 800, scale,
                                     palette=palette, fixed_top=287)
                    self.assertLessEqual(287 + card.height, 800 - round(CP.MARGIN * scale))
                    self.assertIn(index, [i for _, _, i in card.hits])
                    self.assertTrue(all(end <= card.height for _, end, _ in card.hits))

    def test_menu_has_only_actions_and_fits_all_corners(self):
        import kittymux_pages as pages
        items = pages.tab(dict(id=1, title="Shell", muted=False))
        for scale in (1, 1.375):
            for x in (0, 799):
                for y in (0, 599):
                    c = CP.render(items, "", 0, 0, light_pal(), 800, 600, scale, menu=True)
                    self.assertEqual(len(c.hits), len(items))
                    self.assertEqual(c.hits[0][0], round(CP.MENU_PAD * scale))
                    self.assertAlmostEqual(c.hits[-1][1], c.height - round(CP.MENU_PAD * scale), delta=1)
                    import kittymux_above as above
                    left, top = above.position(800, 600, c.width, c.height, (x, y))
                    self.assertTrue(0 <= left <= 800 - c.width and 0 <= top <= 600 - c.height)
                    self.assertLessEqual(min(abs(left-x), abs(left+c.width-x)), 8)
                    self.assertLessEqual(min(abs(top-y), abs(top+c.height-y)), 8)


if __name__ == "__main__":
    unittest.main()
