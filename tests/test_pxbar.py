"""The pixel tab bar's glue: clicks land on the tab drawn under the pointer, never on the blank cells beneath it."""
import kmx_tmp  # noqa: F401  (temp dirs made here are removed at exit)
import os
import re
import sys
import tempfile
import types
import unittest
from collections import namedtuple

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import kittymux_agents as A  # noqa: E402
import kittymux_barsize as BS  # noqa: E402
import kittymux_pxbar as PX  # noqa: E402

Hit = namedtuple("Hit", "kind y0 y1 tab_id project")
Geom = namedtuple("Geom", "left top right bottom")


def bar(osw=7):
    return types.SimpleNamespace(is_vertical=True, os_window_id=osw, window_geometry=Geom(0, 0, 300, 900))


class ClickMappingTest(unittest.TestCase):
    def setUp(self):
        self._saved = dict(PX._S.windows)
        PX._S.windows.clear()
        PX._S.windows[7] = {"sig": None, "right": 300, "hits": (
            Hit("header", 0, 40, 0, ""), Hit("group", 40, 64, 0, "rice"),
            Hit("tab", 64, 110, 11, ""), Hit("tab", 110, 142, 12, ""))}

    def tearDown(self):
        PX._S.windows.clear()
        PX._S.windows.update(self._saved)

    def test_a_row_maps_to_its_tab_whatever_cell_is_under_it(self):
        self.assertEqual(BS.pxbar_tab_at(bar(), 100, 80), 11)
        self.assertEqual(BS.pxbar_tab_at(bar(), 100, 141), 12)

    def test_header_label_and_empty_space_activate_nothing(self):
        for y in (10, 50, 500):
            self.assertEqual(BS.pxbar_tab_at(bar(), 100, y), 0)

    def test_without_a_picture_kitty_answers(self):
        self.assertIsNone(BS.pxbar_tab_at(bar(osw=8), 100, 80))

    def test_a_horizontal_bar_is_left_to_kitty(self):
        b = bar()
        b.is_vertical = False
        self.assertIsNone(BS.pxbar_tab_at(b, 100, 80))

    def test_the_wrapper_uses_the_picture_first(self):
        calls = []
        wrapped = BS.make_tab_id_at(lambda self, x, y: calls.append((x, y)) or 99)
        self.assertEqual(wrapped(bar(), 100, 80), 11)
        self.assertEqual(calls, [])


class CloseCrossTest(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        self._cross = patch.object(PX, "cross_shown", return_value=True)
        self._cross.start()
        self.addCleanup(self._cross.stop)
        self._saved = dict(PX._S.windows)
        PX._S.windows.clear()
        sig = ((), None, 300, 900, 1.0, "")
        PX._S.windows[7] = {"sig": sig, "right": 300, "hits": (Hit("tab", 64, 110, 11, ""), Hit("group", 110, 134, 0, "dots"))}

    def tearDown(self):
        PX._S.windows.clear()
        PX._S.windows.update(self._saved)

    def test_the_cross_is_the_row_end_in_its_first_line(self):
        self.assertEqual(PX.close_hit(7, 290, 70), 11)
        self.assertEqual(PX.close_hit(7, 270, 95), 11)

    def test_the_title_and_the_second_line_are_not_the_cross(self):
        self.assertEqual(PX.close_hit(7, 120, 70), 0)
        self.assertEqual(PX.close_hit(7, 290, 100), 0)

    def test_a_label_has_no_cross(self):
        self.assertEqual(PX.close_hit(7, 290, 120), 0)

    def test_without_the_shader_there_is_no_cross_to_click(self):
        from unittest.mock import patch
        with patch.object(PX, "cross_shown", return_value=False):
            self.assertEqual(PX.close_hit(7, 290, 70), 0)

    def test_opened_groups_are_forgotten_once_their_tabs_are_gone(self):
        saved = set(PX._S.expanded)
        try:
            PX._S.expanded.clear()
            PX._S.expanded.update({"dots", "gone", "rice"})
            PX.prune_expanded(["rice", "dots", "kittymux"])
            self.assertEqual(PX.expanded(), frozenset({"rice", "dots"}))
        finally:
            PX._S.expanded.clear()
            PX._S.expanded.update(saved)

    def test_a_group_label_click_opens_and_closes_it(self):
        saved = set(PX._S.expanded)
        try:
            PX._S.expanded.clear()
            PX.toggle_group("dots")
            self.assertEqual(PX.expanded(), frozenset({"dots"}))
            PX.toggle_group("dots")
            self.assertEqual(PX.expanded(), frozenset())
        finally:
            PX._S.expanded.clear()
            PX._S.expanded.update(saved)


class ToolMarksTest(unittest.TestCase):
    def test_every_tool_mark_is_a_real_icon(self):
        icons = os.path.join(os.path.dirname(__file__), "..", "assets", "icons")
        for tool, mark in A.TOOL_MARKS.items():
            self.assertTrue(os.path.exists(os.path.join(icons, f"{mark}.svg")), (tool, mark))

    def test_every_tool_with_a_mark_is_a_tool_the_bar_recognises(self):
        self.assertLessEqual(set(A.TOOL_MARKS), set(A.TOOLS))




class CrossShownTest(unittest.TestCase):
    def test_the_cross_follows_the_running_shaders(self):
        on = types.SimpleNamespace(custom_shaders=("/x/assets/shaders/kittymux-pxbar.pipeline",))
        off = types.SimpleNamespace(custom_shaders=("/x/kittymux-cards.pipeline",))
        self.assertTrue(PX.cross_shown(on))
        self.assertFalse(PX.cross_shown(off))
        self.assertFalse(PX.cross_shown(types.SimpleNamespace()))


class BackgroundTest(unittest.TestCase):
    def test_turning_the_picture_off_brings_back_the_configured_image(self):
        opts = types.SimpleNamespace(background_image="/home/u/wall.png", background_image_layout="scaled")
        self.assertEqual(PX.configured_background(opts), ("/home/u/wall.png", "scaled"))

    def test_kitty_0_51_gives_the_configured_image_as_a_tuple(self):
        # kitty 0.51's background_image is tuple[str, ...] (kitty itself reads [0]): str() of the tuple was passed as a path
        opts = types.SimpleNamespace(background_image=("/home/u/wall.png",), background_image_layout="tiled")
        self.assertEqual(PX.configured_background(opts), ("/home/u/wall.png", "tiled"))
        self.assertEqual(PX.configured_background(types.SimpleNamespace(background_image=())), (None, None))
        self.assertEqual(PX.configured_background(types.SimpleNamespace(background_image=("none",))), (None, None))

    def test_no_configured_image_clears(self):
        for v in (None, "", "none"):
            self.assertEqual(PX.configured_background(types.SimpleNamespace(background_image=v)), (None, None))

    def test_a_bar_that_left_the_left_edge_drops_its_picture_and_hit_bands(self):
        from unittest.mock import patch
        saved = dict(PX._S.windows)
        try:
            PX._S.windows[9] = {"sig": None, "right": 300, "hits": ()}
            with patch.object(PX, "metrics", return_value=None), patch.object(PX, "clear", wraps=PX.clear) as cl, \
                    patch.dict(sys.modules, {"kitty.fast_data_types": types.SimpleNamespace(
                        get_boss=lambda: types.SimpleNamespace(set_background_image=lambda *a, **k: None),
                        get_options=lambda: types.SimpleNamespace(), mark_os_window_dirty=lambda *_: None, wakeup_main_loop=lambda: None)}):
                self.assertFalse(PX.publish(9, (), None))
            cl.assert_called_once_with(9)
            self.assertFalse(PX.active(9))
        finally:
            PX._S.windows.clear()
            PX._S.windows.update(saved)


class HiddenBarRedrawTest(unittest.TestCase):
    """2026-11-20, the owner's screen: one tab left under `tab_bar_min_tabs 2`, kitty hid the bar, and the rail stayed behind
    the terminal's text. kitty still runs the bar's draw while it is hidden, and its geometry is the last one laid out, so
    every redraw put the picture back right after the visibility hook took it away."""
    def fdt(self, tm):
        return types.SimpleNamespace(
            get_boss=lambda: types.SimpleNamespace(os_window_map={4: tm}),
            get_os_window_size=lambda _osw: {"framebuffer_height": 900, "xscale": 1.0})

    def tm(self, **kw):
        bar = types.SimpleNamespace(window_geometry=types.SimpleNamespace(left=0, right=82, bottom=900))
        return types.SimpleNamespace(tab_bar=bar, tab_bar_hidden=kw.get("hidden", False), tab_bar_should_be_visible=kw.get("visible", True))

    def test_a_shown_bar_has_metrics(self):
        from unittest.mock import patch
        with patch.dict(sys.modules, {"kitty.fast_data_types": self.fdt(self.tm())}):
            self.assertEqual(PX.metrics(4), (82, 900, 1.0))

    def test_a_hidden_bar_has_none_so_publish_takes_the_picture_away(self):
        from unittest.mock import patch
        for kw in ({"visible": False}, {"hidden": True}):
            with patch.dict(sys.modules, {"kitty.fast_data_types": self.fdt(self.tm(**kw))}):
                self.assertIsNone(PX.metrics(4), kw)


class HiddenBarWaveTest(unittest.TestCase):
    def test_a_hidden_bar_never_starts_the_loader(self):
        # publish fired kmx-wave-on (kitty then redraws at 15 fps) before it found the bar hidden, then clear fired it off:
        # an on/off pair on every scanner pass while an agent worked in a window whose bar was hidden
        from unittest.mock import patch
        import kittymux_groups as G
        fired = []
        saved = dict(PX._S.wave)
        try:
            PX._S.wave.clear()
            groups = G.group([G.Row(1, "t", "p", state="working")])
            with patch.object(PX, "metrics", return_value=None), patch.object(PX, "cross_shown", return_value=True), \
                    patch.object(PX, "wave", side_effect=lambda osw, on, fire=None: fired.append(on)), \
                    patch.dict(sys.modules, {"kitty.fast_data_types": types.SimpleNamespace(
                        get_boss=lambda: types.SimpleNamespace(os_window_map={6: None}))}):
                for _ in range(3):
                    PX.publish(6, groups, None)
            self.assertNotIn(True, fired)
        finally:
            PX._S.wave.clear(); PX._S.wave.update(saved)


class DividerFirstTest(unittest.TestCase):
    def _press(self, in_divider):
        from unittest.mock import patch
        fdt = types.SimpleNamespace(GLFW_PRESS=1, GLFW_RELEASE=0, get_boss=lambda: None)
        tm = types.SimpleNamespace(os_window_id=7)
        BS._S.px_down = None
        with patch.dict(sys.modules, {"kitty.fast_data_types": fdt}), patch.object(PX, "active", return_value=True), \
                patch.object(PX, "close_hit", return_value=11), patch.object(PX, "band_at", return_value=None), \
                patch.object(BS, "_in_divider", return_value=in_divider):
            return BS._pxbar_click(tm, 298, 70, 1), BS._S.px_down

    def test_a_press_in_the_resize_zone_is_the_divider_not_the_cross(self):
        self.assertEqual(self._press(True), (False, None))

    def test_a_press_on_the_cross_outside_the_zone_arms_the_close(self):
        self.assertEqual(self._press(False), (True, ("close", 11)))


class ViewportFollowTest(unittest.TestCase):
    """The picture shows 10 rows here (a fake renderer): the active tab is always in view, a page click scrolls, and the
    view follows the active tab again once you change tab."""
    def setUp(self):
        from unittest.mock import patch
        import kittymux_groups as G
        self.G = G
        self.saved = (dict(PX._S.windows), dict(PX._S.view))
        PX._S.windows.clear()
        PX._S.view.clear()

        def fake_render(groups, pal, width, height, scale, host, resources, start, alpha=1.0, card=False):
            total = sum(len(g.rows) for g in groups)
            start = max(0, min(start, total - 1))
            shown = min(10, total - start)
            return types.SimpleNamespace(png=b"", hits=(), start=start, shown=shown, total=total)
        fdt = types.SimpleNamespace(get_boss=lambda: types.SimpleNamespace(set_background_image=lambda *a, **k: None),
                                    mark_os_window_dirty=lambda *_: None, wakeup_main_loop=lambda: None)
        bp = types.SimpleNamespace(render=fake_render)
        for p in (patch.object(PX, "metrics", return_value=(300, 900, 1.0)), patch.object(PX, "_resources", return_value=None),
                  patch.dict(sys.modules, {"kitty.fast_data_types": fdt, "kittymux_barpx": bp})):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        PX._S.windows.clear(); PX._S.windows.update(self.saved[0])
        PX._S.view.clear(); PX._S.view.update(self.saved[1])

    def groups(self, active):
        return self.G.group([self.G.Row(tab_id=i, title="t", project="p", active=(i == active)) for i in range(1, 41)],
                            collapse_after=99)

    def test_the_active_tab_is_scrolled_into_view(self):
        PX.publish(3, self.groups(35), None)
        self.assertEqual(PX._S.view[3]["start"], 27)          # rows 28..37: the active 35th with two more under it

    def test_a_page_click_scrolls_and_stays_until_you_change_tab(self):
        PX.publish(3, self.groups(5), None)
        self.assertEqual(PX._S.view[3]["start"], 0)
        PX.page(3, 1)
        PX.publish(3, self.groups(5), None)
        self.assertEqual(PX._S.view[3]["start"], 9)           # a page is the rows shown less one, so one row carries over
        PX.publish(3, self.groups(2), None)
        self.assertEqual(PX._S.view[3]["start"], 0)           # you went to tab 2 (row index 1): back in view, one row of context above

    def test_paging_a_list_that_fits_does_nothing_and_never_runs_past_the_end(self):
        # Fable on #59: leader . paged 6 of 6 shown tabs to "↑ 5 above" and one row
        PX._S.windows[4] = {"shown": 6, "total": 6}
        PX._S.view[4] = {"start": 0, "user": False, "active": 1}
        PX.page(4, 1)
        self.assertEqual((PX._S.view[4]["start"], PX._S.view[4]["user"]), (0, False))
        PX._S.windows[4] = {"shown": 10, "total": 25}
        for _ in range(5):
            PX.page(4, 1)
        self.assertEqual(PX._S.view[4]["start"], 15)          # the last full page, not one row at the bottom

    def test_folding_back_touches_only_this_windows_groups(self):
        # Fable on #59: leader f folded back every window's opened groups, not only the ones this window's bar shows
        from unittest.mock import patch
        import types as T
        saved = set(PX._S.expanded)
        self.addCleanup(lambda: (PX._S.expanded.clear(), PX._S.expanded.update(saved)))
        PX._S.expanded.clear(); PX._S.expanded.update({"here", "elsewhere"})
        drawn = [T.SimpleNamespace(project="here", hidden=False)]
        with patch.object(PX, "drawn_groups", return_value=drawn):
            self.assertTrue(PX.toggle_folds(4))
        self.assertEqual(PX._S.expanded, {"elsewhere"})

    def test_clearing_the_picture_forgets_the_view(self):
        PX.publish(3, self.groups(35), None)
        PX.clear(3)
        self.assertNotIn(3, PX._S.view)


class UiScaleTest(unittest.TestCase):
    """The bar's type and geometry follow the terminal font (2026-11-12: a fixed 13 px title read small and out of place
    beside the owner's 14.5 pt terminal font)."""

    def test_the_title_tracks_the_terminal_font(self):
        self.assertEqual(PX.ui_scale(None), 1.0)                 # unknown: as designed
        self.assertEqual(PX.ui_scale(10.0), 1.0)                  # a small font never shrinks the bar below its design
        k = PX.ui_scale(14.5)                                     # 14.5 pt = 19.3 px: a ~16 px title
        self.assertAlmostEqual(13 * k, 16.0, delta=0.6)
        self.assertEqual(PX.ui_scale(40.0), 1.5)                  # clamped: a huge font never eats the terminal

    def test_publish_renders_at_the_scaled_size(self):
        from unittest.mock import patch
        seen = {}

        def fake_render(groups, pal, width, height, scale, host, resources, start, alpha=1.0, card=False):
            seen.update(width=width, height=height, scale=scale)
            return types.SimpleNamespace(png=b"", hits=(), start=0, shown=1, total=1)
        fdt = types.SimpleNamespace(get_boss=lambda: types.SimpleNamespace(set_background_image=lambda *a, **k: None),
                                    mark_os_window_dirty=lambda *_: None, wakeup_main_loop=lambda: None)
        import kittymux_groups as G
        saved = (dict(PX._S.windows), dict(PX._S.view))
        self.addCleanup(lambda: (PX._S.windows.clear(), PX._S.windows.update(saved[0]), PX._S.view.clear(), PX._S.view.update(saved[1])))
        with patch.object(PX, "metrics", return_value=(320, 900, 1.0)), patch.object(PX, "_resources", return_value=None), \
                patch.object(PX, "font_points", return_value=14.5), \
                patch.dict(sys.modules, {"kitty.fast_data_types": fdt, "kittymux_barpx": types.SimpleNamespace(render=fake_render)}):
            PX.publish(9, G.group([G.Row(tab_id=1, title="t", project="p", active=True)]), None)
        k = round(PX.ui_scale(14.5) * 8) / 8                      # eighths: the picture's scale run (8 x scale px) encodes it exactly,
        self.assertEqual(seen["scale"] * 8, int(seen["scale"] * 8))   # so the shaders decode the same scale (CodeRabbit on #29)
        self.assertAlmostEqual(seen["scale"], k)
        self.assertAlmostEqual(seen["width"], 320 / k)
        self.assertAlmostEqual(seen["height"], 900 / k)


    def test_publish_draws_the_frame_the_card_switch_chose_and_redraws_when_it_flips(self):
        from unittest.mock import patch
        cards = []

        def fake_render(groups, pal, width, height, scale, host, resources, start, alpha=1.0, card=False):
            cards.append(card)
            return types.SimpleNamespace(png=b"", hits=(), start=0, shown=1, total=1)
        fdt = types.SimpleNamespace(get_boss=lambda: types.SimpleNamespace(set_background_image=lambda *a, **k: None),
                                    mark_os_window_dirty=lambda *_: None, wakeup_main_loop=lambda: None)
        import kittymux_groups as G
        saved = (dict(PX._S.windows), dict(PX._S.view))
        self.addCleanup(lambda: (PX._S.windows.clear(), PX._S.windows.update(saved[0]), PX._S.view.clear(), PX._S.view.update(saved[1])))
        groups = G.group([G.Row(tab_id=1, title="t", project="p", active=True)])
        with patch.object(PX, "metrics", return_value=(80, 900, 1.0)), patch.object(PX, "_resources", return_value=None), \
                patch.object(PX, "font_points", return_value=None), \
                patch.dict(sys.modules, {"kitty.fast_data_types": fdt, "kittymux_barpx": types.SimpleNamespace(render=fake_render)}):
            with patch.object(PX, "card_on", return_value=False):
                self.assertTrue(PX.publish(9, groups, None))
                self.assertFalse(PX.publish(9, groups, None))         # nothing changed: no redraw
            with patch.object(PX, "card_on", return_value=True):
                self.assertTrue(PX.publish(9, groups, None))          # the switch flipped: the rail is drawn for the card
        self.assertEqual(cards, [False, True])

class RowEndSlotTest(unittest.TestCase):
    """The × replaces the end mark in ITS slot (2026-11-12: on a two-line row the × sat 8 px below the working wave, with the
    wave's top still showing above it). The picture, the wave shader and the hover shader agree on the line's centre, and the
    hover shader's y grows UP, so the top line is the max of the two candidates, never the min."""

    def src(self, name):
        with open(os.path.join(os.path.dirname(__file__), "..", "assets", "shaders", name), encoding="utf-8") as f:
            return f.read()

    def test_one_slot_for_the_mark_and_the_cross(self):
        import inspect
        import kittymux_barpx as bp
        self.assertIn("title_cy = y + (15 if row.meta else h / 2)", inspect.getsource(bp))
        self.assertIn("static const float CY = 15.0;", self.src("kittymux-pxwave.slang"))
        hover = self.src("kittymux-pxbar.slang")
        self.assertIn("cy = max(y1 - 15.0 * sc, (y0 + y1) * 0.5)", hover)
        self.assertNotIn("cy = min(y1 - 15.0 * sc", hover)


class GlassTest(unittest.TestCase):
    def test_the_sidebar_is_a_little_denser_than_the_terminal(self):
        self.assertEqual(PX.glass_alpha(1.0), 1.0)
        self.assertEqual(PX.glass_alpha(0.85), 0.902)
        self.assertGreater(PX.glass_alpha(0.6), 0.6)
        self.assertEqual(PX.glass_alpha("bogus"), 1.0)


class ActionsTest(unittest.TestCase):
    def test_collapse_toggles_and_the_others_run_their_keys_action(self):
        from unittest.mock import patch
        tm = types.SimpleNamespace(active_tab=None)
        ran = []
        boss = types.SimpleNamespace(combine=lambda action, window_for_dispatch=None: ran.append(action))
        with patch.object(BS, "_toggle_collapsed") as tog, \
                patch.dict(sys.modules, {"kitty.fast_data_types": types.SimpleNamespace(get_boss=lambda: boss)}):
            for name in ("collapse", "search", "palette", "inbox", "waiting", "usage", "keys", "nothing"):
                BS._px_action(tm, name)
        tog.assert_called_once_with(tm)
        self.assertEqual(len(ran), 6)
        self.assertTrue(ran[0].startswith("kitten ") and ran[0].endswith("python/modal-kit.py palette"))
        self.assertTrue(any("mux-agents.sh --next-waiting" in a for a in ran))
        self.assertNotIn("@KITTYMUX_HOME@", " ".join(ran))

    def test_every_control_names_a_chord_the_template_maps(self):
        tpl = open(os.path.join(os.path.dirname(__file__), "..", "kittymux-keys.conf.tpl"), encoding="utf-8").read()
        for name, chord in BS.PX_CONTROL_KEYS.items():
            self.assertTrue(BS.mapped_action(chord, tpl, "/h"), f"{name}: {chord} is not mapped in kittymux-keys.conf.tpl")

    def test_the_footer_shows_the_palette_s_real_chord(self):
        import kittymux_barpx as BP
        self.assertEqual(BS.PX_CONTROL_KEYS["palette"], "ctrl+alt+shift+space")
        self.assertEqual(BP.PALETTE_CHORD, "⌃⌥⇧ Space")

    def test_a_control_band_wins_in_the_runtime_too(self):
        Ctl = namedtuple("Ctl", "kind y0 y1 tab_id project x0 x1")
        saved = dict(PX._S.windows)
        try:
            PX._S.windows[5] = {"sig": None, "right": 300, "hits": (
                Ctl("header", 0, 40, 0, "", 0, 0), Ctl("act", 4, 36, 0, "collapse", 260, 290))}
            self.assertEqual(PX.band_at(5, 270, 20).project, "collapse")
            self.assertEqual(PX.band_at(5, 100, 20).kind, "header")
        finally:
            PX._S.windows.clear(); PX._S.windows.update(saved)


class WaveTest(unittest.TestCase):
    """The working mark stays still: wants_wave is False, kmx-wave-on never fires, and pipelines stay at animation_step 0."""
    def setUp(self):
        self.saved = dict(PX._S.wave)
        PX._S.wave.clear()

    def tearDown(self):
        PX._S.wave.clear(); PX._S.wave.update(self.saved)

    def groups(self, *states, muted=False):
        import kittymux_groups as G
        return G.group([G.Row(tab_id=i, title="t", project="p", state=s, muted=muted) for i, s in enumerate(states, 1)])

    def test_it_never_requests_wave_animation(self):
        self.assertFalse(PX.wants_wave(self.groups("idle", "working"), True, True))
        self.assertFalse(PX.wants_wave(self.groups("idle", "done"), True, True))
        self.assertFalse(PX.wants_wave(self.groups("working"), False, True))
        self.assertFalse(PX.wants_wave(self.groups("working"), True, False))
        self.assertFalse(PX.wants_wave(self.groups("working", muted=True), True, True))

    def test_wave_never_fires_on_and_stops_only_when_previously_on(self):
        fired = []
        f = lambda name, osw: fired.append((name, osw))
        self.assertFalse(PX.wave(4, True, fire=f))
        self.assertFalse(PX.wave(4, False, fire=f))
        PX._S.wave[4] = True
        self.assertTrue(PX.wave(4, False, fire=f))
        self.assertFalse(PX.wave(4, False, fire=f))
        self.assertEqual(fired, [("kmx-wave-off", 4)])

    def test_the_pipelines_drop_animation_step_66_and_pxwave(self):
        shaders = os.path.join(os.path.dirname(__file__), "..", "assets", "shaders")
        for name in ("kittymux-pxbar.pipeline", "kittymux-pxbar-card.pipeline", "kittymux-pxbar-compact.pipeline"):
            pl = open(os.path.join(shaders, name), encoding="utf-8").read()
            self.assertNotIn("animation_step 66", pl, name)
            self.assertNotIn("kmx-wave-on", pl, name)
            self.assertNotIn("kmx-wave-off", pl, name)
            self.assertNotIn("kittymux-pxwave", pl, name)
            steps = [int(m.group(1)) for m in re.finditer(r"animation_step\s+(\d+)", pl)]
            self.assertEqual(steps, [0], (name, steps))


class HiddenBarTest(unittest.TestCase):
    """tab_bar_min_tabs 2 and one tab left: kitty hides the bar and stops drawing it; the picture must go with it."""
    def test_a_hidden_bar_drops_its_picture(self):
        from unittest.mock import patch
        for hidden, visible, cleared in ((False, False, True), (True, True, True), (False, True, False)):
            tm = types.SimpleNamespace(os_window_id=7, tab_bar_hidden=hidden, tab_bar_should_be_visible=visible)
            with patch.object(PX, "active", return_value=True), patch.object(PX, "clear") as cl:
                BS.pxbar_after_layout(tm)
            self.assertEqual(cl.called, cleared, (hidden, visible))

    def test_no_picture_nothing_to_do(self):
        from unittest.mock import patch
        tm = types.SimpleNamespace(os_window_id=7, tab_bar_hidden=False, tab_bar_should_be_visible=False)
        with patch.object(PX, "active", return_value=False), patch.object(PX, "clear") as cl:
            BS.pxbar_after_layout(tm)
        cl.assert_not_called()


class PruneTest(unittest.TestCase):
    def test_closed_os_windows_are_forgotten(self):
        saved = (dict(PX._S.windows), dict(PX._S.view), dict(PX._S.wave))
        try:
            for t in (PX._S.windows, PX._S.view, PX._S.wave):
                t.clear(); t.update({1: {}, 2: {}})
            PX.prune({2: object()})
            self.assertEqual((set(PX._S.windows), set(PX._S.view), set(PX._S.wave)), ({2}, {2}, {2}))
        finally:
            for t, v in zip((PX._S.windows, PX._S.view, PX._S.wave), saved):
                t.clear(); t.update(v)


class RailCrossTest(unittest.TestCase):
    def test_the_rail_has_no_close_target(self):
        from unittest.mock import patch
        saved = dict(PX._S.windows)
        try:
            PX._S.windows[8] = {"sig": ((), None, 60, 900, 1.0, ""), "right": 60, "hits": (Hit("tab", 64, 98, 11, ""),)}
            with patch.object(PX, "cross_shown", return_value=True):
                self.assertEqual(PX.close_hit(8, 50, 70), 0)
        finally:
            PX._S.windows.clear(); PX._S.windows.update(saved)

    def test_the_rail_width_matches_the_renderer(self):
        try:
            import kittymux_barpx as BP
        except (ImportError, ValueError):
            self.skipTest("cairo/pango/rsvg not installed")
        self.assertEqual(PX.RAIL_MAX, BP.RAIL_MAX)
        shader = open(os.path.join(os.path.dirname(__file__), "..", "assets", "shaders", "kittymux-pxbar.slang"), encoding="utf-8").read()
        self.assertIn(f"RAIL_MAX = {BP.RAIL_MAX}.0", shader)


class KeyboardFoldsTest(unittest.TestCase):
    """Folded groups and paging were click-only (2026-11-20): leader f opens every folded group, or folds them back."""
    def test_open_all_then_fold_back(self):
        import kittymux_groups as G
        saved_w, saved_e = dict(PX._S.windows), set(PX._S.expanded)
        try:
            PX._S.expanded.clear()
            groups = (G.Group("api", "", (), hidden=3), G.Group("web", "", (G.Row(1, "t", "web"),)), G.Group("docs", "", (), hidden=2))
            PX._S.windows[5] = {"sig": (groups, None, 60, 900, 1.0, "")}
            self.assertTrue(PX.toggle_folds(5))
            self.assertEqual(PX.expanded(), {"api", "docs"})
            PX._S.windows[5] = {"sig": (tuple(G.Group(g.project, "", g.rows) for g in groups), None, 60, 900, 1.0, "")}
            self.assertTrue(PX.toggle_folds(5))                   # nothing folded on screen: fold back what was opened
            self.assertEqual(PX.expanded(), frozenset())
            self.assertFalse(PX.toggle_folds(5))
            self.assertFalse(PX.toggle_folds(99))                 # a window with no picture
        finally:
            PX._S.windows.clear(); PX._S.windows.update(saved_w)
            PX._S.expanded.clear(); PX._S.expanded.update(saved_e)


class RailShaderTest(unittest.TestCase):
    """The rail is one frame: no inset terminal card beside it, and its working loader is drawn where the picture puts it."""
    def src(self, name):
        with open(os.path.join(os.path.dirname(__file__), "..", "assets", "shaders", name), encoding="utf-8") as f:
            return f.read()

    def test_the_rail_has_no_terminal_card(self):
        card = self.src("kittymux-pxbar.slang").split("float4 card(", 1)[1].split("public float4", 1)[0]
        self.assertIn("if (!RAIL_CARD && span.y / px.x < RAIL_MAX * sc) return color;", card)      # RAIL_CARD is false by default

    def test_the_card_switch_brings_the_terminal_card_back_beside_the_rail(self):
        # pxcard: the same shaders, one pipeline var. The rail's guard is skipped when RAIL_CARD is set, nothing else changes
        card = self.src("kittymux-pxbar.slang").split("float4 card(", 1)[1].split("public float4", 1)[0]
        self.assertIn("if (!RAIL_CARD && span.y / px.x < RAIL_MAX * sc) return color;", card)
        self.assertIn("static const bool RAIL_CARD = false;", self.src("kittymux-pxbar.slang"))
        plain, with_card = self.src("kittymux-pxbar.pipeline"), self.src("kittymux-pxbar-card.pipeline")
        group = with_card.split("startgroup", 1)[1].split("shaders kittymux-pxbar", 1)[0]
        self.assertIn("var bool RAIL_CARD = true", group)
        strip = lambda t: [ln for ln in t.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        self.assertEqual([ln for ln in strip(with_card) if "RAIL_CARD" not in ln], strip(plain))

    def test_the_card_keeps_the_margin_and_radius_it_had(self):
        src = self.src("kittymux-pxbar.slang")
        self.assertIn("static const float CARD_M = 5.0;", src)
        self.assertIn("static const float CARD_R = 9.0;", src)

    def test_publish_draws_the_rail_for_the_frame_the_switch_chose(self):
        from unittest import mock
        d = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("KITTYMUX_PXCARD", None)
            self.assertFalse(PX.card_on(d))
            open(os.path.join(d, "pxcard-on"), "w").close()
            self.assertTrue(PX.card_on(d))

    def test_the_rail_draws_no_card_when_the_card_pipeline_is_missing(self):
        from unittest import mock
        import kittymux_layout as L
        d = tempfile.mkdtemp()
        open(os.path.join(d, "pxcard-on"), "w").close()
        with mock.patch.dict(os.environ, {}, clear=False), mock.patch.object(L, "PXBAR_CARD_PIPELINE", os.path.join(d, "missing.pipeline")):
            os.environ.pop("KITTYMUX_PXCARD", None)
            self.assertFalse(PX.card_on(d))

    def test_the_loader_knows_the_rail_geometry(self):
        try:
            import kittymux_barpx as BP
        except (ImportError, ValueError):
            self.skipTest("cairo/pango/rsvg not installed")
        wave = self.src("kittymux-pxwave.slang")
        for name in ("RAIL_MAX", "RAIL_ROW", "RAIL_TILE", "RAIL_PIP_IN", "RAIL_PIP_R"):
            self.assertIn(f"static const float {name} = {float(getattr(BP, name)):.1f};", wave)


class ReviewFixesTest(unittest.TestCase):
    def test_a_failed_wave_event_is_not_recorded_so_the_next_pass_retries(self):
        saved = dict(PX._S.wave)
        try:
            PX._S.wave.clear()
            PX._S.wave[3] = True
            def boom(name, osw):
                raise RuntimeError("no pipeline")
            self.assertFalse(PX.wave(3, False, fire=boom))
            self.assertTrue(PX._S.wave.get(3))
            self.assertTrue(PX.wave(3, False, fire=lambda n, o: None))
            self.assertFalse(PX._S.wave.get(3))
        finally:
            PX._S.wave.clear(); PX._S.wave.update(saved)

    def test_only_working_rows_in_view_move_the_wave(self):
        import kittymux_groups as G
        g = G.group([G.Row(tab_id=i, title="t", project="p", state="working" if i == 30 else "idle") for i in range(1, 41)],
                    collapse_after=99)
        self.assertFalse(PX.wants_wave(g, True, True, start=0, shown=20))
        self.assertFalse(PX.wants_wave(g, True, True, start=20, shown=20))
        self.assertFalse(PX.wants_wave(g, True, True))

    def test_the_key_template_read_is_bounded_and_cached(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "kittymux-keys.conf.tpl")
            open(p, "w").write("map ctrl+alt+u launch x\n")
            self.assertIn("ctrl+alt+u", BS._key_template(p))
            open(p, "w").write("x" * (BS._TPL_MAX + 10))
            os.utime(p, (1, 1))
            self.assertEqual(BS._key_template(p), "")
            self.assertEqual(BS._key_template(os.path.join(d, "missing")), "")



class EllipsisTest(unittest.TestCase):
    """kitty's red overflow '…' under the last vertical tab is blanked while the pixel bar shows (it says '↓ N below' itself)."""
    def bar(self, n_extents, lines=40):
        drawn = []
        cur = types.SimpleNamespace(x=3, y=7, bg=1, fg=1)
        screen = types.SimpleNamespace(lines=lines, cursor=cur, draw=lambda t: drawn.append((cur.x, cur.y, t, cur.bg)))
        Ext = namedtuple("Ext", "tab_id x y")
        Rng = namedtuple("Rng", "start end")
        ext = tuple(Ext(i, Rng(0, 20), Rng(i * 2, i * 2 + 1)) for i in range(n_extents))
        return types.SimpleNamespace(os_window_id=7, screen=screen, tab_extents=ext), drawn, cur

    def test_the_cell_under_the_last_drawn_tab_is_blanked(self):
        from unittest.mock import patch
        bar, drawn, cur = self.bar(5)
        with patch.object(PX, "active", return_value=True):
            BS.pxbar_after_vertical(bar, list(range(9)))
        self.assertEqual(drawn, [(0, 10, " ", 0)])
        self.assertEqual((cur.x, cur.y), (3, 7))                         # the cursor is put back

    def test_nothing_when_every_tab_fits_or_without_a_picture(self):
        from unittest.mock import patch
        bar, drawn, _cur = self.bar(5)
        with patch.object(PX, "active", return_value=True):
            BS.pxbar_after_vertical(bar, list(range(5)))
        with patch.object(PX, "active", return_value=False):
            BS.pxbar_after_vertical(bar, list(range(9)))
        self.assertEqual(drawn, [])


class HiddenBarDrawTest(unittest.TestCase):
    """kitty's TabBar.update draws a bar it has laid out once even while it is hidden (kittymux_scan.refresh_bar, and
    kitty's own default_bg_changed_for, call update_tab_bar_data for every state change). With one tab under
    tab_bar_min_tabs 2 that draw must not publish the picture: it is the OS window's background image and would sit
    behind the terminal's text as a ghost sidebar, with nothing to take it away until the bar is laid out again."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))     # test_tab_bar_header, under discover and -m alike
        from test_tab_bar_header import RecordingScreen, load_tab_bar
        cls.tb, cls.boss = load_tab_bar()
        cls.Screen = RecordingScreen

    def _draw(self, visible, hidden=False, picture_up=True):
        from unittest.mock import patch
        tm = types.SimpleNamespace(os_window_id=7, tab_bar_hidden=hidden, tab_bar_should_be_visible=visible, tab_bar_data=[])
        self.boss.os_window_map[7] = tm
        self.addCleanup(self.boss.os_window_map.pop, 7, None)
        self.tb._MEMO.pop(("px_failed", 7), None)
        screen = self.Screen()
        with patch.object(self.tb.kittymux_pxbar, "publish") as pub, patch.object(self.tb.kittymux_pxbar, "clear") as cl, \
                patch.object(self.tb.kittymux_pxbar, "active", return_value=picture_up), \
                patch.object(self.tb, "_host", return_value="box"), patch.object(self.tb, "_features", return_value={}):
            self.tb._draw_px(types.SimpleNamespace(os_window_id=7), screen, types.SimpleNamespace(tab_id=1), 1,
                             types.SimpleNamespace(for_layout=False), None)
        self.assertFalse(self.tb._MEMO.get(("px_failed", 7)), "the hidden-bar path must not count as a failed draw")
        self.assertEqual(screen.drawn, [(0, 0, " " * screen.columns)], "blank default-background cells, as for a shown bar")
        return pub.called, cl.called

    def test_a_hidden_bar_redrawn_does_not_publish_and_drops_the_picture(self):
        self.assertEqual(self._draw(visible=False), (False, True))
        self.assertEqual(self._draw(visible=True, hidden=True), (False, True))

    def test_a_hidden_bar_with_no_picture_up_does_nothing(self):
        self.assertEqual(self._draw(visible=False, picture_up=False), (False, False))

    def test_control_a_shown_bar_publishes(self):
        self.assertEqual(self._draw(visible=True), (True, False))


class PictureHeightTests(unittest.TestCase):
    """A window taller than kitty will take a background PNG for (18860 px under Xvfb with a remembered size) left the bar black,
    and the bar retried the rejected picture on every redraw."""

    def test_a_window_too_tall_for_kitty_gets_a_capped_picture(self):
        import kittymux_pxbar as P
        self.assertEqual(P.picture_height(18860), P.PIC_MAX_PX)
        self.assertLess(P.PIC_MAX_PX * 1.0, 10000)

    def test_a_normal_window_keeps_its_height(self):
        import kittymux_pxbar as P
        self.assertEqual(P.picture_height(1440), 1440)
        self.assertEqual(P.picture_height(None), 1)


class ExitHookTests(unittest.TestCase):
    """kitty resets cairo after Boss.destroy(); the picture's fonts must be gone by then or kitty aborts on quit."""

    def test_the_hook_runs_after_destroy_once(self):
        import types
        import kittymux_pxbar as P
        calls = []
        boss = types.SimpleNamespace(destroy=lambda: calls.append("destroy"))
        real = P.release_cairo
        P.release_cairo = lambda: calls.append("release")
        try:
            P.hook_exit(boss)
            P.hook_exit(boss)                      # a second publish does not wrap it twice
            boss.destroy()
        finally:
            P.release_cairo = real
        self.assertEqual(calls, ["destroy", "release"])

    def test_release_is_safe_without_pango(self):
        import kittymux_pxbar as P
        P.release_cairo()
        self.assertIsNone(P._S.resources)


if __name__ == "__main__":
    unittest.main()
