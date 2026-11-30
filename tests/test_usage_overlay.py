"""Usage modal overlay: key routing on sidebar-kit --usage (no kitty required)."""
import os
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "python"))


def _load_sidebar():
    import importlib.util
    path = os.path.join(ROOT, "python", "sidebar-kit.py")
    spec = importlib.util.spec_from_file_location("sidebar_usage_test", path)
    mod = importlib.util.module_from_spec(spec)
    attrs = {
        "kittens.tui.handler": dict(Handler=type("Handler", (), {"atomic_update": staticmethod(lambda f: f)}),
                                    kitten_ui=lambda **kw: lambda fn: fn, result_handler=lambda **kw: lambda fn: fn),
        "kittens.tui.loop": dict(Loop=MagicMock(), MouseButton=types.SimpleNamespace(LEFT=1),
                                 EventType=types.SimpleNamespace(RELEASE="release")),
        "kittens.tui.operations": dict(MouseTracking=types.SimpleNamespace(full=1), set_cursor_position=lambda *a: "", set_cursor_visible=lambda on: "", styled=lambda t, **kw: t),
        "kitty.fast_data_types": dict(wcswidth=len),
        "kitty.key_encoding": dict(EventType=types.SimpleNamespace(RELEASE="release", PRESS="press")),
        "kitty.rgb": dict(Color=MagicMock()),
        "kitty.typing_compat": dict(BossType=object),
    }
    modules = {k: types.ModuleType(k) for k in attrs}
    for name, values in attrs.items():
        modules[name].__dict__.update(values)
    with patch.dict(sys.modules, modules), patch.dict(os.environ, {"KITTYMUX_STATE": "/tmp", "KITTYMUX_TARGET": "unix:/noop"}):
        spec.loader.exec_module(mod)
    return mod


class UsageOverlayKeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _load_sidebar()
        cls.mod._RT.usage_only = True

    def _ui(self):
        ui = self.mod.Sidebar()
        ui._usage_overlay = True
        ui._usage_data = {"providers": [{"name": "a"}, {"name": "b"}], "ts": 1}
        ui._usage_sel = 0
        ui._usage_details = False
        ui._usage_all = False
        ui._panelpx_scroll = {"usage": 0.0, "inbox": 0.0}
        ui.screen_size = types.SimpleNamespace(rows=40, cols=80, cell_height=20)
        ui.quit_loop = MagicMock()
        ui.draw_screen = MagicMock()
        ui._request_usage = MagicMock()
        return ui

    def test_esc_closes_immediately(self):
        ui = self._ui()
        ui._usage_overlay_key("ESCAPE")
        ui.quit_loop.assert_called_once()

    def test_j_moves_selection(self):
        ui = self._ui()
        ui._usage_overlay_key("J")
        self.assertEqual(ui._usage_sel, 1)

    def test_enter_opens_detail(self):
        ui = self._ui()
        ui._usage_overlay_key("ENTER")
        self.assertTrue(ui._usage_details)

    def test_h_back_from_detail(self):
        ui = self._ui()
        ui._usage_details = True
        ui._usage_overlay_key("H")
        self.assertFalse(ui._usage_details)

    def test_a_toggles_all_mode(self):
        ui = self._ui()
        ui._usage_overlay_key("A")
        self.assertTrue(ui._usage_all)
        ui._usage_overlay_key("A")
        self.assertFalse(ui._usage_all)

    def test_r_refresh(self):
        ui = self._ui()
        ui._usage_overlay_key("R")
        ui._request_usage.assert_called_once_with(force=True)

    def test_panel_view_keys_do_not_leave_usage_and_escape_closes(self):
        ui = self._ui()
        ui._view = "usage"
        ui.searching = False
        ui._set_view = MagicMock()
        press = lambda key: types.SimpleNamespace(type="press", key=key, mods=0, text=key)
        ui.on_key_event(press("u"))
        ui.on_key_event(press("i"))
        ui.on_key_event(press("?"))
        ui._set_view.assert_not_called()
        ui.on_key_event(press("LEFT"))
        ui.on_key_event(press("q"))
        ui.quit_loop.assert_called_once()

    def test_usage_overlay_click_never_triggers_stale_tab_regions(self):
        ui = self._ui()
        ui._view = "usage"
        ui._help = False
        ui.searching = False
        ui._tab_regions = [(0, 20, "agents"), (20, 40, "usage")]
        ui._usage_regions = []
        ui._usage_scroll = 0
        ui._set_view = MagicMock()
        ui._foot_hit = MagicMock(return_value=None)
        ui._deckpx_on = MagicMock(return_value=False)
        ev = types.SimpleNamespace(cell_x=5, cell_y=1, buttons=1, type="press")
        ui.on_click(ev)
        ui._set_view.assert_not_called()


if __name__ == "__main__":
    unittest.main()