import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_float as F  # noqa: E402
import kittymux_palette as P  # noqa: E402


class PlacementTest(unittest.TestCase):
    def test_a_float_sits_in_the_middle_of_its_kitty_window(self):
        x, y, w, h = F.placement((100, 50, 2000, 1000))
        self.assertEqual((w, h), (1240, 620))
        self.assertEqual((x + w // 2, y + h // 2), (1100, 550))

    def test_a_small_window_keeps_a_usable_float_and_never_overflows(self):
        self.assertEqual(F.placement((0, 0, 600, 400))[2:], (520, 320))
        self.assertEqual(F.placement((0, 0, 300, 200)), (0, 0, 300, 200))


class HyprlandTextTest(unittest.TestCase):
    def test_the_rule_floats_and_centres_the_class(self):
        lua = F.rule_lua()
        self.assertIn('class = "^(kittymux-float)$"', lua)
        self.assertIn("float = true", lua)
        self.assertIn("center = true", lua)
        self.assertTrue(lua.startswith("function() hl.window_rule(") and lua.endswith("end"))

    def test_place_only_takes_a_real_address(self):
        cmds = F.place_lua("0x5573850c1c10", (10, 20, 300, 200))
        self.assertEqual(cmds, ['hl.dsp.window.resize({ x = 300, y = 200, window = "address:0x5573850c1c10" })',
                                'hl.dsp.window.move({ x = 10, y = 20, window = "address:0x5573850c1c10" })'])
        self.assertEqual(F.place_lua('0x1" }) hl.dsp.exit() --', (0, 0, 1, 1)), [])
        self.assertEqual(F.place_lua("", (0, 0, 1, 1)), [])

    def test_not_hyprland_does_nothing(self):
        self.assertFalse(F.on_hyprland({}))
        self.assertTrue(F.on_hyprland({"HYPRLAND_INSTANCE_SIGNATURE": "x"}))


LS = [
    {"id": 1, "wm_class": "kitty", "tabs": [{"id": 3, "title": "main", "windows": [{"id": 7, "title": "shell", "cwd": "/home/u/a", "user_vars": {}}]}]},
    {"id": 2, "wm_class": "kittymux-float", "tabs": [{"id": 4, "title": "f", "windows": [
        {"id": 9, "title": "htop", "cwd": "/home/u/b", "user_vars": {"kittymux_float_home": "3", "kittymux_float_min": "1"}}]}]},
]


class ListTest(unittest.TestCase):
    def test_floats_from_ls(self):
        self.assertEqual(F.floats_from_ls(LS), [{"os": 2, "window": 9, "title": "htop", "cwd": "/home/u/b", "minimized": True, "home": 3}])
        self.assertEqual(F.floats_from_ls("junk"), [])

    def test_the_palette_lists_floats_not_as_tabs(self):
        tabs = P.tabs_from_ls(LS, {}, 0, 0.0)
        self.assertEqual([t["id"] for t in tabs], [3])
        items = P.build(tabs, [], None, floats=F.floats_from_ls(LS))
        fl = [it for it in items if it["group"] == "Floating"]
        self.assertEqual(len(fl), 1)
        self.assertEqual((fl[0]["title"], fl[0]["detail"], fl[0]["right"]), ("htop", "b", "minimized"))
        self.assertEqual(P.validate_action(fl[0]["action"]), {"op": "float-show", "window": 9})
        self.assertIsNone(P.validate_action({"op": "float-show", "window": "9; rm"}))
        self.assertIsNone(P.validate_action({"op": "float-show", "window": 0}))

    def test_float_actions_are_runnable(self):
        for key in ("float", "newfloat", "minfloats"):
            self.assertEqual(P.validate_action({"op": "run", "id": key}), {"op": "run", "id": key})
            self.assertEqual(P.ACTIONS[key][2][0], "float")


if __name__ == "__main__":
    unittest.main()
