import os
import sys
import tempfile
import unittest
import unittest.mock
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_layout as L  # noqa: E402
import kittymux_palette as P  # noqa: E402
import kittymux_theme as T  # noqa: E402
import kittymux_themes as TH  # noqa: E402
import kittymux_ui as U  # noqa: E402


class ThemeParserAndSafetyTests(unittest.TestCase):
    def test_parse_conf_keeps_only_safe_hex_color_directives(self):
        raw = """
        # comment
        background #1E1E2E
        foreground #cdd6f4
        active_border_color #89b4fa
        allow_remote_control yes
        shell /bin/evil
        color0 #45475a
        color1 not-a-color
        """
        got = TH.parse_conf(raw)
        self.assertEqual(got, {
            "background": "#1e1e2e",
            "foreground": "#cdd6f4",
            "active_border_color": "#89b4fa",
            "color0": "#45475a",
        })

    def test_polarity_distinguishes_dark_and_light(self):
        self.assertEqual(TH.polarity_of("#14161a"), "dark")
        self.assertEqual(TH.polarity_of("#f6f8fa"), "light")
        self.assertEqual(TH.polarity_of("#eff1f5"), "light")
        self.assertEqual(TH.polarity_of("#1e1e2e"), "dark")


class ThemeDiscoveryAndPersistenceTests(unittest.TestCase):
    def test_discovers_custom_builtin_and_cached_zip_themes(self):
        with tempfile.TemporaryDirectory() as d:
            custom_dir = os.path.join(d, "themes")
            os.makedirs(custom_dir)
            with open(os.path.join(custom_dir, "My_Custom.conf"), "w", encoding="utf-8") as f:
                f.write("background #112233\nforeground #ddeeff\ncolor4 #4488cc\n")
            cache_dir = os.path.join(d, "cache")
            os.makedirs(os.path.join(cache_dir, "kitty-themes"))
            with zipfile.ZipFile(os.path.join(cache_dir, "kitty-themes", "themes.zip"), "w") as zf:
                zf.writestr("kitty-themes-master/themes/Cached_Ocean.conf", "background #0e1a24\nforeground #e0eef5\n")
            found = TH.discover(extra_dirs=[custom_dir], cache_dir=cache_dir)
            names = [t.name for t in found]
            self.assertIn("My Custom", names)
            self.assertIn("kirX Dark", names)
            self.assertIn("kirX Light", names)
            self.assertIn("Cached Ocean", names)
            self.assertEqual(found[0].source, "custom")

    def test_old_saved_theme_name_still_marks_the_builtin_active(self):
        with tempfile.TemporaryDirectory() as d:
            with open(TH.name_path(d), "w") as f:
                f.write("Rex Dark\n")
            with unittest.mock.patch.object(TH, "discover", return_value=list(TH.BUILTINS)):
                self.assertEqual(TH.current_name(d), "kirX Dark")

    def test_write_clear_and_layout_theme_conf(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(L.theme_conf(d), "")
            theme = TH.find_theme("Rex Light", list(TH.BUILTINS))
            self.assertIsNotNone(theme)
            path = TH.write_active(d, theme)
            self.assertTrue(os.path.isfile(path))
            self.assertEqual(TH.current_name(d), "kirX Light")
            self.assertEqual(L.theme_conf(d), f"include {path}\n")
            body = open(path, encoding="utf-8").read()
            self.assertIn("background #f6f8fa", body)
            self.assertNotIn("allow_remote_control", body)
            TH.clear_active(d)
            self.assertEqual(TH.current_name(d), "")
            self.assertEqual(L.theme_conf(d), "")


class ThemePickerViewTests(unittest.TestCase):
    def test_items_filter_polarity_validate_action_and_draw_swatches(self):
        all_items = TH.items(list(TH.BUILTINS), active="kirX Dark", polarity="all")
        dark_items = TH.items(list(TH.BUILTINS), active="kirX Dark", polarity="dark")
        light_items = TH.items(list(TH.BUILTINS), active="kirX Dark", polarity="light")
        self.assertTrue(any(it["title"] == "kirX Dark" and it["detail"] == "active" for it in all_items))
        self.assertTrue(any(it["action"] == {"op": "theme-reset"} for it in all_items))
        self.assertEqual(P.validate_action({"op": "theme-reset"}), {"op": "theme-reset"})
        self.assertTrue(all(it["group"] == "Dark" for it in dark_items if it["group"] != "Actions"))
        self.assertTrue(all(it["group"] == "Light" for it in light_items if it["group"] != "Actions"))
        kirx_dark = next(it for it in all_items if it["title"] == "kirX Dark")
        self.assertEqual(P.validate_action(kirx_dark["action"]), {"op": "theme-set", "name": "kirX Dark"})
        self.assertIsNone(P.validate_action({"op": "theme-set", "name": ""}))
        self.assertIsNone(P.validate_action({"op": "theme-set", "name": "bad\nline"}))
        kit = U.Kit(T.from_colors({}))
        v = P.view(all_items, "", 0, 0, 64, 24, kit, gap=True)
        flat_text = "\n".join("".join(s.text for s in line) for line in v.lines)
        self.assertIn("●●●●", flat_text)


if __name__ == "__main__":
    unittest.main()
