"""What a row says after its name. In a T3 worktree every row read `Claude t3-f159fd72-983b1ea7…` and `nvim:t3-f159fd72-983b1ea75…`:
the folder repeated the branch the group's header shows and pushed the title off the row."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import kittymux_bartext as T  # noqa: E402

try:
    import kittymux_barpx as B  # noqa: E402  (cairo)
except Exception:  # pragma: no cover
    B = None


@unittest.skipIf(B is None, "cairo not installed")
class ShownPath(unittest.TestCase):
    def test_a_worktree_named_for_the_headers_branch_goes(self):
        self.assertEqual(B.shown_path("t3-f159fd72-983b1ea757bb0654", "t3/f159fd72"), "")

    def test_a_subfolder_inside_it_stays(self):
        self.assertEqual(B.shown_path("t3-f159fd72-983b1ea757bb0654/python", "t3/f159fd72"), "python")

    def test_a_worktree_on_another_branch_stays(self):
        self.assertEqual(B.shown_path("hue", "feat/side-sheet"), "hue")

    def test_a_plain_subfolder_stays(self):
        self.assertEqual(B.shown_path("python", "main"), "python")
        self.assertEqual(B.shown_path("", "main"), "")


class ToolTitle(unittest.TestCase):
    def test_a_title_ending_in_the_folder_reads_as_the_program(self):
        self.assertEqual(T.strip_project_suffix("nvim:t3-f159fd72-983b1ea757bb0654", "t3-f159fd72-983b1ea757bb0654"), "nvim")


if __name__ == "__main__":
    unittest.main()
