import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_quickterm as Q  # noqa: E402


class QuickTermConfigTests(unittest.TestCase):
    def test_defaults_and_normalization_clamp_bad_values(self):
        cfg = Q.normalize({"edge": "invalid", "lines": 999, "columns": 5, "hide_on_focus_loss": "off", "background_opacity": 2.5})
        self.assertEqual(cfg["edge"], "top")
        self.assertEqual(cfg["lines"], Q.LINES_RANGE[1])
        self.assertEqual(cfg["columns"], Q.COLS_RANGE[0])
        self.assertFalse(cfg["hide_on_focus_loss"])
        self.assertEqual(cfg["background_opacity"], 1.0)

    def test_save_load_and_reset_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(Q.load(d), Q.DEFAULTS)
            saved = Q.save(d, {"edge": "bottom", "lines": 24, "hide_on_focus_loss": False})
            self.assertEqual(saved["edge"], "bottom")
            self.assertEqual(Q.load(d)["lines"], 24)
            self.assertFalse(Q.load(d)["hide_on_focus_loss"])
            Q.reset(d)
            self.assertEqual(Q.load(d), Q.DEFAULTS)

    def test_apply_setting_validates_keys_and_values(self):
        cfg = Q.apply_setting(Q.DEFAULTS, "edge", "center-sized")
        cfg = Q.apply_setting(cfg, "lines", "22")
        cfg = Q.apply_setting(cfg, "columns", "110")
        cfg = Q.apply_setting(cfg, "hide-on-focus-loss", "off")
        cfg = Q.apply_setting(cfg, "opacity", "0.88")
        cfg = Q.apply_setting(cfg, "margin-top", "12")
        self.assertEqual((cfg["edge"], cfg["lines"], cfg["columns"], cfg["hide_on_focus_loss"], cfg["background_opacity"], cfg["margin_top"]),
                         ("center-sized", 22, 110, False, 0.88, 12))
        for k, v in [("edge", "moon"), ("lines", "2"), ("lines", "abc"), ("opacity", "0.1"), ("opacity", "nan"), ("bogus", "1")]:
            with self.assertRaises(ValueError):
                Q.apply_setting(Q.DEFAULTS, k, v)

    def test_build_argv_uses_socket_only_and_hides_tab_bar(self):
        with tempfile.TemporaryDirectory() as d:
            tconf = os.path.join(d, "theme.conf")
            with open(tconf, "w", encoding="utf-8") as f:
                f.write("background #14161a\n")
            argv = Q.build_argv(Q.DEFAULTS, cwd=d, cmd=["zsh"], theme_conf=tconf)
            self.assertEqual(argv[:4], ["kitten", "quick-access-terminal", f"--instance-group={Q.INSTANCE_GROUP}", "--config=NONE"])
            self.assertIn("kitty_override=tab_bar_style=hidden", argv)
            self.assertIn("kitty_override=allow_remote_control=socket-only", argv)
            self.assertIn(f"kitty_override=include {tconf}", argv)
            self.assertIn(f"kitty_override=cwd={d}", argv)
            self.assertEqual(argv[-2:], ["--", "zsh"])


if __name__ == "__main__":
    unittest.main()
