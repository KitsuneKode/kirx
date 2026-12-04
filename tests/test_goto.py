import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_goto as G  # noqa: E402
import kittymux_palette as P  # noqa: E402


class GotoLocalTests(unittest.TestCase):
    def test_list_local_sorts_visible_before_hidden_and_skips_files(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "zebra"))
            os.makedirs(os.path.join(d, "alpha"))
            os.makedirs(os.path.join(d, ".hidden"))
            with open(os.path.join(d, "notes.txt"), "w", encoding="utf-8") as f:
                f.write("hi")
            listing = G.list_local(d, home=d)
            self.assertEqual(listing.status, "ok")
            self.assertEqual(listing.dirs, ("alpha", "zebra", ".hidden"))
            self.assertEqual(G.display_path(d, d), "~")
            self.assertEqual(G.display_path(os.path.join(d, "alpha"), d), "~/alpha")

    def test_list_local_handles_missing_and_non_dir(self):
        with tempfile.TemporaryDirectory() as d:
            fpath = os.path.join(d, "plain")
            with open(fpath, "w", encoding="utf-8") as f:
                f.write("x")
            self.assertEqual(G.list_local(os.path.join(d, "nope")).status, "missing")
            self.assertEqual(G.list_local(fpath).status, "not_dir")

    def test_cd_command_quotes_spaces_and_metacharacters(self):
        cmd = G.cd_command("/tmp/a b; rm -rf /")
        self.assertTrue(cmd.startswith("cd -- "))
        self.assertTrue(cmd.endswith("\n"))
        self.assertIn("'/tmp/a b; rm -rf /'", cmd)

    def test_from_rex_result_filters_files_and_bad_names(self):
        res = {
            "path": "/home/u/work",
            "home": "/home/u",
            "status": "ok",
            "entries": [
                {"name": "src"},
                {"name": "README.md", "file": True},
                {"name": ".git"},
                {"name": "../escape"},
                {"name": "docs"},
            ],
        }
        listing = G.from_rex_result(res)
        self.assertEqual(listing.path, "/home/u/work")
        self.assertEqual(listing.dirs, ("docs", "src", ".git"))

    def test_items_and_action_validation(self):
        listing = G.DirListing("/home/u/work", "/home/u", "ok", ("api", "web"))
        its = G.items(listing, recent=["/home/u/other", "/home/u/work/api"])
        self.assertEqual(its[0]["action"], {"op": "goto-cd", "path": "/home/u/work"})
        self.assertTrue(any(it["title"] == ".." and it["browse_path"] == "/home/u" for it in its))
        self.assertTrue(any(it["title"] == "api" and it["browse_path"] == "/home/u/work/api" for it in its))
        recent = [it for it in its if it["group"] == "Recent"]
        self.assertEqual([r["title"] for r in recent], ["other"])
        self.assertEqual(P.validate_action({"op": "goto-cd", "path": "/home/u/work"}), {"op": "goto-cd", "path": "/home/u/work"})
        self.assertIsNone(P.validate_action({"op": "goto-cd", "path": "relative/path"}))
        self.assertIsNone(P.validate_action({"op": "goto-cd", "path": "/tmp/a\nrm -rf /"}))


if __name__ == "__main__":
    unittest.main()
