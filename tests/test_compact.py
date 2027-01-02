"""Compact geometry and the preview's event contract without a compositor."""
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_barwidth as width
import kittymux_peek as peek
import kittymux_pxbar as px
import kittymux_timers as timers


class Sizing(unittest.TestCase):
    def test_uses_whole_cells_including_margins_and_rounds_down_at_cap(self):
        for scale in (1, 4 / 3, 1.5, 2):
            for cell in range(5, 21):
                for margin in (0, 4, 8):
                    actual = width.rail_cells(cell, scale, margin) * cell + margin
                    self.assertLessEqual(actual, 56 * scale)
                    self.assertLess(actual - cell, 48 * scale)
                    if actual < 48 * scale:
                        self.assertGreater(actual + cell, 56 * scale)

    def test_rounding_follows_a_font_or_display_change(self):
        self.assertEqual([width.rail_cells(c, s) for c, s in ((8, 1), (11, 1), (11, 4/3), (10, 4/3))],
                         [6, 5, 6, 7])


class Pointer(unittest.TestCase):
    def setUp(self):
        self.state = NS(osw=1, layer=None, timer=None, row=0, pressed=False, ratio=(2, 2), width=96)
        self.fast = NS(remove_timer=Mock(), GLFW_PRESS=1, GLFW_RELEASE=0)
        rows = [NS(kind="tab", tab_id=i + 1, y0=80*i, y1=80*i+80) for i in range(2)]
        self.enterContext(patch.dict(sys.modules, {"kitty.fast_data_types": self.fast}))
        self.enterContext(patch.object(px._S, "windows", {1: dict(right=96, hits=rows, sig=((), None, 96, 360, 2))}))
        self.enterContext(patch.object(peek._RT, "windows", {1: self.state}))
        self.arm = self.enterContext(patch.object(timers, "add", side_effect=[7, 8]))
        self.show = self.enterContext(patch.object(peek, "show"))

    def move(self, x, y):
        peek.event(self.state, "CursorPos", (x, y))

    def test_moving_within_one_row_does_not_restart_dwell(self):
        self.move(22, 15)
        self.move(25, 19)
        self.arm.assert_called_once_with(peek.__name__, "ready", .35, False)
        self.move(25, 45)
        self.fast.remove_timer.assert_called_once_with(7)
        peek.ready(7)
        self.show.assert_not_called()
        peek.ready(8)
        self.show.assert_called_once_with(self.state)
        self.assertIsNone(self.state.timer)

    def test_open_card_changes_rows_with_short_coalesced_timer(self):
        self.state.layer = layer = Mock()
        self.state.row = 1
        self.move(24, 60)
        layer.finish.assert_called_once()
        self.assertEqual(self.state.row, 2)
        self.show.assert_not_called()
        self.arm.assert_called_once_with(peek.__name__, "ready", peek.SWITCH_DELAY, False)
        peek.ready(7)
        self.show.assert_called_once_with(self.state)

    def test_fast_sweep_over_20_rows_leaves_at_most_one_preview_and_all_dismissals_clear_it(self):
        rows = [NS(kind="tab", tab_id=i + 1, y0=40 * i, y1=40 * (i + 1)) for i in range(20)]
        self.state.ratio = (1, 1)
        self.state.width = 48
        px._S.windows[1] = dict(right=48, hits=rows, sig=((), None, 48, 900, 1.0))
        tids = iter(range(100, 200))
        self.arm.side_effect = lambda *a, **k: next(tids)
        # Sweep fast over 20 rows while a preview is already open
        first_layer = Mock()
        self.state.layer = first_layer
        self.state.row = 1
        for i in range(1, 20):
            self.move(24, 40 * i + 20)
        first_layer.finish.assert_called_once()
        self.show.assert_not_called()
        self.assertEqual(self.state.row, 20)
        self.assertIsNotNone(self.state.timer)
        # Stopping lets exactly one preview open
        peek.ready(self.state.timer)
        self.show.assert_called_once_with(self.state)
        # Every dismissal event clears any open preview or pending timer
        for label, act in (
            ("leave", lambda: peek.event(self.state, "CursorEnter", (0,))),
            ("outside", lambda: self.move(60, 20)),
            ("click", lambda: peek.event(self.state, "MouseButton", (0, 1, 0))),
            ("scroll", lambda: peek.event(self.state, "Scroll", (0,))),
            ("focus", lambda: peek.event(self.state, "WindowFocus", (0,))),
            ("tab-close", lambda: peek.cancel()),
        ):
            with self.subTest(event=label):
                layer = Mock()
                self.state.layer = layer
                self.state.row = 3
                self.state.timer = 999
                self.state.focused = True
                self.state.pressed = 0
                act()
                layer.finish.assert_called_once()
                self.assertIsNone(self.state.layer)
                self.assertIsNone(self.state.timer)
                self.assertEqual(self.state.row, 0)
        # While unfocused, moving the pointer never arms a preview
        peek.event(self.state, "WindowFocus", (0,))
        armed_before = self.arm.call_count
        self.move(24, 20)
        self.assertEqual(self.arm.call_count, armed_before)
        self.assertEqual(self.state.row, 0)
        # Regaining focus allows hover again
        peek.event(self.state, "WindowFocus", (1,))
        self.move(24, 20)
        self.assertEqual(self.arm.call_count, armed_before + 1)

    def test_drag_never_opens_a_card_and_leaving_cancels_a_pending_one(self):
        self.move(24, 10)
        self.move(49, 10)
        self.fast.remove_timer.assert_called_once_with(7)
        peek.event(self.state, "MouseButton", (0, 1, 0))
        self.move(24, 60)
        peek.event(self.state, "MouseButton", (0, 0, 0))
        peek.ready(7)
        self.assertEqual(self.arm.call_count, 1)
        self.show.assert_not_called()

    def test_drop_spans_are_absolute_even_on_a_fresh_tab_bar(self):
        bar = NS(is_vertical=True, os_window_id=1, window_geometry=NS(top=9))
        self.assertEqual(px.drop_spans(bar, 95, 0, []), (95, [(1, 0, 80), (2, 80, 160)]))

    def test_middle_click_and_cross_share_the_guard_and_release_identity(self):
        with patch.object(px, "close_tab") as close, patch.object(px, "cross_shown", return_value=True):
            px.middle_click(None, 1, 40, 12, 1)
            px.middle_click(None, 1, 40, 90, 0)
            close.assert_not_called()
            px.middle_click(None, 1, 40, 12, 1)
            px.middle_click(None, 1, 40, 12, 0)
            close.assert_called_once_with(None, 1)
            for x in range(52, 92):
                for y in range(40):
                    self.assertEqual(px.close_hit(1, x, y), 1)
            for x, y in [(48, 12), (52, 40), (92, 20)]:
                self.assertEqual(px.close_hit(1, x, y), 0)


class ToggleSinglePass(unittest.TestCase):
    def test_apply_width_to_compact_sets_options_once_and_relayouts_each_tab_once(self):
        import kittymux_layout as L
        opts = NS(tab_title_max_length=20, tab_bar_min_tabs=2, tab_bar_edge=1,
                  tab_bar_style="custom", tab_separator=" ")
        calls = {"set_options": 0, "relayout": 0, "update": 0}
        tab1 = NS(id=1, relayout=lambda: calls.__setitem__("relayout", calls["relayout"] + 1))
        tab2 = NS(id=2, relayout=lambda: calls.__setitem__("relayout", calls["relayout"] + 1))
        bar_rect = NS(width=224)

        def set_opts(o, *a):
            calls["set_options"] += 1
            opts.tab_title_max_length = o.tab_title_max_length
            if o.tab_bar_style == "separator":
                bar_rect.width = (len(o.tab_separator) + 2) * 8
            else:
                bar_rect.width = (o.tab_title_max_length + 8) * 8

        draw_data = NS(max_tab_title_length=20, _replace=lambda **kw: NS(max_tab_title_length=kw["max_tab_title_length"]))

        class FakeTM:
            os_window_id = 1
            tab_bar = NS(draw_data=draw_data)
            active_tab = tab1
            _kirx_owner = None
            def __iter__(self): return iter((tab1, tab2))
            def layout_tab_bar(self): width.fit_rail(self)
            def update_tab_bar_data(self): calls["update"] += 1

        tm = FakeTM()
        boss = NS(args=NS(debug_rendering=False, debug_font_fallback=False), all_tab_managers=[tm])
        fdt = NS(
            LEFT_EDGE=1,
            get_boss=lambda: boss,
            get_options=lambda: opts,
            set_options=set_opts,
            pt_to_px=lambda pt, osw: 96,
            viewport_for_window=lambda osw: (NS(left=bar_rect.width), bar_rect, 1240, 800, 8, 16),
            mark_os_window_dirty=Mock(),
            wakeup_main_loop=Mock(),
        )
        consts = NS(is_wayland=lambda: False, version=(0, 51, 1))
        with patch.dict(sys.modules, {"kitty.fast_data_types": fdt, "kitty.constants": consts}), \
                patch("kittymux_switches.enabled", return_value=True):
            width.apply_width(boss, L.COMPACT_WIDTH, final=True, minimum=1)
        self.assertEqual(calls["set_options"], 1)
        self.assertEqual(calls["update"], 1)
        self.assertEqual(calls["relayout"], 2)
        self.assertEqual(bar_rect.width, 48)
        self.assertEqual(opts.tab_bar_style, "custom")


class RailVisualContract(unittest.TestCase):
    def test_four_states_have_distinct_monochrome_shapes_at_48px(self):
        try:
            import kittymux_barpx as B
            import kittymux_groups as G
            import kittymux_atlas as atlas
            from test_barpx import decode_png, pal
        except (ImportError, ValueError):
            self.skipTest("cairo/pango/rsvg not installed")
        p = pal()
        silhouettes = {}
        for state in ("waiting", "working", "done", "error"):
            pic = B.render(G.group([G.Row(1, "Task", "web", state=state, mark="claude")]), p, width=48, height=200, scale=1.0)
            w, _, px = decode_png(pic.png)
            hb = next(h for h in pic.hits if h.kind == "tab")
            bar = px[2][w // 2][:3]
            # Extract binary mask (ignore colour completely!) in the top-right badge region of the row
            mask = []
            margin = atlas.margin(48, 1.0)
            for y in range(hb.y0, hb.y0 + 18):
                row_bits = []
                for x in range(24, w - margin):
                    r, g, b = px[y][x][:3]
                    # badge ink is neither bar background nor Claude tile ground (#d97757)
                    d_bar = abs(r - bar[0]) + abs(g - bar[1]) + abs(b - bar[2])
                    d_tile = abs(r - 0xD9) + abs(g - 0x77) + abs(b - 0x57)
                    row_bits.append(1 if d_bar > 35 and d_tile > 35 else 0)
                mask.append(tuple(row_bits))
            total = sum(sum(r) for r in mask)
            self.assertGreater(total, 6, f"{state} badge missing in monochrome mask")
            silhouettes[state] = mask
        # Every pair of states must differ clearly by silhouette (at least 10 differing pixels in monochrome)
        names = list(silhouettes)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                diff = sum(
                    silhouettes[a][y][x] != silhouettes[b][y][x]
                    for y in range(len(silhouettes[a]))
                    for x in range(len(silhouettes[a][0]))
                )
                self.assertGreaterEqual(diff, 10, f"{a} and {b} look the same without colour (diff={diff} px)")

    def test_icons_centred_to_the_pixel_at_scales_1_133_and_2(self):
        try:
            import kittymux_barpx as B
            import kittymux_groups as G
            from test_barpx import decode_png, pal
        except (ImportError, ValueError):
            self.skipTest("cairo/pango/rsvg not installed")
        p = pal()
        for scale in (1.0, 1.33, 4 / 3, 1.375, 2.0):
            W = round(48 * scale)
            W += W % 2  # standard even device widths (48, 64, 66, 96)
            width = W / scale
            rows = [G.Row(i, f"t{i}", "web", mark="") for i in range(1, 6)]
            pic = B.render(G.group(rows, collapse_after=99), p, width=width, height=400, scale=scale)
            w, _, px = decode_png(pic.png)
            bar = px[2][w // 2][:3]
            for hb in pic.hits:
                if hb.kind == "tab":
                    ys = [y for y in range(hb.y0, hb.y1) if any(px[y][x][:3] != bar for x in range(2, w - 2))]
                    xs = [x for y in ys for x in range(2, w - 2) if px[y][x][:3] != bar]
                    left, right = min(xs), w - 1 - max(xs)
                    top, bottom = min(ys) - hb.y0, hb.y1 - 1 - max(ys)
                    self.assertEqual(left, right, f"scale={scale} W={w} tab={hb.tab_id} tile off-centre horizontally: L={left} R={right}")
                    self.assertLessEqual(abs(top - bottom), 1, f"scale={scale} tab={hb.tab_id} tile off-centre vertically: T={top} B={bottom}")


class StaleHitsAfterMoveOrClose(unittest.TestCase):
    def test_close_cross_and_right_click_refresh_dirty_hits_after_tabs_move_or_close(self):
        import kittymux_barsize as BS
        saved_w = dict(px._S.windows)
        self.addCleanup(lambda: (px._S.windows.clear(), px._S.windows.update(saved_w)))
        # Initially hits say tab 1 is at y=[44,84), tab 2 is at y=[84,124)
        Hit = lambda tid, y0, y1: NS(kind="tab", y0=y0, y1=y1, tab_id=tid, project="", x0=0, x1=0)
        px._S.windows[1] = {"sig": ((), None, 48, 400, 1.0), "right": 48, "hits": (Hit(1, 44, 84), Hit(2, 84, 124))}
        # Simulate tabs moved/closed so hits are now dirty; update_tab_bar_data will publish tab 2 at y=[44,84)
        def refresh():
            px._S.windows[1]["hits"] = (Hit(2, 44, 84),)
            tm._kirx_hits_dirty = False
        tb = NS(is_vertical=True, os_window_id=1, window_geometry=NS(left=0, top=0, right=48, bottom=400),
                tab_id_at=lambda x, y: BS.pxbar_tab_at(tb, x, y))
        tm = NS(os_window_id=1, tab_bar=tb, _kirx_hits_dirty=True, update_tab_bar_data=refresh)
        closed, opened = [], []
        fdt = NS(GLFW_MOUSE_BUTTON_LEFT=0, GLFW_MOUSE_BUTTON_RIGHT=1, GLFW_PRESS=1, GLFW_RELEASE=0,
                 get_boss=lambda: NS(), redirect_mouse_handling=Mock())
        with patch.dict(sys.modules, {"kitty.fast_data_types": fdt}), \
                patch.object(px, "cross_shown", return_value=True), \
                patch.object(px, "close_tab", side_effect=lambda boss, tid: closed.append(tid)), \
                patch.object(BS, "_in_divider", return_value=False), \
                patch.object(BS, "_open_tab_menu", side_effect=lambda tm_, tid, x, y: opened.append(tid)):
            # Right-click at y=60 must target tab 2 (the tab now there), not stale tab 1
            BS._handle(tm, 24, 60, 1, 1)
            BS._handle(tm, 24, 60, 1, 0)
            self.assertEqual(opened, [2])
            # Now mark dirty again (tab 2 moved down, tab 3 moved to y=[44,84))
            def refresh2():
                px._S.windows[1]["hits"] = (Hit(3, 44, 84), Hit(2, 84, 124))
                tm._kirx_hits_dirty = False
            tm.update_tab_bar_data = refresh2
            tm._kirx_hits_dirty = True
            # Close cross click at (36, 53) must close tab 3, not stale tab 2
            BS._handle(tm, 36, 53, 0, 1)
            BS._handle(tm, 36, 53, 0, 0)
            self.assertEqual(closed, [3])
