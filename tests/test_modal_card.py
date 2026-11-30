"""The Usage overlay is a card sized to what it holds, not the pane painted end to end (the trial showed a full-height
dark sheet with the keys pinned to the bottom of a 1080p pane)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import kittymux_modal as M  # noqa: E402


class CardRect(unittest.TestCase):
    def test_a_short_body_makes_a_short_card_in_a_tall_pane(self):
        x, y, w, h = M.card_rect(200, 60, 8)
        self.assertEqual(h, 8 + M.CARD_CHROME_ROWS)
        self.assertLess(h, 60 // 2)

    def test_the_card_is_centred_and_capped_in_width(self):
        x, y, w, h = M.card_rect(200, 60, 8)
        self.assertEqual(w, M.CARD_MAX_COLS)
        self.assertEqual(x, (200 - w) // 2)

    def test_the_card_sits_a_little_above_the_middle(self):
        x, y, w, h = M.card_rect(200, 60, 8)
        below = 60 - (y + h)
        self.assertGreater(below, y)

    def test_a_long_body_is_capped_by_the_window_and_keeps_a_margin(self):
        x, y, w, h = M.card_rect(120, 30, 500)
        self.assertEqual(h, 28)
        self.assertGreaterEqual(y, 1)
        self.assertLessEqual(y + h, 30)

    def test_a_narrow_window_is_the_card(self):
        self.assertEqual(M.card_rect(40, 30, 8), (0, 0, 40, 30))

    def test_a_card_always_fits_the_window(self):
        for cols in range(1, 260, 7):
            for rows in range(1, 90, 5):
                for body in (0, 3, 40, 400):
                    x, y, w, h = M.card_rect(cols, rows, body)
                    self.assertTrue(0 <= x and 0 <= y and x + w <= cols and y + h <= rows, (cols, rows, body))

    def test_the_page_is_what_the_chrome_leaves(self):
        self.assertEqual(M.card_page((0, 0, 64, 13), False), 8)
        self.assertEqual(M.card_page((0, 0, 40, 30), True), 27)


if __name__ == "__main__":
    unittest.main()
