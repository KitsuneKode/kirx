"""Pane handles and destinations use the geometry the user sees."""
import os
import sys
import unittest
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import kittymux_cards as cards
import kittymux_float as floats


class Moves(unittest.TestCase):
    def test_nested_split_returns_next_to_sibling(self):
        class Pair:
            horizontal = False
            one, two = 4, 7

            def find_window_in_tree(self, gid):
                return [(self, self.one == gid)]

        windows = NS(group_for_window=lambda w: w, group_for_id=lambda gid: NS(windows=[NS(id=gid+10)]))
        tab = NS(windows=windows, current_layout=NS(pairs_root=Pair()))
        self.assertEqual(floats.neighbour(tab, NS(id=7)), (14, "bottom"))
        self.assertEqual(floats.neighbour(tab, NS(id=4)), (17, "top"))
        Pair.horizontal = True
        self.assertEqual(floats.neighbour(tab, NS(id=4)), (17, "left"))
        self.assertEqual(floats.neighbour(tab, NS(id=7)), (14, "right"))

    def test_float_controls_even_with_long_program(self):
        for scale in (1, 4/3):
            _, actions = cards.targets((0, 0, 270, 320), scale, True, 800, cards.FLOAT_ACTIONS)
            self.assertEqual(tuple(dict(actions)), ("back", "minimise", "zoom", "close"))

    def test_preview_matches_visible_rows(self):
        from kittymux_panedrag import sidebar_target
        bands = [NS(kind="tab", y0=50, y1=90, tab_id=6), NS(kind="tab", y0=90, y1=130, tab_id=2)]
        self.assertEqual(sidebar_target(bands, 60), ("tab", 6))
        self.assertEqual(sidebar_target(bands, 89), ("before", 2))
        self.assertEqual(sidebar_target(bands, 90), ("before", 2))
        self.assertEqual(sidebar_target(bands, 160), ("before", 0))

    def test_waiting_child_keeps_its_group_open_and_does_not_steal_tab_steps(self):
        from unittest.mock import patch
        import kittymux_groups as groups
        import kittymux_closeguard as guard

        home = NS(id=3, os_window_id=1)
        child = NS(id=9, title="pending", user_vars={floats.HOME_VAR: "3", floats.MIN_VAR: "split"})
        tm = NS(os_window_id=1, wm_class="kitty")
        class Hidden(list):
            wm_class = floats.FLOAT_CLASS

        boss = NS(os_window_map={1: tm, 2: Hidden([[child]])}, tab_for_id=lambda tid: home if tid == home.id else None)
        rows = [groups.Row(i, "Shell", "web") for i in range(1, 10)]
        with patch.object(guard, "window_states", return_value={"9": ("waiting", "claude")}):
            result = floats.with_minimised(boss, tm, rows)
        for activity in (False, True):
            grouped = groups.sidebar(result, (), {}, activity=activity)
            self.assertEqual(groups.needs_you(grouped), 1)
            self.assertEqual(grouped[0].rows[3].restore, 9)
            self.assertEqual(groups.step(grouped, 3, 1), 4)
        self.assertTrue(groups.sidebar(rows, (), {})[0].hidden)

    def test_gone_home_returns_to_origin_manager_not_another_window(self):
        current = NS(id=3)
        boss = NS(os_window_map={1: NS(active_tab=NS(id=1)), 2: NS(active_tab=current)}, tab_for_id=lambda _: None)
        w = NS(user_vars={floats.HOME_VAR: "4"}, _kirx_main=2)
        self.assertIs(floats._destination(boss, w), current)

    def test_palette_and_menu(self):
        import kittymux_palette as palette
        import kittymux_pages as pages
        floating = [{"window": 3, "title": "Build"}]
        entries = palette.build([], [], floats=floating, origin=3)
        self.assertTrue(any(it["title"] == "Put back floating pane" for it in entries))
        for query in ("minimize pane", "maximize", "put back"):
            self.assertTrue(palette.filter_items(entries, query), query)
        items = pages.tab(dict(id=7, title="Build", muted=False, floating=True, hidden=floating))
        self.assertIn("Put back", [i["title"] for i in items])
        self.assertIn({"op": "float-show", "window": 3}, [i["action"] for i in items])

    def test_only_drag_escape_is_consumed(self):
        from unittest.mock import Mock, patch
        import kittymux_panedrag as drag

        boss, key = NS(_kirx_drag=Mock()), NS(key=5)
        original = Mock(return_value=False)
        with patch.dict(sys.modules, {"kitty.fast_data_types": NS(GLFW_FKEY_ESCAPE=5)}):
            self.assertTrue(drag.keys(original)(boss, key))
            boss._kirx_drag.cancel.assert_called_once()
            original.assert_not_called()
            boss._kirx_drag = None
            self.assertFalse(drag.keys(original)(boss, key))
            original.assert_called_once_with(boss, key)

    def test_declining_or_stale_close_does_not_touch_the_tab(self):
        from unittest.mock import Mock
        import kittymux_floatbar as bar

        class Hidden(list):
            wm_class = floats.FLOAT_CLASS

        tab = NS(id=3, os_window_id=1, active_window=NS(), tab_manager_ref=lambda: None)
        child = NS(user_vars={floats.HOME_VAR: "3", floats.MIN_VAR: "split"})
        boss = NS(os_window_map={1: NS(wm_class="kitty"), 2: Hidden([[child]])},
                  tab_for_id=Mock(return_value=tab), confirm=Mock())
        close = Mock()
        bar.close(close)(boss, tab)
        close.assert_not_called()
        answer = boss.confirm.call_args.args[1]
        answer(False)
        close.assert_not_called()
        boss.tab_for_id.return_value = None
        answer(True)
        close.assert_not_called()
        boss.tab_for_id.return_value = tab
        answer(True)
        close.assert_called_once_with(boss, tab)

    def test_parked_native_focus_only_redirects_to_a_live_parent(self):
        from unittest.mock import patch
        import kittymux_floatbar as bar

        managers = {1: NS(), 2: NS(_kirx_parked_for=1), 3: NS()}
        fdt = NS(get_boss=lambda: NS(os_window_map=managers))
        with patch.dict(sys.modules, {"kitty.fast_data_types": fdt}):
            parked = bar.visible_focus(lambda: 2)
            self.assertEqual(parked(), 1)
            self.assertEqual(bar.visible_focus(lambda: 3)(), 3)
            self.assertEqual(bar.visible_focus(lambda: 0)(), 0)
            managers[2]._kirx_parked_for = None
            self.assertEqual(parked(), 2)
            managers[2]._kirx_parked_for = 1
            del managers[1]
            self.assertEqual(parked(), 2)
