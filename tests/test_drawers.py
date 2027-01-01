"""The strip belongs to this tab. Drawers belong to this kitty session."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_palette as palette


class DrawerTests(unittest.TestCase):
    def test_fixed_actions_only(self):
        actions = {item["action"]["id"]: item for item in palette.actions()}
        for name in ("right", "bottom", "lazygit"):
            item = actions["drawer-" + name]
            self.assertEqual(palette.validate_action(item["action"]), item["action"])
            self.assertEqual(palette.ACTIONS[item["action"]["id"]][2], ["float", "drawer", name])
        self.assertIsNone(palette.validate_action({"op": "run", "id": "drawer-sh"}))

    def test_switching_edges_waits_for_the_card_to_close(self):
        from unittest.mock import Mock, patch
        import kittymux_drawer as drawer
        import kittymux_float as floats
        import kittymux_minimise as panes

        class Tab(list):
            pass

        tab = Tab()
        home = NS(id=1, os_window_id=1, tabref=lambda: object())
        w = NS(id=2, os_window_id=2, tabref=lambda: tab, _kirx_edge="right",
               _kirx_scope=drawer.scope(home), _kirx_drawer=(drawer.scope(home), None))
        reader = NS(_kirx_above=True, actions_on_removal=[])
        tab.extend([w, reader])
        group = NS(windows=tab)
        tab.windows = NS(group_for_window=lambda _: group)
        boss = NS(window_id_map={1: home, 2: w}, mark_window_for_close=Mock())
        with patch.dict(sys.modules, {"kitty.constants": NS(version=(0, 51, 1))}), \
                patch.object(panes, "install", return_value=True), patch.object(floats, "_is_float_os", return_value=True), \
                patch.object(drawer, "hide", return_value=True) as hide, patch.object(floats, "show", return_value=True) as show:
            self.assertTrue(drawer.toggle(boss, home, "bottom"))
            boss.mark_window_for_close.assert_called_once_with(reader)
            show.assert_not_called()
            tab.remove(reader)
            reader.actions_on_removal[0](reader)
            hide.assert_called_once_with(boss, w)
            show.assert_called_once_with(boss, w.id)
            self.assertEqual(w._kirx_edge, "bottom")

    def test_session_scope(self):
        import kittymux_drawer as drawer
        a, b = (NS(os_window_id=i, effective_session_name="") for i in range(2))
        self.assertNotEqual(drawer.scope(a), drawer.scope(b))
        a.effective_session_name = b.effective_session_name = "web"
        self.assertEqual(drawer.scope(a), drawer.scope(b))
        a.effective_session_name = "api"
        self.assertNotEqual(drawer.scope(a), drawer.scope(b))

    def test_geometry(self):
        import kittymux_drawer as drawer
        for x, y, width, height in [(10, 20, 1600, 900), (-300, -100, 300, 240)]:
            rect = x, y, width, height
            l, t, w, h = drawer.place(rect, "right")
            self.assertEqual((l+w, t, h), (x+width, y, height))
            self.assertGreaterEqual(l, x)
            l, t, w, h = drawer.place(rect, "bottom")
            self.assertEqual((l, t+h, w), (x, y+height, width))
            self.assertGreaterEqual(t, y)
            l, t, w, h = drawer.place(rect, "lazygit")
            self.assertAlmostEqual(l+w/2, x+width/2, delta=1)
            self.assertAlmostEqual(t+h/2, y+height/2, delta=1)

    def test_project_root(self):
        import kittymux_drawer as drawer
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "src").mkdir()
            self.assertIsNone(drawer.root(str(p / "src")))
            (p / ".git").mkdir()
            (p / ".git/HEAD").write_text("ref: refs/heads/main\n")
            self.assertEqual(drawer.root(str(p / "src")), td)

    def test_pill_fit_and_newest_at_right(self):
        import kittymux_pills as pills
        for scale in (1, 4/3):
            self.assertFalse(pills.plan([], (300, 0, 1000, 600), scale))
            self.assertFalse(pills.plan([1], (300, 0, 340, 600), scale))
            items = pills.plan(list(range(12)), (300, 0, 1000, 600), scale)
            self.assertGreaterEqual(len(items), 2)
            self.assertEqual(items[-1][0], 11)
            prev = 300
            for wid, (l, t, r, b) in items:
                self.assertTrue(prev < l < r < 1000)
                self.assertTrue(600 - pills.reserve(scale) <= t < b < 600)
                self.assertEqual(pills.hit(items, l, t), wid)
                self.assertIsNone(pills.hit(items, r, b-1))
                prev = r

    def test_docks_keep_their_edge(self):
        import kittymux_pills as pills
        windows = NS(_kirx_filtered=True, iter_dock_groups=lambda: iter([object()]))
        self.assertFalse(pills.collect(NS(windows=windows), (0, 0, 800, 600), 1))

    def test_stale_pill_release_does_not_restore(self):
        from unittest.mock import Mock, patch
        import kittymux_pills as pills
        tab = NS(id=3)
        child = NS(tabref=lambda: tab, _kirx_min="split")
        boss = NS(window_id_map={7: child})
        tm = NS(active_tab=tab, recent_title_bar_mouse_events=Mock())
        fdt = NS(GLFW_MOUSE_BUTTON_LEFT=0, GLFW_PRESS=1, GLFW_RELEASE=0,
                 get_boss=lambda: boss, set_window_being_dragged=Mock())
        boxes = ((7, (10, 20, 30, 40)),)
        with patch.dict(sys.modules, {"kitty.fast_data_types": fdt}), patch("kittymux_float.show") as show:
            def button(action, x=12):
                self.assertTrue(pills.mouse(tm, tab, boxes, 1, x, 22, 0, action))

            button(1)
            button(0, 40)
            button(1)
            child._kirx_min = None
            button(0)
            child._kirx_min = "split"
            button(1)
            tm.active_tab = NS(id=8)
            button(0)
            show.assert_not_called()
            tm.active_tab = tab
            button(1)
            button(0)
            show.assert_called_once_with(boss, 7)

    def test_only_a_standalone_drawer_may_hide_its_os_window(self):
        import kittymux_drawer as drawer
        w = NS(_kirx_drawer=("web", None))
        self.assertTrue(drawer.standalone([[w]], w))
        self.assertFalse(drawer.standalone([[w, NS()]], w))
        self.assertFalse(drawer.standalone([[w], [NS()]], w))
        self.assertFalse(drawer.standalone([[NS()]], w))

    def test_same_drawer_toggle_preserves_os_window_and_restores_from_home(self):
        from unittest.mock import Mock, patch
        import kittymux_drawer as drawer
        import kittymux_float as floats
        home = NS(id=2, os_window_id=1, mark_tab_bar_dirty=Mock())
        w = NS(id=7, os_window_id=3, _kirx_drawer=("web", None), _kirx_edge="right",
               actions_on_removal=[], user_vars={floats.HOME_VAR: "2"})
        class Manager(list):
            wm_class = floats.FLOAT_CLASS
        boss = NS(os_window_map={1: NS(wm_class="main"), 3: Manager([[w]])}, tab_for_id=lambda _: home,
                  set_active_window=Mock(), window_id_map={7:w})
        fdt = NS(toggle_os_window_visibility=Mock(return_value=True))
        with patch.dict(sys.modules, {"kitty.fast_data_types": fdt}), patch.object(drawer, "install", return_value=True), patch.object(floats, "prepare", return_value={}):
            self.assertTrue(drawer.hide(boss, w))
            fdt.toggle_os_window_visibility.assert_called_once_with(3, False)
            self.assertEqual(drawer.parked(home), (w,))
            # Kitty skips windows with removal actions during session save.
            self.assertEqual(w.actions_on_removal, [])
            self.assertTrue(drawer.reveal(boss, w))
            fdt.toggle_os_window_visibility.assert_called_with(3, True)
            self.assertFalse(drawer.parked(home))
            self.assertEqual(w.os_window_id, 3)
            self.assertTrue(drawer.hide(boss, w))
            destroy = Mock()
            drawer.destroy_window(destroy)(w)
            destroy.assert_called_once_with(w)
            self.assertFalse(drawer.parked(home))

    def test_last_shell_exit_reveals_the_parked_drawer_without_focus(self):
        from unittest.mock import Mock, patch
        import kittymux_drawer as drawer
        class EmptyTab(list):
            mark_tab_bar_dirty = Mock()
        home = EmptyTab()
        w = NS(id=7, os_window_id=3, _kirx_parked=home)
        home._kirx_drawers = {7: w}
        boss = NS(shutting_down=False, is_quitting=False, set_active_window=Mock())
        fdt = NS(get_boss=lambda: boss, toggle_os_window_visibility=Mock())
        with patch.dict(sys.modules, {"kitty.fast_data_types": fdt}):
            drawer.destroy_tab(Mock())(home)
        fdt.toggle_os_window_visibility.assert_called_once_with(3, True)
        boss.set_active_window.assert_not_called()
        self.assertFalse(drawer.parked(home))

    def test_home_close_requires_the_same_hidden_drawer(self):
        from unittest.mock import Mock
        import kittymux_minimise as panes
        class Tab(list):
            mark_tab_bar_dirty = Mock()
        home = Tab([NS(id=1)])
        drawer = NS(id=5, _kirx_parked=home)
        home._kirx_drawers = {drawer.id: drawer}
        tm = NS(active_window=home[0], confirm_close_window_id=0)
        boss = NS(confirm=Mock(return_value=NS(id=2)), window_id_map={}, mark_window_for_close=Mock())
        answer = Mock()
        self.assertTrue(panes.question(boss, tm, [home], "tab", answer))
        finish = boss.confirm.call_args.args[1]
        finish(False)
        answer.assert_called_with(False)
        home._kirx_drawers.clear()
        finish(True)
        answer.assert_called_with(False)
        boss.mark_window_for_close.assert_not_called()
        home._kirx_drawers[drawer.id] = drawer
        finish(True)
        answer.assert_called_with(True)
        boss.mark_window_for_close.assert_called_once_with(drawer)
        self.assertFalse(home._kirx_drawers)

    def test_detached_float_drops_the_background_before_kitty_closes_the_context(self):
        from unittest.mock import Mock
        import kittymux_floatbar as bar
        events = []
        tm = NS(wm_class="kittymux-float", _kirx_frame=8, _kirx_float_picture=True)
        boss = NS(os_window_map={3: tm, 4: NS(wm_class="kitty")},
                  set_background_image=Mock(side_effect=lambda *a: events.append("release")))
        close = bar.closing(lambda *a: events.append("close"), 2)
        close(boss, 3, 0)
        close(boss, 4)
        self.assertEqual(tm._kirx_frame, 8)
        close(boss, 3)
        self.assertEqual(events, ["close", "close", "release", "close"])
        boss.set_background_image.assert_called_once_with(None, (3,), False, None)
        self.assertIsNone(tm._kirx_frame)
