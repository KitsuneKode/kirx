import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_topbar as top  # noqa: E402


class TopBar(unittest.TestCase):
    def test_bounds_and_follow(self):
        for width in (480, 600, 1240, 2560):
            for count in (1, 2, 7, 16, 100):
                for active in (0, count // 2, count - 1):
                    strip = top.plan(width, count, active)
                    self.assertLessEqual(strip.start, active)
                    self.assertLess(active, strip.start + strip.shown)
                    self.assertLessEqual(strip.end, width - 90)
                    self.assertGreaterEqual(strip.step, 42)
                    self.assertLessEqual(strip.step, 240)

    def test_paging_clamps_and_keeps_geometry(self):
        a = top.plan(480, 50, 0)
        b = top.plan(480, 50, 0, 100)
        self.assertEqual(b.start + b.shown, 50)
        self.assertEqual(a, b._replace(start=0))
        self.assertEqual(top.plan(480, 50, 0, -1), a)

    def test_pixel_hits_and_release_slop(self):
        frame = top.Frame(top.plan(480, 20, 0), ((9, 166, 222),), 640, 500, 52, 4/3, 20)
        self.assertEqual(frame.at(178, 499), ("", 0))
        self.assertEqual(frame.at(178, 500), ("tab", 9))
        self.assertEqual(frame.at(178, 551), ("tab", 9))
        self.assertEqual(frame.at(209, 526), ("close", 9))
        self.assertEqual(frame.at(209, 551), ("tab", 9))
        self.assertEqual(frame.at(209, 552), ("", 0))
        for x, action in [(28, "sidebar"), (532, "search"), (572, "activity"), (612, "new")]:
            self.assertEqual(frame.at(x, 526), (action, 0))

    def test_version_and_encoder_gates(self):
        from unittest.mock import patch
        import tempfile
        import kittymux_layout as layout
        import kittymux_cards as cards
        with tempfile.TemporaryDirectory() as state, patch.object(layout, "_read_conf_state", return_value=("font_size 11", True)), \
                patch.object(layout, "_pxbar_on", return_value=True), patch.object(cards, "available", return_value=False):
            for version in ((0, 49, 1), (0, 51, 1)):
                self.assertEqual(layout.horizontal_conf(layout.Layout("top"), version, state, True, "fallback"), "fallback")
            with patch.object(top, "config", return_value="drawn"):
                for version in ((0, 49, 2), (0, 50, 0), (0, 51, 2)):
                    self.assertEqual(layout.horizontal_conf(layout.Layout("bottom"), version, state, True, "fallback"), "fallback")
                for edge in ("left", "right"):
                    self.assertEqual(layout.horizontal_conf(layout.Layout(edge), (0, 51, 1), state, True, "fallback"), "fallback")
                self.assertEqual(layout.horizontal_conf(layout.Layout("top"), (0, 51, 1), state, False, "fallback"), "fallback")

    def test_single_tab_and_drawn_states(self):
        import kittymux_cards as cards
        if not cards.available():
            self.skipTest("optional PNG encoder unavailable")
        try:
            import kittymux_barpx as bar
        except (ImportError, ValueError):
            self.skipTest("optional graphics unavailable")
        import kittymux_theme as theme
        import kittymux_paint as paint
        from io import BytesIO
        self.assertIn("tab_bar_min_tabs 1", top.config("", "11", False))
        self.assertIn("tab_bar_min_tabs 2", top.config("", "11", True))
        pal = theme.from_colors({"background": 0x111111, "foreground": 0xeeeeee})
        item = top.Item(7, "A long title " * 20, "web", "shell", "", True, "")
        resources = paint.Resources()
        for scale, alpha in ((1, 1), (4/3, .85)):
            pictures = []
            for state in ("idle", "working", "waiting", "error", "done"):
                png = top.render([item._replace(state=state)], top.plan(480, 1, 0), pal, round(480*scale), 0,
                                 round(39*scale), scale, alpha, resources)
                pic = bar.cairo.ImageSurface.create_from_png(BytesIO(png))
                pictures.append(bytes(pic.get_data()))
            self.assertEqual(len(set(pictures)), 5)
            for pixels in pictures[1:]:
                for i in range(0, len(pixels), pic.get_stride()):
                    x = i + 4 * round(139*scale)
                    end = i + 4 * round(380*scale)  # Activity has its own needs-you dot.
                    self.assertTrue(pixels[x:end] == pictures[0][x:end])

    def test_published_rows_report_guard_and_lapse(self):
        from types import SimpleNamespace as NS
        from unittest.mock import Mock, patch

        class Bar:
            is_vertical = False
            laid_out_once = True
            screen = Mock()
            _update_edge_defaults = Mock(return_value=False)

            def update(self, data):
                raise AssertionError("unexpected fallback")

        bar = Bar()
        row = top.Item(1, "Build", "web", "shell", "working", True, "Close? Press again")
        dump = Mock()
        modules = {"kitty.tab_bar": NS(TabBar=Bar), "kitty.window": NS(Window=object),
                   "kitty.fast_data_types": NS(get_options=lambda: NS(custom_shaders=()))}
        with patch.dict(sys.modules, modules), patch.object(top, "publish", return_value=True):
            top.install(None, None, None, None, self.fail, dump)
            for ask in (row.ask, ""):
                bar._kirx_signature = ((row._replace(ask=ask),),)
                bar.update([row])
                dump.assert_called_with(1, title="Build", alert=ask)
