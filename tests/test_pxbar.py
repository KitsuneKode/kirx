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
        self.assertEqual(PX.close_hit(7, 290, 70), (7, 11, 0))
        self.assertEqual(PX.close_hit(7, 270, 95), (7, 11, 0))

    def test_fractional_cross_boundaries_use_the_published_scale(self):
        for dpi in (120, 128, 144):
            s = PX.pixel_scale(dpi / 96)
            PX._S.windows[7]["sig"] = ((), None, 300, 900, s, "")
            left = 300 - PX.CLOSE_W * s
            self.assertEqual(PX.close_hit(7, left, 70), (7, 11, 0))
            self.assertEqual(PX.close_hit(7, left - 1, 70), 0)
            self.assertEqual(PX.close_hit(7, 290, 64 + PX.TITLE_LINE * s), 0)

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

        def fake_render(groups, pal, width, height, scale, resources, start, alpha=1.0, activity=False, **_):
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
        PX._S.step_at = None
        PX._S.step_timer = None

    def groups(self, active):
        return self.G.group([self.G.Row(tab_id=i, title="t", project="p", active=(i == active)) for i in range(1, 41)],
                            collapse_after=99)

    def test_the_active_tab_is_scrolled_into_view(self):
        PX.publish(3, self.groups(35), None)
        self.assertEqual(PX._S.view[3]["start"], 27)          # rows 28..37: the active 35th with two more under it

    def test_an_age_tick_draws_no_new_picture_in_project_order_while_steps_update(self):
        from unittest.mock import patch
        def rows(step, age="4m"):
            return self.G.group([self.G.Row(1, "t", "p", active=True),
                                 self.G.Row(2, "u", "p", state="working", meta=step),
                                 self.G.Row(3, "v", "p", state="done", age=age)])
        now = [10.0]
        with patch.object(PX.time, "monotonic", side_effect=lambda: now[0]), \
                patch("kittymux_timers.add", return_value=77) as add_timer:
            self.assertTrue(PX.publish(3, rows("Reading a", "4m"), None))
            self.assertFalse(PX.publish(3, rows("Reading a", "5m"), None))          # age changes only when the bar draws anyway
            self.assertFalse(PX.publish(3, rows("Reading b", "5m"), None))          # within STEP_S: deferred, timer armed
            add_timer.assert_called_once()
            now[0] += PX.STEP_S
            self.assertTrue(PX.publish(3, rows("Reading b", "5m"), None))           # after STEP_S: working step updates 2nd line
            self.assertTrue(PX.publish(3, rows("Reading b", "5m"), None, True))     # activity order shows both step and age
            self.assertTrue(PX.publish(3, rows("Reading c", "6m"), None, True))

    def test_steps_never_draw_when_hidden_folded_rail_scrolled_out_or_one_line(self):
        from unittest.mock import patch
        now = [10.0]
        with patch.object(PX.time, "monotonic", side_effect=lambda: now[0]), \
                patch("kittymux_timers.add", return_value=88) as add_timer:
            # 1. Rail: steps are not shown
            with patch.object(PX, "metrics", return_value=(60, 900, 1.0)):
                self.assertTrue(PX.publish(3, self.G.group([self.G.Row(1, "u", "p", state="working", meta="Step 1")]), None))
                now[0] += 5.0
                self.assertFalse(PX.publish(3, self.G.group([self.G.Row(1, "u", "p", state="working", meta="Step 2")]), None))
            PX.clear(3)
            # 2. Folded group (project and activity)
            PX.fold_project(3, "p", True)
            self.addCleanup(lambda: PX._S.folds.pop(3, None))
            self.assertTrue(PX.publish(3, self.G.group([self.G.Row(1, "u", "p", state="working", meta="Step 1")]), None))
            now[0] += 5.0
            self.assertFalse(PX.publish(3, self.G.group([self.G.Row(1, "u", "p", state="working", meta="Step 2")]), None))
            PX.fold_project(3, "p", False)
            PX.clear(3)
            # 3. One-line rows (plain program, muted agent, Other tabs)
            plain = lambda m: self.G.group([self.G.Row(1, "sh", "p", state="", meta=m),
                                            self.G.Row(2, "u", "p", state="working", meta=m, muted=True)])
            self.assertTrue(PX.publish(3, plain("Step 1"), None))
            now[0] += 5.0
            self.assertFalse(PX.publish(3, plain("Step 2"), None))
            PX.clear(3)
            # 4. Scrolled out (row 15 when rows 0..9 are shown)
            def scrolled(step):
                return self.G.group([self.G.Row(i, f"t{i}", "p", active=(i == 1),
                                                state="working" if i == 15 else "", meta=step if i == 15 else "")
                                     for i in range(1, 21)], collapse_after=99)
            self.assertTrue(PX.publish(3, scrolled("Step 1"), None))
            now[0] += 5.0
            self.assertFalse(PX.publish(3, scrolled("Step 2"), None))
            self.assertFalse(PX.publish(3, scrolled("Step 3"), None))
            PX.page(3, 1)  # scroll row 15 into view -> draws newest step immediately
            self.assertTrue(PX.publish(3, scrolled("Step 3"), None))
            self.assertEqual(PX.drawn_groups(3)[0].rows[14].meta, "Step 3")
            PX.clear(3)
            # 5. Hidden OS window
            rows = lambda m: self.G.group([self.G.Row(1, "u", "p", state="working", meta=m)])
            self.assertTrue(PX.publish(3, rows("Step 1"), None))
            now[0] += 5.0
            with patch.object(PX, "_window_hidden", return_value=True):
                self.assertFalse(PX.publish(3, rows("Step 2"), None))
            # Shown again -> draws newest words immediately
            self.assertTrue(PX.publish(3, rows("Step 2"), None))
            add_timer.assert_not_called()

    def test_visible_steps_throttle_to_two_seconds_end_on_newest_and_never_delay_state_changes(self):
        from unittest.mock import patch
        now = [100.0]
        timers, removed = [], []
        def add_t(mod, fn, wait, repeat):
            tid = 100 + len(timers)
            timers.append((tid, wait, repeat))
            return tid
        fdt = sys.modules["kitty.fast_data_types"]
        fdt.remove_timer = lambda tid: removed.append(tid)
        def make(s1, s2="Idle", st1="working", tone1="working"):
            return self.G.group([
                self.G.Row(1, "a", "p", active=True, state=st1, meta=s1, meta_tone=tone1),
                self.G.Row(2, "b", "p", state="working", meta=s2, meta_tone="working"),
            ])
        with patch.object(PX.time, "monotonic", side_effect=lambda: now[0]), \
                patch("kittymux_timers.add", side_effect=add_t):
            self.assertTrue(PX.publish(3, make("Step 1", "Other 1"), None))
            # Rapid steps from both agents over 1.5 s share one 2 s budget and one one-shot timer
            for dt, s1, s2 in ((0.4, "Step 2", "Other 1"), (0.8, "Step 2", "Other 2"), (1.2, "Step 3", "Other 3")):
                now[0] = 100.0 + dt
                self.assertFalse(PX.publish(3, make(s1, s2), None))
            self.assertEqual(len(timers), 1)
            self.assertFalse(timers[0][2])  # one-shot timer, never repeating
            # Flush fires at t = 102.0 and draws the newest words of both agents, leaving no timer running
            now[0] = 102.0
            flushed = []
            tm3 = types.SimpleNamespace(os_window_id=3)
            fdt.get_boss = lambda: types.SimpleNamespace(os_window_map={3: tm3}, set_background_image=lambda *a, **k: None)
            with patch.dict(sys.modules, {"kittymux_scan": types.SimpleNamespace(
                    refresh_bar=lambda tm: flushed.append(PX.publish(tm.os_window_id, make("Step 3", "Other 3"), None)))}):
                PX._step_flush(timers[0][0])
            self.assertEqual(flushed, [True])
            self.assertEqual([r.meta for r in PX.drawn_groups(3)[0].rows], ["Step 3", "Other 3"])
            self.assertIsNone(PX._S.step_timer)
            # No timer armed while nothing changes
            now[0] = 102.5
            self.assertFalse(PX.publish(3, make("Step 3", "Other 3"), None))
            self.assertIsNone(PX._S.step_timer)
            # Step 4 arms a timer, then an urgent state change draws immediately and cancels the timer
            self.assertFalse(PX.publish(3, make("Step 4", "Other 3"), None))
            self.assertIsNotNone(PX._S.step_timer)
            pending_id = PX._S.step_timer
            now[0] = 102.6
            for st, meta, tone in (("waiting", "Allow?", "waiting"), ("error", "Boom", "alert"), ("done", "All pass", "diff")):
                self.assertTrue(PX.publish(3, make(meta, "Other 3", st1=st, tone1=tone), None))
            self.assertIn(pending_id, removed)
            self.assertIsNone(PX._S.step_timer)
            # Close-guard question on a working row also draws immediately
            self.assertTrue(PX.publish(3, make("Step 5", "Other 3"), None))
            now[0] = 102.7
            self.assertTrue(PX.publish(3, make("Close?", "Other 3", st1="working", tone1="waiting"), None))

    def test_step_throttle_is_shared_across_multiple_windows(self):
        from unittest.mock import patch
        now = [50.0]
        timers = []
        rows = lambda m: self.G.group([self.G.Row(1, "a", "p", state="working", meta=m)])
        with patch.object(PX.time, "monotonic", side_effect=lambda: now[0]), \
                patch("kittymux_timers.add", side_effect=lambda *a: (timers.append(a), len(timers))[1]):
            self.assertTrue(PX.publish(3, rows("A1"), None))
            self.assertTrue(PX.publish(4, rows("B1"), None))
            now[0] = 50.5
            self.assertFalse(PX.publish(3, rows("A2"), None))
            self.assertFalse(PX.publish(4, rows("B2"), None))
            self.assertEqual(len(timers), 1)
            now[0] = 52.0
            self.assertTrue(PX.publish(3, rows("A2"), None))
            # Second window still obeys the shared 2 s interval for all agents together
            self.assertFalse(PX.publish(4, rows("B2"), None))
            now[0] = 54.0
            self.assertTrue(PX.publish(4, rows("B2"), None))
            self.assertIsNone(PX._S.step_timer)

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

    def test_a_project_folded_by_hand_is_folded_again(self):
        import types as T
        from unittest.mock import patch
        with patch.object(PX._S, "expanded", set()), patch.object(PX._S, "folds", {}):
            PX.fold_project(4, "web", True)
            bar = lambda: [T.SimpleNamespace(project=p, hidden=p in PX.folds(4, "project")) for p in ("web", "api")]  # noqa: E731
            with patch.object(PX, "drawn_groups", side_effect=lambda osw: bar()):
                for folded in (set(), {"web"}, set()):
                    self.assertTrue(PX.toggle_folds(4))
                    self.assertEqual(PX.folds(4, "project"), folded)
                PX.fold_project(4, "web", False)                   # opened by hand since: it stays open
                PX.toggle_folds(4)
                self.assertEqual(PX.folds(4, "project"), set())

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

        def fake_render(groups, pal, width, height, scale, resources, start, alpha=1.0, activity=False, **_):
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
        k = round(PX.ui_scale(14.5) * 36) / 36
        self.assertEqual(seen["scale"] * 36, round(seen["scale"] * 36))
        self.assertAlmostEqual(seen["scale"], k)
        self.assertAlmostEqual(seen["width"], 320 / k)
        self.assertAlmostEqual(seen["height"], 900 / k)


class ResizeTest(unittest.TestCase):
    """While a window changes size kitty knows its new height before it has laid the panes out for it. A bar drawn in between used to
    take the pane cards away, so kitty's own title lines showed until the next layout."""

    def publish(self, laid_out, owner=True):
        from unittest.mock import Mock, patch
        scene = Mock(return_value=None)
        tm = types.SimpleNamespace(_kirx_owner=object() if owner else None)
        fdt = types.SimpleNamespace(get_boss=lambda: types.SimpleNamespace(os_window_map={9: tm}, set_background_image=lambda *a, **k: None),
                                    get_options=lambda: types.SimpleNamespace(custom_shaders=("/x/kittymux-pxbar-cards.pipeline",)),
                                    viewport_for_window=lambda osw: (None, None, 1596, laid_out, 8, 19),
                                    mark_os_window_dirty=lambda *_: None, wakeup_main_loop=lambda: None)
        pic = types.SimpleNamespace(png=b"", hits=(), start=0, shown=0, total=0)
        saved = (dict(PX._S.windows), dict(PX._S.view))
        before = {"sig": "the picture on screen", "right": 240, "hits": (), "cards": {1: "card"}}
        try:
            PX._S.windows[9] = before
            with patch.object(PX, "metrics", return_value=(240, 1100, 1.0)), patch.object(PX, "_resources", return_value=None), \
                    patch.object(PX, "hook_exit"), patch.object(PX, "material_alpha", return_value=1.0), \
                    patch.dict(sys.modules, {"kitty.fast_data_types": fdt, "kittymux_cards": types.SimpleNamespace(scene=scene),
                                             "kittymux_barpx": types.SimpleNamespace(render=lambda *a, **k: pic)}):
                swapped = PX.publish(9, (), None)
            return swapped, PX._S.windows[9] is before, scene.called
        finally:
            for table, old in zip((PX._S.windows, PX._S.view), saved):
                table.clear()
                table.update(old)

    def test_the_cards_stay_until_kitty_has_laid_out_the_new_height(self):
        self.assertEqual(self.publish(laid_out=1152), (False, True, False))

    def test_control_the_next_picture_comes_with_the_layout(self):
        self.assertEqual(self.publish(laid_out=1100), (True, False, True))

    def test_a_bar_without_cards_does_not_wait(self):
        self.assertEqual(self.publish(laid_out=1152, owner=False), (True, False, True))


class ReloadFeedTest(unittest.TestCase):
    def test_only_a_pre_window_feed_is_replaced_on_upgrade(self):
        from unittest.mock import Mock, patch
        old, new = types.SimpleNamespace(close=Mock()), types.SimpleNamespace(window_rows=True, hosts=lambda: ())
        with patch.object(PX, "_S", types.SimpleNamespace(rex_feed=old)), patch("kittymux_rex.Feed", return_value=new) as make:
            self.assertEqual(PX.rex_hosts(), ())
            self.assertEqual(PX.rex_hosts(), ())
            old.close.assert_called_once()
            make.assert_called_once()


class GlassTest(unittest.TestCase):
    def test_the_sidebar_matches_the_terminal(self):
        self.assertEqual(PX.glass_alpha(1.0), 1.0)
        self.assertEqual(PX.glass_alpha(0.85), 0.85)
        self.assertEqual(PX.glass_alpha(0.6), 0.6)
        self.assertEqual(PX.glass_alpha("bogus"), 1.0)


class ActionsTest(unittest.TestCase):
    def test_hide_toggles_activity_reorders_and_search_runs_its_keys_action(self):
        from unittest.mock import patch
        tm = types.SimpleNamespace(active_tab=None)
        ran, drawn = [], []
        boss = types.SimpleNamespace(combine=lambda action, window_for_dispatch=None: ran.append(action))
        with patch.object(BS, "_toggle_collapsed") as tog, \
                patch.dict(sys.modules, {"kittymux_scan": types.SimpleNamespace(refresh_bar=lambda tm: drawn.append(tm))}), \
                patch.object(PX, "toggle_order") as order, \
                patch.dict(sys.modules, {"kitty.fast_data_types": types.SimpleNamespace(get_boss=lambda: boss)}):
            for name in ("collapse", "search", "activity", "new", "nothing"):
                BS._px_action(tm, name)
        tog.assert_called_once_with(tm)
        order.assert_called_once_with()
        self.assertEqual(drawn, [tm])
        self.assertEqual(len(ran), 2)
        self.assertTrue(ran[1].endswith("/bin/mux-newtab.sh --next"))
        self.assertTrue(ran[0].startswith("kitten ") and ran[0].endswith("python/modal-kit.py palette"))
        self.assertNotIn("@KITTYMUX_HOME@", " ".join(ran))

    def test_every_control_names_a_chord_the_template_maps(self):
        tpl = open(os.path.join(os.path.dirname(__file__), "..", "kittymux-keys.conf.tpl"), encoding="utf-8").read()
        for name, chord in BS.PX_CONTROL_KEYS.items():
            self.assertTrue(BS.mapped_action(chord, tpl, "/h"), f"{name}: {chord} is not mapped in kittymux-keys.conf.tpl")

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


class RailCrossTest(unittest.TestCase):
    def test_only_the_top_corner_closes_on_the_rail(self):
        from unittest.mock import patch
        saved = dict(PX._S.windows)
        try:
            PX._S.windows[8] = {"sig": ((), None, 60, 900, 1.0, ""), "right": 60, "hits": (Hit("tab", 64, 98, 11, ""),)}
            with patch.object(PX, "cross_shown", return_value=True):
                self.assertEqual(PX.close_hit(8, 50, 70), (8, 11, 0))
                self.assertEqual(PX.close_hit(8, 30, 80), 0)
                self.assertEqual(PX.close_hit(8, 48, 86), 0)
            with patch.object(PX, "cross_shown", return_value=False):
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


class ReviewFixesTest(unittest.TestCase):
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
                patch.object(self.tb, "_features", return_value={}):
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


class ClickAreasAtEveryScaleTest(unittest.TestCase):
    """Drawn picture, shader scale marker, and click hit areas must agree at 1.0, 1.25, 1.33, 1.5 and 2.0."""

    SCALES = (1.0, 1.25, 4 / 3, 1.5, 2.0)

    def _shader_scale(self, png_bytes):
        import kittymux_theme as th
        from test_barpx import decode_png
        w, h, px = decode_png(png_bytes)
        a = [round(th._lin(c) * 15) for c in px[h - 3][0][:3]]
        b = [round(th._lin(c) * 15) for c in px[h - 4][0][:3]]
        self.assertEqual((a[0], b[0]), (10, 5))
        self.assertEqual(a[1:], b[1:])
        return (16 * a[1] + a[2]) / 36.0, w, h, px

    def test_sidebar_rail_headers_menus_and_questions_agree_at_every_scale(self):
        try:
            import kittymux_askpx as ask
            import kittymux_atlas as atlas
            import kittymux_barpx as bar
            import kittymux_cardpx as cp
            import kittymux_cards as cards
            import kittymux_groups as G
            import kittymux_pages as pages
            import kittymux_theme as th
        except (ImportError, ValueError):
            self.skipTest("no painter")
        from unittest.mock import patch

        pal = th.from_colors({"background": 0x0D1116, "foreground": 0xDCE0E5})
        rows = G.group([G.Row(1, "Alpha", "web", active=True, mark="claude"), G.Row(2, "Bravo", "web", mark="codex")])
        saved = dict(PX._S.windows)
        self.addCleanup(lambda: (PX._S.windows.clear(), PX._S.windows.update(saved)))

        for raw in (1.0, 1.25, 1.33, 4 / 3, 1.5, 2.0):
            s = atlas.pixel_scale(raw)
            with self.subTest(scale=raw, snapped=s):
                # 1. Scale helpers agree across sidebar, cards and menus/palette (at default 10.5pt font).
                with patch.object(PX, "font_points", return_value=10.5):
                    self.assertEqual(PX.draw_scale(s), s)
                self.assertEqual(cp.scale_for(round(19 * s), font_pt=10.5, display_scale=s), s)

                # 2. Full sidebar: shader scale, header buttons, tab row markers and close cross boundaries.
                w_px, h_px = round(260 * s), round(600 * s)
                out = bar.render(rows, pal, w_px / s, h_px / s, scale=s)
                sc, w, h, px = self._shader_scale(out.png)
                self.assertEqual((sc, w, h), (s, w_px, h_px))
                PX._S.windows[7] = {"sig": (rows, pal, w_px, h_px, s, ""), "right": w_px, "hits": out.hits}
                width_log = w_px / sc
                for name, cx in (("collapse", 23.0), ("search", width_log - 55.0), ("activity", width_log - 23.0)):
                    # Exact shader button center and edges: [cx-14, cx+14) x [8, 36)
                    in_x, in_y = round(cx * sc), round(22.0 * sc)
                    self.assertEqual(PX.band_at(7, in_x, in_y).project, name)
                    self.assertEqual(PX.band_at(7, int(round((cx - 14) * sc)), int(round(8 * sc))).project, name)
                    self.assertNotEqual(getattr(PX.band_at(7, int(round((cx - 14) * sc)) - 1, in_y), "project", ""), name)
                tab_hits = [hb for hb in out.hits if hb.kind == "tab"]
                self.assertEqual(len(tab_hits), 2)
                for i, hb in enumerate(tab_hits):
                    want = bar.marker(pal.bar, i, 1)
                    rgb = ((want >> 16) & 255, (want >> 8) & 255, want & 255)
                    self.assertEqual(px[hb.y0][0][:3], rgb)
                    self.assertEqual(px[hb.y1 - 1][0][:3], rgb)
                    self.assertEqual(PX.band_at(7, w_px // 2, hb.y0).tab_id, hb.tab_id)
                    self.assertEqual(PX.band_at(7, w_px // 2, hb.y1 - 1).tab_id, hb.tab_id)
                    with patch.object(PX, "cross_shown", return_value=True):
                        x_edge = w_px - PX.CLOSE_W * sc
                        self.assertEqual(PX.close_hit(7, x_edge, hb.y0 + 1), (7, hb.tab_id, 0))
                        self.assertEqual(PX.close_hit(7, x_edge - 1, hb.y0 + 1), 0)
                        self.assertEqual(PX.close_hit(7, w_px - 2, min(hb.y1, hb.y0 + PX.TITLE_LINE * sc) - 1), (7, hb.tab_id, 0))
                # Multi-line activity row: the second line of the same row is not the close cross.
                act = G.by_activity([G.Row(1, "Alpha", "web", active=True, mark="claude", state="waiting", age="2m", message="Run tests?")])
                aout = bar.render(act, pal, w_px / s, h_px / s, scale=s, activity=True)
                atab = next(hb for hb in aout.hits if hb.kind == "tab")
                self.assertGreater(atab.y1 - atab.y0, PX.TITLE_LINE * sc)
                PX._S.windows[7] = {"sig": (act, pal, w_px, h_px, s, ""), "right": w_px, "hits": aout.hits}
                with patch.object(PX, "cross_shown", return_value=True):
                    self.assertEqual(PX.close_hit(7, w_px - 2, atab.y0 + PX.TITLE_LINE * sc - 1), (7, 1, 0))
                    self.assertEqual(PX.close_hit(7, w_px - 2, atab.y0 + PX.TITLE_LINE * sc), 0)

                # 3. Rail (compact sidebar): shader scale, footer buttons, row markers and corner cross.
                rw_px = round(52 * s)
                rout = bar.render(rows, pal, rw_px / s, h_px / s, scale=s)
                rsc, rw, rh, _ = self._shader_scale(rout.png)
                self.assertEqual((rsc, rw, rh), (s, rw_px, h_px))
                PX._S.windows[8] = {"sig": (rows, pal, rw_px, h_px, s, ""), "right": rw_px, "hits": rout.hits}
                h_log = h_px / rsc
                for name, cy in (("collapse", 22.0), ("search", h_log - 86.0), ("activity", h_log - 54.0), ("new", h_log - 22.0)):
                    self.assertEqual(PX.band_at(8, rw_px // 2, round(cy * rsc)).project, name)
                rtab = next(hb for hb in rout.hits if hb.kind == "tab")
                with patch.object(PX, "cross_shown", return_value=True):
                    start = min(rw_px - 20 * rsc, rw_px / 2 + 2 * rsc)
                    self.assertEqual(PX.close_hit(8, start, rtab.y0 + 1), (8, rtab.tab_id, 0))
                    self.assertEqual(PX.close_hit(8, start - 1, rtab.y0 + 1), 0)
                    self.assertEqual(PX.close_hit(8, start + 1, rtab.y0 + 20 * rsc - 1), (8, rtab.tab_id, 0))
                    self.assertEqual(PX.close_hit(8, start + 1, rtab.y0 + 20 * rsc), 0)

                # 4. Pane card header buttons match kittymux-cards.slang button boxes.
                rect = (w_px + round(8 * s), round(8 * s), round(1000 * s), round(592 * s))
                drag, buttons = cards.targets(rect, s, True, 40.0)
                self.assertEqual(drag[3] - rect[1], round(36 * s))
                self.assertEqual(len(buttons), 5)
                card_hit = (rect, drag, buttons)
                for slot, (name, (x0, y0, x1, y1)) in enumerate(buttons):
                    self.assertEqual((x0, y0, x1, y1), (
                        rect[2] - round((138 - 26 * slot) * s), rect[1] + round(7 * s),
                        rect[2] - round((116 - 26 * slot) * s), rect[1] + round(29 * s),
                    ))
                    self.assertEqual(cards.hit(card_hit, x0, y0), name)
                    self.assertEqual(cards.hit(card_hit, x1 - 1, y1 - 1), name)
                    self.assertEqual(cards.hit(card_hit, x0 - 1, y0), "header")

                # 5. Menu and close question hit areas stay inside the picture and cover every item/button.
                items = pages.tab({"id": 1, "title": "Tab", "muted": False})
                menu = cp.render(items, "", 0, 0, pal, round(900 * s), round(700 * s), s, menu=True)
                self.assertEqual(len(menu.hits), len(items))
                for (y0, y1, idx), nxt in zip(menu.hits, (*menu.hits[1:], (menu.height, menu.height, -1))):
                    self.assertTrue(0 <= y0 < y1 <= menu.height)
                    self.assertLessEqual(y1, nxt[0])
                q = ask.render("Close?", "Still working.", "Close", "Cancel", pal, round(900 * s), s)
                self.assertEqual({name for *_, name in q.hits}, {"yes", "no"})
                for x0, y0, x1, y1, _ in q.hits:
                    self.assertTrue(0 <= x0 < x1 <= q.width and 0 <= y0 < y1 <= q.height)


if __name__ == "__main__":
    unittest.main()
