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
