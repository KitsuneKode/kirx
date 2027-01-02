import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_pages as pages


class RequestCard(unittest.TestCase):
    def test_wrapped_lines_are_marked_and_copied_without_the_mark(self):
        text = "One long line with  spaces\n  and a second"
        rows = [r for r in pages.request({"body": text}, width=12) if r.get("mono")]
        self.assertEqual([r["title"].startswith("↪") for r in rows], [r["continued"] for r in rows])
        self.assertTrue(any(r["continued"] for r in rows))
        import kittymux_request as request
        self.assertEqual(request.selected(rows, (0, 0), (len(rows)-1, len(rows[-1]["title"]))), text)
        self.assertEqual(request.selected(rows, (0, 3), (0, 0)), "One")

    def test_title_and_project_come_from_the_matching_tab(self):
        import kittymux_request as request
        tab = dict(title="Review changes", project="web", members=[dict(window_id=5, agent="codex")])
        window = dict(kitty_pid=12, tabs=[tab])
        doc = dict(windows=[dict(window, kitty_pid=7, tabs=[dict(tab, title="Wrong")]), window])
        event = dict(pid=12, w="5")
        result = request.identity(event, doc)
        self.assertEqual((result["tab"], result["project"], result["agent"]), ("Review changes", "web", "codex"))
        self.assertNotIn("tab", event)

    def test_waiting_split_is_named_after_its_own_row(self):
        import kittymux_request as request
        tab = dict(title="Redesign the pricing page", project="web", members=[
            dict(window_id=4, title="Redesign the pricing page", agent="claude", active=True),
            dict(window_id=5, title="データ移行の確認", agent="codex")])
        doc = dict(windows=[dict(kitty_pid=12, tabs=[tab])])
        result = request.identity(dict(pid=12, w="5"), doc)
        self.assertEqual((result["tab"], result["project"], result["agent"]), ("データ移行の確認", "web", "codex"))

    def test_first_paint_sets_the_anchor_before_a_drag_can_force_a_new_layout(self):
        from types import SimpleNamespace as NS
        from unittest.mock import Mock
        from tests.test_modal import _load_palette
        try:
            import kittymux_cardpx as cp
        except (ImportError, ValueError):
            self.skipTest("no pixel renderer")
        pk = _load_palette()
        for scale, height in ((1, 19), (4/3, 25)):
            with self.subTest(scale=scale):
                ui = pk.Palette("request", dict(tab="Test", agent="codex", body="Select this\nsecond line", pid=12, w="5"))
                ui.write, ui.flush, ui._image, ui.cmd = Mock(), Mock(), Mock(), Mock()
                ui.pal = pk.T.from_colors(dict(background=0, foreground=0xffffff))
                ui.px, ui.font_pt, ui.viewport = True, 10.5, [1560, 1100, scale, 0, 0]
                ui.screen_size = NS(cell_width=8, cell_height=height)
                ui.redraw = ui.draw_screen  # paint between mouse events, never coalesce them
                ui._rebuild()
                def event(kind, i, pos):
                    _, y, _ = ui.hits[i]
                    ui.on_mouse_event(NS(pixel_x=ui.shown[i]["edges"][pos], pixel_y=y-1, type=NS(name=kind), buttons=1))
                event("PRESS", 0, 0)
                event("MOVE", 1, 6)
                event("RELEASE", 1, 6)
                ui.cmd.write_to_clipboard.assert_called_once_with("Select this\nsecond", use_primary=True)
