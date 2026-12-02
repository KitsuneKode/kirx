import kmx_tmp  # noqa: F401  (temp dirs made here are removed at exit)
import os
import stat
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_layout as L  # noqa: E402


class RenderTests(unittest.TestCase):
    def test_full_vertical_uses_width(self):
        conf = L.render_conf(L.Layout("left", "full", 24))
        self.assertIn("tab_bar_edge left", conf)
        self.assertIn("tab_title_max_length 24", conf)
        self.assertIn("tab_bar_min_tabs 2", conf)

    def test_compact_is_a_slim_rail(self):
        conf = L.render_conf(L.Layout("left", "compact", 30))
        self.assertIn("tab_title_max_length 1", conf)       # 1 + 8 = a 9-column rail

    def test_hidden_never_shows_bar(self):
        conf = L.render_conf(L.Layout("left", "hidden"))
        self.assertIn("tab_bar_min_tabs 9999", conf)
        self.assertNotIn("tab_bar_min_tabs 2", conf)

    def test_horizontal_ignores_width(self):
        conf = L.render_conf(L.Layout("bottom", "full", 40))
        self.assertIn("tab_bar_edge bottom", conf)
        self.assertIn("tab_title_max_length 0", conf)

    def test_garbage_is_normalized_not_crashing(self):
        conf = L.render_conf(L.Layout("sideways", "loud", "wide"))
        self.assertIn("tab_bar_edge left", conf)
        self.assertIn("tab_title_max_length %d" % L.DEFAULT_WIDTH, conf)

    def test_every_preset_renders(self):
        for name, (layout, desc) in L.PRESETS.items():
            self.assertTrue(desc)
            self.assertIn("tab_bar_edge", L.render_conf(layout), name)


class TransitionTests(unittest.TestCase):
    def test_mode_cycle_is_full_compact_hidden(self):
        lay = L.Layout("left", "full")
        seen = []
        for _ in range(4):
            lay = L.next_mode(lay)
            seen.append(lay.mode)
        self.assertEqual(seen, ["compact", "hidden", "full", "compact"])

    def test_edge_cycle_visits_every_edge(self):
        lay = L.Layout("left")
        seen = []
        for _ in range(5):
            lay = L.next_edge(lay)
            seen.append(lay.edge)
        self.assertEqual(seen, ["bottom", "top", "right", "left", "bottom"])

    def test_top_is_part_of_the_cycle(self):
        self.assertEqual(L.next_edge(L.Layout("bottom")).edge, "top")
        self.assertEqual(L.next_edge(L.Layout("top")).edge, "right")

    def test_width_clamped_and_leaves_compact(self):
        lay = L.adjust_width(L.Layout("left", "compact", 20), +2)
        self.assertEqual((lay.mode, lay.width), ("full", 22))
        self.assertEqual(L.adjust_width(L.Layout("left", "full", L.WIDTH_MAX), +2).width, L.WIDTH_MAX)
        self.assertEqual(L.adjust_width(L.Layout("left", "full", L.WIDTH_MIN), -2).width, L.WIDTH_MIN)

    def test_preset_lookup(self):
        self.assertEqual(L.preset("zen").mode, "hidden")
        self.assertIsNone(L.preset("nope"))


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_fallback_chain_instance_default_none(self):
        self.assertIsNone(L.load(self.dir, 111))          # never chose one → hands off
        L.pin_default(self.dir, L.Layout("bottom", "full"))
        self.assertEqual(L.load(self.dir, 111).edge, "bottom")
        L.save(self.dir, 111, L.Layout("right", "compact"))
        self.assertEqual(L.load(self.dir, 111).edge, "right")
        self.assertEqual(L.load(self.dir, 222).edge, "bottom")

    def test_files_are_private(self):
        path = L.save(self.dir, 5, L.Layout())
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_corrupt_file_falls_back(self):
        open(os.path.join(self.dir, "layout-9.json"), "w").write("{nope")
        self.assertIsNone(L.load(self.dir, 9))

    def test_no_temp_files_left_behind(self):
        L.save(self.dir, 3, L.Layout())
        self.assertFalse([n for n in os.listdir(self.dir) if n.endswith(".tmp")])

    def test_cleanup_removes_only_dead_instances(self):
        L.save(self.dir, os.getpid(), L.Layout())            # alive
        L.save(self.dir, 2 ** 22 + 12345, L.Layout())        # not a live pid
        L.save(self.dir, None, L.Layout("top"))              # default: never removed
        self.assertEqual(L.cleanup_stale(self.dir), 1)
        names = sorted(os.listdir(self.dir))
        self.assertIn(f"layout-{os.getpid()}.json", names)
        self.assertIn("layout-default.json", names)

    def test_cleanup_keeps_instances_when_proc_is_unavailable(self):
        L.save(self.dir, 424242, L.Layout())
        with mock.patch.object(L.os.path, "isdir", return_value=False):
            self.assertEqual(L.cleanup_stale(self.dir), 0)
        self.assertTrue(os.path.isfile(os.path.join(self.dir, "layout-424242.json")))

    def test_main_prints_nothing_when_user_never_chose(self):
        patcher = mock.patch.object(L, "hypr_focus_on_activate", return_value=None)           # independent of the compositor running the tests
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ["KITTYMUX_STATE"] = self.dir
        os.environ["KITTYMUX_LAYOUT_PID"] = str(os.getpid())
        try:
            import io, contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                L.main()
        finally:
            os.environ.pop("KITTYMUX_STATE"); os.environ.pop("KITTYMUX_LAYOUT_PID")
        self.assertEqual(buf.getvalue(), "")

    def test_legacy_edge_and_base_layout(self):
        cfg = tempfile.mkdtemp()
        open(os.path.join(cfg, "include-tab-edge.conf"), "w").write("# managed\ntab_bar_edge bottom\n")
        self.assertEqual(L.legacy_edge(cfg), "bottom")
        base = L.base_layout(self.dir, 1, cfg)
        self.assertEqual((base.edge, base.mode), ("bottom", "full"))
        L.save(self.dir, 1, L.Layout("right", "compact"))
        self.assertEqual(L.base_layout(self.dir, 1, cfg).edge, "right")
        self.assertIsNone(L.legacy_edge(tempfile.mkdtemp()))
        self.assertEqual(L.base_layout(self.dir, 2, tempfile.mkdtemp()).edge, "right")    # a new kitty follows the last choice

    def test_main_prints_conf_for_forced_pid(self):
        live = os.getpid()      # cleanup_stale() rightly deletes files of dead pids
        L.save(self.dir, live, L.Layout("bottom", "hidden"))
        os.environ["KITTYMUX_STATE"] = self.dir
        os.environ["KITTYMUX_LAYOUT_PID"] = str(live)
        try:
            import io, contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                L.main()
        finally:
            os.environ.pop("KITTYMUX_STATE"); os.environ.pop("KITTYMUX_LAYOUT_PID")
        self.assertIn("tab_bar_edge bottom", buf.getvalue())
        self.assertIn("tab_bar_min_tabs 9999", buf.getvalue())


class CommandTests(unittest.TestCase):
    base = L.Layout("left", "full", 20)

    def test_mode_and_edge(self):
        self.assertEqual(L.apply_command(self.base, "mode", "zen" if False else "hidden").mode, "hidden")
        self.assertEqual(L.apply_command(self.base, "mode").mode, "compact")
        self.assertEqual(L.apply_command(self.base, "edge", "top").edge, "top")
        self.assertEqual(L.apply_command(self.base, "edge").edge, "bottom")

    def test_width_forms(self):
        self.assertEqual(L.apply_command(self.base, "width", "+2").width, 22)
        self.assertEqual(L.apply_command(self.base, "width", "-4").width, 16)
        self.assertEqual(L.apply_command(self.base, "width", "30").width, 30)
        self.assertEqual(L.apply_command(self.base, "width", "999").width, L.WIDTH_MAX)

    def test_preset(self):
        self.assertEqual(L.apply_command(self.base, "preset", "rail").mode, "compact")

    def test_bad_input_raises_helpfully(self):
        for cmd, arg in (("mode", "loud"), ("edge", "diagonal"), ("width", "wide"), ("preset", "nope"), ("bogus", "")):
            with self.assertRaises(ValueError):
                L.apply_command(self.base, cmd, arg)

    def test_describe(self):
        self.assertIn("rail", L.describe(L.Layout("left", "compact")))
        self.assertIn("hidden", L.describe(L.Layout("left", "hidden")))
        self.assertIn("width", L.describe(L.Layout("left", "full", 24)))
        self.assertNotIn("width", L.describe(L.Layout("bottom", "full")))


class DragMathTests(unittest.TestCase):
    def test_left_edge_width_follows_pointer(self):
        # cell 10px: pointer at 280px → 28 cols → tab_title_max_length 20
        self.assertEqual(L.width_from_pointer(280, 10, 1300, "left"), 20)
        self.assertEqual(L.width_from_pointer(380, 10, 1300, "left"), 30)

    def test_right_edge_measures_from_the_other_side(self):
        self.assertEqual(L.width_from_pointer(1020, 10, 1300, "right"), 20)

    def test_minimum_never_goes_compact_or_negative(self):
        self.assertEqual(L.width_from_pointer(0, 10, 1300, "left"), L.WIDTH_MIN)
        self.assertEqual(L.width_from_pointer(-500, 10, 1300, "left"), L.WIDTH_MIN)

    def test_maximum_is_a_third_of_the_window_and_hard_cap(self):
        # 130 cols wide window → a third = 43 cols → 35 after padding (measured against real kitty)
        self.assertEqual(L.max_width_for(130), 35)
        self.assertEqual(L.width_from_pointer(1290, 10, 1300, "left"), 35)
        self.assertLessEqual(L.max_width_for(400), L.WIDTH_MAX)       # huge window: hard cap applies
        # a narrow 60-col window: a third = 20 cols → 12
        self.assertEqual(L.max_width_for(60), 12)
        self.assertGreaterEqual(L.max_width_for(10), L.WIDTH_MIN)     # never below the minimum

    def test_grab_zone(self):
        # bar's inner edge at 280, 10 px cells: the divider is the seam at 270, the hit area ±12 px around it
        self.assertTrue(L.in_grab_zone(270, 280, 10))
        self.assertTrue(L.in_grab_zone(280, 280, 10))
        self.assertTrue(L.in_grab_zone(258, 280, 10))
        self.assertFalse(L.in_grab_zone(257, 280, 10))
        self.assertFalse(L.in_grab_zone(300, 280, 10))
        self.assertFalse(L.in_grab_zone(200, 280, 10))

    def test_bad_cell_width_is_safe(self):
        self.assertEqual(L.width_from_pointer(100, 0, 1300, "left"), L.DEFAULT_WIDTH)

class SnapTabIdTests(unittest.TestCase):
    # two-line tabs with one spacer row between them, header row on tab 11: rows 0-2 | 4-5 | 7-8
    EXT = [(11, 0, 2), (12, 4, 5), (13, 7, 8)]

    def test_rows_inside_a_tab_are_that_tab(self):
        for row, want in ((0, 11), (2, 11), (4, 12), (5, 12), (7, 13), (8, 13)):
            self.assertEqual(L.snap_tab_id(self.EXT, row), want)

    def test_spacer_rows_snap_to_the_nearer_tab(self):
        self.assertEqual(L.snap_tab_id([(11, 0, 1), (12, 3, 4)], 2), 12)          # tie → lower tab
        self.assertEqual(L.snap_tab_id([(11, 0, 1), (12, 4, 5)], 2), 11)          # nearer the upper one
        self.assertEqual(L.snap_tab_id([(11, 0, 1), (12, 4, 5)], 3), 12)          # nearer the lower one

    def test_the_gap_never_means_the_last_tab(self):                               # the actual bug
        self.assertEqual(L.snap_tab_id(self.EXT, 3), 12)
        self.assertEqual(L.snap_tab_id(self.EXT, 6), 13)
        self.assertNotEqual(L.snap_tab_id(self.EXT, 3), 13)

    def test_outside_the_list_is_no_tab(self):
        self.assertEqual(L.snap_tab_id(self.EXT, 9), 0)
        self.assertEqual(L.snap_tab_id(self.EXT, 30), 0)
        self.assertEqual(L.snap_tab_id([(11, 2, 3)], 0), 0)

    def test_synthetic_tabs_are_ignored(self):
        ext = [(11, 0, 1), (12, 3, 4), (-1, 6, 6)]                                 # "+" new-tab button
        self.assertEqual(L.snap_tab_id(ext, 5), 0)                                  # between last tab and "+"
        self.assertEqual(L.snap_tab_id(ext, 6), 0)

    def test_empty(self):
        self.assertEqual(L.snap_tab_id([], 3), 0)
        self.assertEqual(L.snap_tab_id([(0, 0, 5)], 2), 0)


class CollapseButtonTests(unittest.TestCase):
    def test_toggle_flips_between_full_and_rail_and_restores_from_hidden(self):
        full = L.Layout("left", "full", 24)
        self.assertEqual(L.toggle_collapsed(full), L.Layout("left", "compact", 24))
        self.assertEqual(L.toggle_collapsed(L.toggle_collapsed(full)), full)
        self.assertEqual(L.toggle_collapsed(L.Layout("right", "hidden", 20)).mode, "full")

    def test_the_button_is_a_comfortable_target(self):
        # bar 0..420 px, cell 15×22 px: header = 2 rows (44 px), zone starts 5 cells (75 px) from the edge
        z = lambda x, y, **kw: L.in_toggle_zone(x, y, 0, 420, 0, 15, 22, kw.pop("compact", False), **kw)
        self.assertTrue(z(350, 10))
        self.assertTrue(z(380, 40))                  # the second header row counts too
        self.assertFalse(z(300, 10))                 # the title area is not a button
        self.assertFalse(z(400, 10))                 # inner edge: the resize grab zone wins
        self.assertFalse(z(380, 50))                 # below the header
        zone_w = 420 - 1.5 * 15 - (420 - 5 * 15)
        self.assertGreaterEqual(zone_w, 45)          # at least ~44 px wide

    def test_a_one_row_header_only_counts_one_row(self):
        self.assertFalse(L.in_toggle_zone(380, 30, 0, 420, 0, 15, 22, False, 1))

    def test_release_slop_forgives_a_wobbly_click(self):
        self.assertFalse(L.in_toggle_zone(335, 20, 0, 420, 0, 15, 22, False))
        self.assertTrue(L.in_toggle_zone(335, 20, 0, 420, 0, 15, 22, False, slop=11))
        self.assertFalse(L.in_toggle_zone(400, 20, 0, 420, 0, 15, 22, False, slop=11))   # never into the resize edge

    def test_header_is_two_rows_only_when_the_bar_and_kittys_per_tab_cap_allow(self):
        self.assertEqual(L.header_rows(30, 4), 2)
        self.assertEqual(L.header_rows(5, 4), 1)                  # short bar
        self.assertEqual(L.header_rows(30, 3), 1)                 # tab_title_max_lines 3: header+title+subtitle must fit
        self.assertEqual(L.header_rows(30, 3, compact=True), 2)   # the rail's tab 1 is header + one row

    def test_the_whole_rail_header_is_the_expand_button(self):
        z = lambda x, y: L.in_toggle_zone(x, y, 0, 135, 0, 15, 22, True)
        self.assertTrue(z(10, 5))
        self.assertTrue(z(100, 30))
        self.assertFalse(z(10, 50))


class DefaultFollowsLastChoiceTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_an_instances_choice_becomes_the_default_for_new_kitties(self):
        L.save(self.d, 111, L.Layout("right", "compact", 24))
        self.assertEqual(L.load(self.d, 222), L.Layout("right", "compact", 24))     # a different, new kitty
        L.save(self.d, 333, L.Layout("top", "full", 20))                            # the latest choice wins
        self.assertEqual(L.load(self.d, 444), L.Layout("top", "full", 20))
        self.assertEqual(L.load(self.d, 111), L.Layout("right", "compact", 24))     # a running one keeps its own

    def test_a_pinned_default_is_not_overwritten(self):
        L.pin_default(self.d, L.Layout("left", "full", 28))
        L.save(self.d, 111, L.Layout("bottom", "full", 20))
        self.assertEqual(L.load(self.d, 999), L.Layout("left", "full", 28))
        self.assertEqual(L.load(self.d, 111), L.Layout("bottom", "full", 20))

    def test_clearing_unpins_and_forgets(self):
        L.pin_default(self.d, L.Layout("left", "full", 28))
        L.clear_default(self.d)
        self.assertIsNone(L.load(self.d, 999))
        L.save(self.d, 111, L.Layout("top", "full", 20))
        self.assertEqual(L.load(self.d, 999), L.Layout("top", "full", 20))


class DragTargetTests(unittest.TestCase):
    # tab 1 is tall (header): rows 2-5; tab 2 rows 7-8; tab 3 rows 10-11; tab 4 rows 13-14
    E = [(1, 2, 5), (2, 7, 8), (3, 10, 11), (4, 13, 14)]

    def test_dragging_down_a_tab_counts_only_past_its_midpoint(self):
        # dragging tab 2 down over tab 3 (rows 10-11, midpoint 11.0)
        self.assertEqual(L.drag_target(self.E, 2, 3, 10.2), 2)       # just touched it: nothing yet
        self.assertEqual(L.drag_target(self.E, 2, 3, 10.9), 2)
        self.assertEqual(L.drag_target(self.E, 2, 3, 11.1), 3)       # past the middle: swap

    def test_dragging_up_mirrors_it(self):
        # dragging tab 3 up over tab 2 (rows 7-8, midpoint 8.0)
        self.assertEqual(L.drag_target(self.E, 3, 2, 8.8), 3)
        self.assertEqual(L.drag_target(self.E, 3, 2, 7.9), 2)

    def test_a_tall_tab_needs_the_pointer_past_its_own_middle(self):
        # dragging tab 2 up over the tall tab 1 (rows 2-5, midpoint 4.0)
        self.assertEqual(L.drag_target(self.E, 2, 1, 5.5), 2)
        self.assertEqual(L.drag_target(self.E, 2, 1, 3.5), 1)

    def test_over_itself_nothing_or_unknown_ids_pass_through(self):
        self.assertEqual(L.drag_target(self.E, 2, 2, 7.5), 2)
        self.assertEqual(L.drag_target(self.E, 2, 0, 9.0), 0)
        self.assertEqual(L.drag_target(self.E, 2, -1, 9.0), -1)     # the "+" button
        self.assertEqual(L.drag_target(self.E, 99, 3, 10.5), 3)     # dragged tab not in the bar (another window's)


class HitAreaTests(unittest.TestCase):
    def test_hit_area_is_the_two_divider_columns_and_nothing_else(self):
        edge, cw = 390.0, 15.0
        self.assertTrue(L.in_grab_zone(edge - 2 * cw, edge, cw))                 # left end: the first divider column
        self.assertFalse(L.in_grab_zone(edge - 2 * cw - 1, edge, cw))            # the column of tab numbers / state marks is NOT grabbable
        self.assertTrue(L.in_grab_zone(edge - 1, edge, cw))                      # right end: the bar's last pixel

    def test_hit_area_is_centred_on_the_visible_lines(self):
        edge, cw = 390.0, 15.0
        centre = edge - L.DIVIDER_CELLS * cw
        for dx in (-14, -7, 0, 7, 14):
            self.assertTrue(L.in_grab_zone(centre + dx, edge, cw), dx)
        self.assertEqual(sum(L.in_grab_zone(x, edge, cw) for x in range(0, 400)), 2 * int(cw) + 1)   # ~30 px: a comfortable target

    def test_small_cells_still_get_a_usable_target(self):
        edge, cw = 200.0, 8.0
        width = sum(L.in_grab_zone(x, edge, cw) for x in range(0, 300))
        self.assertGreaterEqual(width, 2 * int(L.GRAB_MIN_PX))

    def test_collapse_button_stops_where_the_hit_area_starts(self):
        edge, cw = 390.0, 15.0
        for x in range(0, 400):
            self.assertFalse(L.in_grab_zone(x, edge, cw) and L.in_toggle_zone(x, 30, edge - 200, edge, 0, cw, 20, False, 2, 0.0), x)


class EdgeGeometryTests(unittest.TestCase):
    def test_left_bar_lines_and_hit_strip_start_at_the_pane_area(self):
        g = L.edge_geometry("left", 390, 1590, 15, 33)
        self.assertEqual(g["lines"], [(390, 394, 700), (394, 398, 950)])         # 4 px each at a 15 px cell: the 700 line touches the bar
        self.assertEqual(g["hit"], (390, 404))                                   # the 8 px of lines plus 6 px of slop
        self.assertLessEqual(g["hit"][1] - 390, 33)                              # never wider than the padding

    def test_right_bar_is_mirrored(self):
        g = L.edge_geometry("right", 10, 1200, 15, 33)
        self.assertEqual(g["lines"], [(1196, 1200, 700), (1192, 1196, 950)])
        self.assertEqual(g["hit"], (1186, 1200))

    def test_no_room_means_no_native_divider(self):
        self.assertIsNone(L.edge_geometry("left", 390, 1590, 15, 9))             # padding too small: the cell divider is used instead
        self.assertIsNone(L.edge_geometry("top", 0, 100, 15, 40))
        self.assertIsNone(L.edge_geometry("left", 0, 100, 0, 40))

    def test_lines_shrink_to_fit_a_small_padding(self):
        g = L.edge_geometry("left", 100, 900, 30, 12)                            # a big font but only 12 px of padding
        w = g["lines"][1][1] - g["lines"][0][0]
        self.assertLessEqual(w, 12)
        self.assertGreaterEqual(g["lines"][0][1] - g["lines"][0][0], 3)

    def test_bar_side_grab_zone_hugs_the_edge_when_the_divider_is_native(self):
        self.assertTrue(L.in_grab_zone(385, 390, 15, native=True))
        self.assertFalse(L.in_grab_zone(360, 390, 15, native=True))               # tab content stays clickable
        self.assertTrue(L.in_grab_zone(375, 390, 15))                             # cell divider: centred one cell in


class AttentionConfTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_hyprland_option_is_read_and_anything_else_means_unknown(self):
        ok = lambda text: (lambda *a, **k: types.SimpleNamespace(stdout=text))             # noqa: E731
        env = {"HYPRLAND_INSTANCE_SIGNATURE": "x"}
        self.assertTrue(L.hypr_focus_on_activate(ok('{"option":"misc:focus_on_activate","int":1}'), env))
        self.assertFalse(L.hypr_focus_on_activate(ok('{"option":"misc:focus_on_activate","int":0}'), env))
        self.assertIsNone(L.hypr_focus_on_activate(ok("not json"), env))
        self.assertIsNone(L.hypr_focus_on_activate(ok('{"int":1}'), {}))                    # not Hyprland: no assumption
        self.assertIsNone(L.hypr_focus_on_activate(mock.Mock(side_effect=OSError), env))    # hyprctl missing

    def test_the_alert_request_is_switched_off_only_when_it_would_steal_focus(self):
        self.assertIn("window_alert_on_bell no", L.attention_conf(self.d, True))
        self.assertEqual(L.attention_conf(self.d, False), "")
        self.assertEqual(L.attention_conf(self.d, None), "")

    def test_the_user_can_insist(self):
        open(os.path.join(self.d, "attention-on"), "w").close()
        self.assertEqual(L.attention_conf(self.d, True), "")
        self.assertTrue(L.attention_allowed(self.d, True))
        self.assertTrue(L.attention_allowed(tempfile.mkdtemp(), True, {"KITTYMUX_ATTENTION": "1"}))


if __name__ == "__main__":
    unittest.main()


class CoverTests(unittest.TestCase):
    """The pixel Agents panel lists every tab, so the cell bar hides while it shows (wave 3.1: both drew the same tabs)."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.k = os.getppid()                  # a kitty that is alive for the whole test: a cover needs its kitty

    @staticmethod
    def dead_pid() -> int:
        import subprocess
        p = subprocess.Popen(["true"])
        p.wait()
        return p.pid

    def test_a_live_panel_covers_its_kitty_only(self):
        L.cover(self.dir, self.k, os.getpid())
        self.assertTrue(L.covered(self.dir, self.k))
        self.assertFalse(L.covered(self.dir, 4243))
        self.assertEqual(L.cover_conf(self.dir, self.k), "tab_bar_min_tabs 9999\n")
        self.assertEqual(L.cover_conf(self.dir, 4243), "")
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.dir, f"bar-covered-{self.k}")).st_mode), 0o600)

    def test_a_dead_panel_never_hides_the_bar(self):
        L.cover(self.dir, self.k, self.dead_pid())
        self.assertFalse(L.covered(self.dir, self.k))
        self.assertEqual(L.cover_conf(self.dir, self.k), "")

    def test_uncover_removes_only_its_own_cover(self):
        L.cover(self.dir, self.k, os.getpid())
        self.assertFalse(L.uncover(self.dir, self.k, os.getpid() + 1))     # another panel's cover stays
        self.assertTrue(L.covered(self.dir, self.k))
        self.assertTrue(L.uncover(self.dir, self.k, os.getpid()))
        self.assertFalse(L.covered(self.dir, self.k))
        self.assertFalse(L.uncover(self.dir, self.k, os.getpid()))         # nothing left: no change, no reload needed

    def test_the_switch_off_keeps_the_bar(self):
        L.cover(self.dir, self.k, os.getpid())
        open(os.path.join(self.dir, "pxcover-off"), "w").close()
        self.assertEqual(L.cover_conf(self.dir, self.k), "")

    def test_main_hides_the_bar_after_the_layout(self):
        L.save(self.dir, os.getpid(), L.Layout("left", "full"))
        L.cover(self.dir, os.getpid(), os.getpid())
        with mock.patch.object(L, "hypr_focus_on_activate", return_value=None), \
             mock.patch.dict(os.environ, KITTYMUX_STATE=self.dir, KITTYMUX_LAYOUT_PID=str(os.getpid())):
            import io, contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                L.main()
        out = buf.getvalue()
        self.assertIn("tab_bar_min_tabs 2", out)
        self.assertGreater(out.index("tab_bar_min_tabs 9999"), out.index("tab_bar_min_tabs 2"))   # the later line wins

    def test_cleanup_drops_only_a_cover_whose_kitty_is_gone(self):
        """Another kitty loading its config must not take a dead panel's cover from a LIVE kitty: that kitty's scanner sweeps it and reloads."""
        L.cover(self.dir, self.dead_pid(), os.getpid())                # the watched kitty is gone
        L.cover(self.dir, os.getpid(), self.dead_pid())                # a live kitty, its panel died
        L.cleanup_stale(self.dir)
        names = os.listdir(self.dir)
        self.assertIn(f"bar-covered-{os.getpid()}", names)
        self.assertEqual([n for n in names if n.startswith("bar-covered-") and n != f"bar-covered-{os.getpid()}"], [])
        self.assertTrue(L.sweep_cover(self.dir, os.getpid()))

    def test_a_reused_pid_is_not_the_panel_or_the_kitty_that_made_the_cover(self):
        with open(os.path.join(self.dir, f"bar-covered-{self.k}"), "w") as f:
            f.write(f"{os.getpid()} 1 1")                              # this pid, but another process's start times
        self.assertFalse(L.covered(self.dir, self.k))
        L.cover(self.dir, os.getpid(), os.getpid())
        self.assertTrue(L.covered(self.dir, os.getpid()))

    def test_an_oversized_or_junk_cover_file_is_ignored(self):
        with open(os.path.join(self.dir, f"bar-covered-{self.k}"), "w") as f:
            f.write("9" * 100000)
        self.assertFalse(L.covered(self.dir, self.k))
        with open(os.path.join(self.dir, "bar-covered-4243"), "w") as f:
            f.write("not a pid")
        self.assertFalse(L.covered(self.dir, 4243))


class SweepCoverTests(CoverTests):
    def test_sweep_removes_a_dead_panels_cover_and_says_so(self):
        L.cover(self.dir, self.k, self.dead_pid())
        self.assertTrue(L.sweep_cover(self.dir, self.k))          # the kitty must reload to get its bar back
        self.assertFalse(os.path.exists(os.path.join(self.dir, f"bar-covered-{self.k}")))
        self.assertFalse(L.sweep_cover(self.dir, self.k))

    def test_sweep_leaves_a_live_panel_alone(self):
        L.cover(self.dir, self.k, os.getpid())
        self.assertFalse(L.sweep_cover(self.dir, self.k))
        self.assertTrue(L.covered(self.dir, self.k))


class AttachTests(CoverTests):
    """An attached bar client drawn over the bar (kittymux_layout.attach): the cover's record under its own name, never mistaken for a cover."""

    def test_a_live_bar_client_attaches_and_detaches(self):
        self.assertTrue(L.attach(self.dir, self.k, os.getpid()))
        self.assertTrue(L.attached(self.dir, self.k))
        self.assertFalse(L.covered(self.dir, self.k))                         # attached is not covered: the bar keeps its place
        self.assertFalse(L.attach(self.dir, self.k, os.getpid()))             # nothing changed
        self.assertFalse(L.detach(self.dir, self.k, os.getpid() + 1))         # only the owner lets go
        self.assertTrue(L.detach(self.dir, self.k, os.getpid()))
        self.assertFalse(L.attached(self.dir, self.k))

    def test_a_dead_bar_client_does_not_count_and_is_swept(self):
        L.attach(self.dir, self.k, self.dead_pid())
        self.assertFalse(L.attached(self.dir, self.k))
        self.assertTrue(L.sweep_attached(self.dir, self.k))
        self.assertFalse(os.path.exists(os.path.join(self.dir, f"bar-attached-{self.k}")))
        self.assertFalse(L.sweep_attached(self.dir, self.k))


class PxbarPaddingTests(unittest.TestCase):
    def test_parse_padding_handles_one_two_three_and_four_values(self):
        self.assertEqual(L.parse_padding("window_padding_width 10\n"), (10.0, 10.0, 10.0, 10.0))
        self.assertEqual(L.parse_padding("window_padding_width 8 4\n"), (8.0, 4.0, 8.0, 4.0))
        self.assertEqual(L.parse_padding("window_padding_width 2 4 6\n"), (2.0, 4.0, 6.0, 4.0))
        self.assertEqual(L.parse_padding("window_padding_width 1 2 3 4 # comment\n"), (1.0, 2.0, 3.0, 4.0))

    def test_pxbar_padding_lifts_zero_and_preserves_larger_user_padding(self):
        inherit = (-1.0, -1.0, -1.0, -1.0)             # explicit: never the developer's own kitty.conf (CodeRabbit on #49)
        self.assertEqual(L.pxbar_padding_conf((0.0, 0.0, 0.0, 0.0), inherit), "window_padding_width 6 8 6 8\n")
        self.assertEqual(L.pxbar_padding_conf((10.0, 10.0, 10.0, 10.0), inherit), "")
        self.assertEqual(L.pxbar_padding_conf((12.0, 2.0, 12.0, 0.0), inherit), "window_padding_width 12 8 12 8\n")
        self.assertGreaterEqual(L.PXBAR_MIN_PADDING[1] * 4 / 3, L.EDGE_MIN_PAD_PX)
        self.assertGreaterEqual(L.PXBAR_MIN_PADDING[3] * 4 / 3, L.EDGE_MIN_PAD_PX)

    def test_a_small_negative_single_window_padding_is_explicit_as_kitty_reads_it(self):
        # kitty uses single_window_padding_width when it is > -0.1: -0.0625 overrides, -0.1 and -1 inherit
        big = (10.0, 10.0, 10.0, 10.0)
        self.assertEqual(L.pxbar_padding_conf(big, (-0.0625, -1.0, -0.1, 20.0)), "single_window_padding_width 6 -1 -0.1 20\n")
        self.assertEqual(L.pxbar_padding_conf(big, (-1.0, -0.1, -0.5, 30.0)), "")

    def test_the_card_owns_its_spacing_margin_outside_and_opt_in_compact_padding_inside(self):
        """By default user padding is preserved (only lifted to PXBAR_MIN_PADDING); opting into `card-padding`
        switches to compact Rex card padding (3 8 3 8), and both paths keep inactive split borders matched to background."""
        import kittymux_switches as SW
        with mock.patch.dict(os.environ, {}, clear=False), tempfile.TemporaryDirectory() as d:
            os.environ.pop("KITTYMUX_CARD_PADDING", None)
            open(os.path.join(d, "pxbar-on"), "w").close()
            # Default (card-padding off): 25 pt user padding stays untouched; 0 pt is lifted to 6 8 6 8
            with mock.patch.object(L, "_read_conf_state", return_value=("background #16131f\nforeground #ece4d9\n", True)):
                big = L.gated_conf((0, 50, 0), d, slangc=True, existing_padding=(25.0,) * 4, existing_single_padding=(-1.0,) * 4)
                self.assertIn("window_margin_width 6 6 6 0", big)
                self.assertIn("single_window_margin_width -1", big)
                self.assertNotIn("window_padding_width", big)
                self.assertIn("inactive_border_color #16131f", big)
                self.assertIn("window_title_bar_active_background #16131f", big)

                zero = L.gated_conf((0, 50, 0), d, slangc=True, existing_padding=(0.0,) * 4, existing_single_padding=(-1.0,) * 4)
                self.assertIn("window_margin_width 6 6 6 0", zero)
                self.assertIn("window_padding_width 6 8 6 8", zero)
                self.assertIn("inactive_border_color #16131f", zero)

                # Selected theme override ($KITTYMUX_STATE/theme.conf) wins over kitty.conf for borders, headers & panefocus
                with open(os.path.join(d, "theme.conf"), "w", encoding="utf-8") as f:
                    f.write("background #1e1e2e\nforeground #cdd6f4\nactive_border_color #f38ba8\n")
                themed = L.gated_conf((0, 50, 0), d, slangc=True, existing_padding=(25.0,) * 4, existing_single_padding=(-1.0,) * 4)
                self.assertIn("inactive_border_color #1e1e2e", themed)
                self.assertIn("window_title_bar_active_background #1e1e2e", themed)
                self.assertIn("window_title_bar_active_foreground #cdd6f4", themed)
                with open(os.path.join(d, "shaders", "kittymux-panefocus.pipeline"), encoding="utf-8") as f:
                    self.assertIn("var float HL_R = 0.9529", f.read())

            # Opt-in (`card-padding` on): compact 3 8 3 8 inside the card regardless of theme padding
            SW.set_switch(d, "card-padding", True)
            with mock.patch.object(L, "_read_conf_state", return_value=("background #16131f\nforeground #ece4d9\n", True)):
                for pads in ((0.0,) * 4, (25.0,) * 4):
                    out = L.gated_conf((0, 50, 0), d, slangc=True, existing_padding=pads, existing_single_padding=(-1.0,) * 4)
                    self.assertIn("window_margin_width 6 6 6 0", out)
                    self.assertIn("window_padding_width 3 8 3 8", out)
                    self.assertIn("single_window_padding_width -1", out)
                    self.assertIn("inactive_border_color #1e1e2e", out)
        # the bar's side padding must hold kitty's native divider (at 1x: pt -> px is 4/3), or the cell divider's grab zone
        # takes back the row ends and the close cross cannot be clicked (smoke_pxbar caught it with 7 pt)
        self.assertGreaterEqual(L.CARD_PADDING_PT[3] * 4 / 3, L.EDGE_MIN_PAD_PX)
        self.assertGreaterEqual(L.CARD_PADDING_PT[1] * 4 / 3, L.EDGE_MIN_PAD_PX)
        m = L.CARD_MARGIN_PT
        self.assertGreaterEqual(min(m[:3]) * 4 / 3, 5 * 1.5)      # pt -> px at 96 dpi covers CARD_M at the largest picture scale

    def test_pane_headers_follow_the_mode_and_cycle(self):
        d = tempfile.mkdtemp()
        open(os.path.join(d, "pxbar-on"), "w").close()
        self.assertEqual(L.header_mode(d), "splits")
        for mode, n in (("always", 1), ("never", 0), ("splits", 2)):
            L.set_header_mode(mode, d)
            self.assertIn(f"window_title_bar_min_windows {n}", L.gated_conf((0, 50, 0), d, slangc=True))
        self.assertEqual(L.set_header_mode("cycle", d), "never")
        self.assertEqual(L.set_header_mode("cycle", d), "always")
        with self.assertRaises(ValueError):
            L.set_header_mode("sometimes", d)
        self.assertNotIn("window_title_bar_min_windows", L.gated_conf((0, 49, 1), d, slangc=True))

    def test_the_outline_pipeline_carries_the_highlight_colour(self):
        text = L.panefocus_pipeline_text(0x9AD98A)
        self.assertIn("var float HL_R = 0.6039", text)
        self.assertIn("shaders kittymux-panefocus", text)
        d = tempfile.mkdtemp()
        path = L.panefocus_pipeline(d, 0x9AD98A)
        self.assertTrue(os.path.islink(os.path.join(os.path.dirname(path), "kittymux-panefocus.slang")))

    def test_the_cursor_trail_is_opt_in_and_needs_kitty_0_37(self):
        d = tempfile.mkdtemp()
        self.assertNotIn("cursor_trail", L.gated_conf((0, 50, 0), d))
        import kittymux_switches as SW
        open(os.path.join(d, SW.BY_ID["trail"].flag_on), "w").close()
        out = L.gated_conf((0, 50, 0), d)
        self.assertIn("cursor_trail 3", out)
        self.assertIn("cursor_trail_start_threshold 3", out)
        self.assertNotIn("cursor_trail", L.gated_conf((0, 36, 9), d))

    def test_inactive_borders_take_the_background_and_the_last_line_wins(self):
        self.assertEqual(L.conf_value("background #000000\n# background #ffffff\nforeground #fff\nbackground   #16131f\n", "background"), "#16131f")
        self.assertEqual(L.conf_value("", "background"), "")
        conf = L.card_spacing_conf("#16131f", "#ece4d9")
        self.assertIn("inactive_border_color #16131f", conf)
        self.assertIn("window_title_bar_active_background #16131f", conf)       # Rex: the header is the pane's own background
        self.assertIn("window_title_bar_active_foreground #ece4d9", conf)
        self.assertIn("window_title_bar_inactive_foreground " + L._mix("#ece4d9", "#16131f", 0.55), conf)
        self.assertFalse(any(x.startswith("inactive_border_color") for x in L.card_spacing_conf("none")))

    def test_your_own_padding_can_stay_and_is_only_lifted(self):
        import kittymux_switches as SW
        with mock.patch.dict(os.environ, {}, clear=False), tempfile.TemporaryDirectory() as d:
            os.environ.pop("KITTYMUX_CARD_PADDING", None)
            open(os.path.join(d, "pxbar-on"), "w").close()
            SW.set_switch(d, "card-padding", True)
            open(os.path.join(d, SW.BY_ID["card-padding"].off_file()), "w").close()   # legacy pane-padding-mine overrides card-padding-on
            big = L.gated_conf((0, 50, 0), d, slangc=True, existing_padding=(25.0,) * 4, existing_single_padding=(-1.0,) * 4)
            self.assertIn("window_margin_width 6 6 6 0", big)
            self.assertNotIn("window_padding_width", big)                   # yours stays
            zero = L.gated_conf((0, 50, 0), d, slangc=True, existing_padding=(0.0,) * 4, existing_single_padding=(-1.0,) * 4)
            self.assertIn("window_padding_width 6 8 6 8", zero)
        out_single_mix = L.pxbar_padding_conf((10.0, 10.0, 10.0, 10.0), (-1.0, 2.0, 12.0, -1.0))
        self.assertEqual(out_single_mix, "single_window_padding_width -1 8 12 -1\n")

    def test_the_card_switch_picks_the_card_pipeline(self):
        d = tempfile.mkdtemp()
        open(os.path.join(d, "pxbar-on"), "w").close()
        pads = dict(existing_padding=(0.0, 0.0, 0.0, 0.0), existing_single_padding=(-1.0, -1.0, -1.0, -1.0))
        rail = L.gated_conf((0, 50, 0), d, slangc=True, **pads)
        self.assertIn(L.PXBAR_PIPELINE, rail)
        self.assertNotIn(L.PXBAR_CARD_PIPELINE, rail)
        open(os.path.join(d, "pxcard-on"), "w").close()
        card = L.gated_conf((0, 50, 0), d, slangc=True, **pads)
        self.assertIn(" " + L.PXBAR_CARD_PIPELINE, [x for x in card.splitlines() if x.startswith("custom_shaders ")][0] + " ")
        self.assertIn("kittymux-panefocus.pipeline", card)                # Rex's outline on the pane you are in
        self.assertIn("active_border_color none", card)
        self.assertIn("window_margin_width", card)
        self.assertTrue(os.path.exists(L.PXBAR_CARD_PIPELINE))
        os.unlink(os.path.join(d, "pxbar-on"))
        self.assertNotIn("kittymux-pxbar", L.gated_conf((0, 50, 0), d, slangc=True, **pads))      # the card alone draws nothing
        self.assertNotIn("window_margin_width", L.gated_conf((0, 50, 0), d, slangc=True, **pads))

    def test_bounded_config_read_skips_oversized_kitty_conf(self):
        with tempfile.TemporaryDirectory() as cfg:
            with open(os.path.join(cfg, "kitty.conf"), "w", encoding="utf-8") as f:
                f.write("window_padding_width 20\n" + ("# pad\n" * 60000))
            self.assertIsNone(L._read_conf_bounded(cfg))
            self.assertEqual(L.configured_padding(cfg), (0.0, 0.0, 0.0, 0.0))

    def test_padding_set_in_an_included_file_is_the_users_padding(self):
        # 2026-11-28: a padding of 25 in an included file (HyDE's hyde.conf) was not seen, so the geninclude lowered it to 6 6 6 4
        with tempfile.TemporaryDirectory() as cfg:
            os.makedirs(os.path.join(cfg, "themes"))
            with open(os.path.join(cfg, "kitty.conf"), "w", encoding="utf-8") as f:
                f.write("include hyde.conf\nglobinclude themes/*.conf\ninclude kitty.conf\ninclude missing.conf\ngeninclude gen.py\n")
            with open(os.path.join(cfg, "hyde.conf"), "w", encoding="utf-8") as f:
                f.write("window_padding_width 25\n")
            with open(os.path.join(cfg, "themes", "a.conf"), "w", encoding="utf-8") as f:
                f.write("single_window_padding_width 30 -1 -1 -1\n")
            self.assertEqual(L.configured_padding(cfg), (25.0, 25.0, 25.0, 25.0))
            text = L._read_conf_bounded(cfg)
            self.assertEqual(L.parse_single_window_padding(text), (30.0, -1.0, -1.0, -1.0))
            self.assertEqual(L.pxbar_padding_conf(L.parse_padding(text), L.parse_single_window_padding(text)), "")

    def test_a_nested_include_is_relative_to_the_file_that_includes_it(self):
        with tempfile.TemporaryDirectory() as cfg:
            os.makedirs(os.path.join(cfg, "sub"))
            with open(os.path.join(cfg, "kitty.conf"), "w", encoding="utf-8") as f:
                f.write("include sub/a.conf\n")
            with open(os.path.join(cfg, "sub", "a.conf"), "w", encoding="utf-8") as f:
                f.write("include b.conf\n")
            with open(os.path.join(cfg, "sub", "b.conf"), "w", encoding="utf-8") as f:
                f.write("window_padding_width 22\n")
            self.assertEqual(L.configured_padding(cfg), (22.0, 22.0, 22.0, 22.0))

    def test_globinclude_follows_a_recursive_pattern(self):
        with tempfile.TemporaryDirectory() as cfg:
            os.makedirs(os.path.join(cfg, "themes", "deep"))
            with open(os.path.join(cfg, "kitty.conf"), "w", encoding="utf-8") as f:
                f.write("globinclude themes/**/*.conf\n")
            with open(os.path.join(cfg, "themes", "deep", "pad.conf"), "w", encoding="utf-8") as f:
                f.write("window_padding_width 18\n")
            self.assertEqual(L.configured_padding(cfg), (18.0, 18.0, 18.0, 18.0))

    def test_globinclude_double_star_also_matches_the_folder_itself(self):
        with tempfile.TemporaryDirectory() as cfg:
            os.makedirs(os.path.join(cfg, "themes"))
            with open(os.path.join(cfg, "kitty.conf"), "w", encoding="utf-8") as f:
                f.write("globinclude themes/**/*.conf\n")
            with open(os.path.join(cfg, "themes", "pad.conf"), "w", encoding="utf-8") as f:
                f.write("window_padding_width 21\n")
            self.assertEqual(L.configured_padding(cfg), (21.0, 21.0, 21.0, 21.0))

    def test_a_globinclude_over_a_huge_tree_is_not_walked_and_the_padding_is_unknown(self):
        with tempfile.TemporaryDirectory() as cfg:
            for i in range(L._MAX_GLOB_ENTRIES // 8 + 2):
                os.makedirs(os.path.join(cfg, "themes", f"d{i}", "a", "b", "c", "d", "e", "f", "g"))
            with open(os.path.join(cfg, "kitty.conf"), "w", encoding="utf-8") as f:
                f.write("window_padding_width 2\nglobinclude themes/**/*.conf\n")
            self.assertEqual(L._read_conf_state(cfg), (None, False))

    def test_a_very_deep_folder_chain_stops_at_the_depth_limit(self):
        with tempfile.TemporaryDirectory() as cfg:
            deep = os.path.join(cfg, "themes", *(["d"] * (L._MAX_GLOB_DEPTH + 4)))
            os.makedirs(deep)
            with open(os.path.join(cfg, "kitty.conf"), "w", encoding="utf-8") as f:
                f.write("window_padding_width 2\nglobinclude themes/**/*.conf\n")
            self.assertEqual(L._read_conf_state(cfg), (None, False))

    def test_repeated_double_stars_are_one_and_never_recurse_without_bound(self):
        with tempfile.TemporaryDirectory() as cfg:
            os.makedirs(os.path.join(cfg, "themes", "dark"))
            with open(os.path.join(cfg, "themes", "dark", "pad.conf"), "w", encoding="utf-8") as f:
                f.write("window_padding_width 17\n")
            with open(os.path.join(cfg, "kitty.conf"), "w", encoding="utf-8") as f:
                f.write("globinclude themes/" + "**/" * 2000 + "*.conf\n")
            self.assertEqual(L.configured_padding(cfg), (17.0, 17.0, 17.0, 17.0))

    def test_a_pattern_with_too_many_segments_is_not_read(self):
        with tempfile.TemporaryDirectory() as cfg:
            with open(os.path.join(cfg, "kitty.conf"), "w", encoding="utf-8") as f:
                f.write("window_padding_width 2\nglobinclude " + "*/" * (L._MAX_GLOB_DEPTH + 2) + "*.conf\n")
            self.assertEqual(L._read_conf_state(cfg), (None, False))

    def test_a_folder_full_of_other_files_is_not_read_past_the_budget(self):
        with tempfile.TemporaryDirectory() as cfg:
            os.makedirs(os.path.join(cfg, "themes"))
            for i in range(L._MAX_GLOB_ENTRIES + 1):
                open(os.path.join(cfg, "themes", f"{i}.txt"), "w").close()
            with open(os.path.join(cfg, "kitty.conf"), "w", encoding="utf-8") as f:
                f.write("globinclude themes/*.conf\n")
            self.assertEqual(L._read_conf_state(cfg), (None, False))

    def test_a_wildcard_before_double_star_is_expanded(self):
        with tempfile.TemporaryDirectory() as cfg:
            os.makedirs(os.path.join(cfg, "themes", "dark"))
            with open(os.path.join(cfg, "kitty.conf"), "w", encoding="utf-8") as f:
                f.write("globinclude themes/*/**/*.conf\n")
            with open(os.path.join(cfg, "themes", "dark", "pad.conf"), "w", encoding="utf-8") as f:
                f.write("window_padding_width 19\n")
            self.assertEqual(L.configured_padding(cfg), (19.0, 19.0, 19.0, 19.0))

    def test_a_globinclude_naming_too_many_files_is_not_read(self):
        with tempfile.TemporaryDirectory() as cfg:
            os.makedirs(os.path.join(cfg, "themes"))
            for i in range(L._MAX_GLOB_MATCHES + 1):
                open(os.path.join(cfg, "themes", f"{i}.conf"), "w").close()
            with open(os.path.join(cfg, "kitty.conf"), "w", encoding="utf-8") as f:
                f.write("globinclude themes/*.conf\n")
            self.assertEqual(L._read_conf_state(cfg), (None, False))

    def test_padding_is_left_alone_when_an_include_is_too_big_to_read(self):
        with tempfile.TemporaryDirectory() as cfg:
            with open(os.path.join(cfg, "kitty.conf"), "w", encoding="utf-8") as f:
                f.write("window_padding_width 2\ninclude huge.conf\n")
            with open(os.path.join(cfg, "huge.conf"), "w", encoding="utf-8") as f:
                f.write("# " + "x" * (L._MAX_CONF_BYTES + 10) + "\nwindow_padding_width 30\n")
            self.assertEqual(L._read_conf_state(cfg), (None, False))
            with mock.patch.dict(os.environ, {"KITTY_CONFIG_DIRECTORY": cfg}):
                self.assertEqual(L.pxbar_padding_conf(), "")

    def test_a_later_line_after_an_include_still_wins(self):
        with tempfile.TemporaryDirectory() as cfg:
            with open(os.path.join(cfg, "kitty.conf"), "w", encoding="utf-8") as f:
                f.write("include base.conf\nwindow_padding_width 3\n")
            with open(os.path.join(cfg, "base.conf"), "w", encoding="utf-8") as f:
                f.write("window_padding_width 25\n")
            self.assertEqual(L.configured_padding(cfg), (3.0, 3.0, 3.0, 3.0))

    def test_install_checkout_migration_preserves_include_order(self):
        import subprocess
        install_sh = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "install.sh")
        with tempfile.TemporaryDirectory() as td:
            conf = os.path.join(td, "kitty.conf")
            with open(conf, "w", encoding="utf-8") as f:
                f.write(
                    "include hyde.conf\n"
                    "include /home/user/kittymux/kittymux.conf\n"
                    "include /home/user/.config/kitty/include-tab-edge.conf\n"
                    "geninclude /home/user/kittymux/python/kittymux_layout.py\n"
                )
            script = (
                'set -euo pipefail; KITTY_CONF="$1"; '
                f'eval "$(sed -n \'/^replace_checkout_include()/,/^}}/p\' "{install_sh}")"; '
                'replace_checkout_include "include" "/kittymux.conf" "include /home/user/kirx/kittymux.conf"; '
                'replace_checkout_include "geninclude" "/python/kittymux_layout.py" "geninclude /home/user/kirx/python/kittymux_layout.py"'
            )
            subprocess.run(["bash", "-c", script, "_", conf], check=True)
            with open(conf, encoding="utf-8") as f:
                lines = [ln.strip() for ln in f if ln.strip()]
            self.assertEqual(lines, [
                "include hyde.conf",
                "include /home/user/kirx/kittymux.conf",
                "include /home/user/.config/kitty/include-tab-edge.conf",
                "geninclude /home/user/kirx/python/kittymux_layout.py",
            ])
