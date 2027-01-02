"""A request that waits in the card: it wraps to the room there is, and again when that changes."""
import json
import sys
import types
import unittest
from unittest import mock
from unittest.mock import MagicMock

from tests.test_modal import _load_palette


class RequestFitTests(unittest.TestCase):
    """Allow and Deny are offered only for a request you can see all of, so the check uses the scale the card is drawn at."""

    def palette(self, pk, place, font_pt=14.5):
        p = pk.Palette("request", {"id": "1", "body": "run it", "pid": 1, "w": "1"})
        p.px, p.font_pt, p.pal = True, font_pt, None
        p.screen_size = types.SimpleNamespace(cols=80, rows=24, cell_width=11, cell_height=25, width=880, height=600)
        self.drawn = []
        p._draw_px = lambda page, keys, note: self.drawn.append(p._scale())
        p.flush = lambda: None
        pk._window_placement = lambda w: place[0]
        return p

    def test_the_fit_is_checked_at_the_scale_it_is_drawn_and_again_when_that_changes(self):
        try:
            import kittymux_cardpx as CP
        except (ImportError, ValueError):
            self.skipTest("no cairo")
        from unittest.mock import patch
        pk = _load_palette()
        place = [(0, 0, 1.0)]
        p = self.palette(pk, place)
        with patch.object(pk.PG, "request", return_value=[]) as req:
            p._rebuild()
            for scale in (1.0, 2.0):
                place[0] = (0, 0, scale)
                p.draw_screen()                                   # a plain redraw: nothing was typed or resized
                s = CP.scale_for(25, font_pt=14.5, display_scale=scale)
                self.assertEqual(self.drawn[-1], s)
                self.assertEqual(req.call_args.args[1:3], (CP.mono_columns(880 / s), CP.list_room(600 / s)))
            calls = req.call_count
            p.draw_screen()
            self.assertEqual(req.call_count, calls)               # nothing moved: nothing is wrapped again

    def test_a_card_the_painter_refuses_to_draw_is_text(self):
        try:
            import kittymux_cardpx as CP
        except (ImportError, ValueError):
            self.skipTest("no painter")
        from unittest.mock import patch
        import kittymux_theme as T
        pk = _load_palette()
        p = self.palette(pk, [(0, 0, 1.0)])
        del p._draw_px
        p.pal, cells = T.from_colors({"background": 0, "foreground": 0xFFFFFF}), []
        p._draw_cells = lambda *args: cells.append(args)
        with patch.object(pk.PG, "request", return_value=[]), patch.object(CP, "render", side_effect=CP.dp.Error("no")) as render:
            p._rebuild()
            p.draw_screen()
        self.assertEqual((p.px, len(cells), render.call_count), (False, 2, 1))

    def test_a_floating_card_the_painter_refuses_asks_kitty_to_show_it_as_text(self):
        """Kitty keeps the layer hidden until it knows the picture's size. Text has none, so an unseen card would hold the keyboard."""
        try:
            import kittymux_cardpx as CP
        except (ImportError, ValueError):
            self.skipTest("no painter")
        from base64 import b85decode
        from unittest.mock import patch
        import kittymux_theme as T
        for first in (True, False):                               # no painter at all, or one that refuses this picture
            with self.subTest(px=first):
                pk = _load_palette()
                p = self.palette(pk, [(0, 0, 1.0)])
                del p._draw_px
                p.px, p.viewport, p.pal = first, [880, 600, 1.0, 0, 0], T.from_colors({"background": 0, "foreground": 0xFFFFFF})
                wrote, cells, rooms = [], [], []
                p.write, p._draw_cells = wrote.append, lambda *args: cells.append(p.room)
                with patch.object(pk.PG, "request", side_effect=lambda *a, **kw: rooms.append(a[1:3]) or []), patch.object(CP, "render", side_effect=CP.dp.Error("no")):
                    p._rebuild()
                said = [json.loads(b85decode(w.split("|", 1)[1].removesuffix("\x1b\\"))) for w in wrote if "kitten-result" in w]
                self.assertEqual((said, p.viewport, p.px), (["text"], None, False))
                self.assertEqual(cells, [p._request_room()])      # wrapped for the cells it is drawn in, already the first time
                self.assertEqual(rooms[-1], p._request_room())

    def test_a_layer_whose_card_is_text_is_an_ordinary_overlay_again(self):
        from unittest.mock import patch
        import kittymux_above as above
        kitty = MagicMock()
        boss, origin, tab = MagicMock(mouse_handler=None, current_visual_select=None), MagicMock(destroyed=False, is_visible_in_layout=False), MagicMock()
        seen = []
        overlay = types.SimpleNamespace(
            id=2, os_window_id=1, tab_id=1, destroyed=False, is_focused=True, is_visible_in_layout=True, geometry="pane", show_title_bar=True, kitten_result="text",
            tabref=lambda: tab, set_title=lambda t: None, add_kitten_result_processor=lambda f: None, actions_on_focus_change=[], actions_on_removal=[],
            watchers=MagicMock(), set_visible_in_layout=lambda v: None, set_geometry=lambda g: seen.append((g, overlay.show_title_bar)), update_effective_padding=MagicMock())
        with patch.dict(sys.modules, {"kitty.fast_data_types": kitty}), patch.object(above, "viewport", return_value=(880, 600, 1.0, 0, 0)):
            layer = above.Layer(boss, origin, overlay, (880, 600, 1.0, 0, 0), None)
            self.assertEqual(boss.mouse_handler, layer.mouse)
            overlay.show_title_bar = True                         # as kitty's layout says for an ordinary pane
            layer.frame(overlay, "text")
            self.assertIsNone(overlay.kitten_result)
            self.assertFalse(overlay._kirx_above)
            self.assertIsNone(boss.mouse_handler)
            tab.relayout.assert_called_once()
            kitty.update_window_visibility.assert_called_with(1, 1, 2, True)
            kitty.reset_mock()
            overlay.set_geometry("moved")
            layer.focus(overlay, True)
            self.assertEqual((seen[-1], boss.mouse_handler), (("moved", True), None))
            kitty.set_window_render_data.assert_not_called()
