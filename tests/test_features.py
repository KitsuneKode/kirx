import kmx_tmp  # noqa: F401  (temp dirs made here are removed at exit)
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_features as F  # noqa: E402


class FeatureTests(unittest.TestCase):
    def setUp(self):
        self.sdir = tempfile.mkdtemp()

    def test_defaults(self):
        self.assertEqual(F.resolve_all(self.sdir, {}), F.DEFAULTS)
        self.assertTrue(F.enabled("titles", self.sdir, {}))
        self.assertFalse(F.enabled("trail", self.sdir, {}))

    def test_flag_files_flip_the_default(self):
        open(os.path.join(self.sdir, "titles-off"), "w").close()
        open(os.path.join(self.sdir, "cursor-trail-on"), "w").close()
        self.assertEqual(F.source("titles", self.sdir, {}), (False, "flag"))
        self.assertEqual(F.source("trail", self.sdir, {}), (True, "flag"))

    def test_env_beats_flag(self):
        open(os.path.join(self.sdir, "titles-off"), "w").close()
        self.assertEqual(F.source("titles", self.sdir, {"KITTYMUX_TITLES": "on"}), (True, "env"))
        self.assertEqual(F.source("panetitle", self.sdir, {"KITTYMUX_PANETITLE": "0"}), (False, "env"))

    def test_garbage_env_is_ignored(self):
        self.assertEqual(F.source("titles", self.sdir, {"KITTYMUX_TITLES": "banana"}), (True, "default"))

    def test_off_flag_wins_over_on_flag(self):
        for n in ("titles-off", "titles-on"):
            open(os.path.join(self.sdir, n), "w").close()
        self.assertFalse(F.enabled("titles", self.sdir, {}))

    def test_unknown_feature_is_rejected(self):
        for call in (lambda: F.enabled("nope", self.sdir, {}), lambda: F.set_feature(self.sdir, "nope", True)):
            with self.assertRaises(ValueError):
                call()

    def test_set_feature_round_trip_leaves_no_file_at_the_default(self):
        F.set_feature(self.sdir, "titles", False)
        self.assertEqual(os.listdir(self.sdir), ["titles-off"])
        F.set_feature(self.sdir, "titles", True)
        self.assertEqual(os.listdir(self.sdir), [])
        F.set_feature(self.sdir, "trail", True)
        self.assertEqual(os.listdir(self.sdir), ["cursor-trail-on"])
        F.set_feature(self.sdir, "trail", False)
        self.assertEqual(os.listdir(self.sdir), [])

    def test_state_dir_precedence(self):
        self.assertEqual(F.state_dir({"KITTYMUX_STATE": "/a"}), "/a")
        self.assertEqual(F.state_dir({"XDG_STATE_HOME": "/x"}), "/x/kittymux")

if __name__ == "__main__":
    unittest.main()
