"""The palette as text cells is a card sized to what it lists, not a sheet over the whole pane."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import kittymux_modal as M  # noqa: E402


class PaletteRect(unittest.TestCase):
    """The palette is a card high on the screen, sized to its list (it was a sheet over the whole pane)."""

    def test_a_short_list_makes_a_short_card_high_up(self):
        x, y, w, h = M.palette_rect(200, 60, 5)
        self.assertEqual(h, 5 + M.PALETTE_CHROME_ROWS)
        self.assertEqual(y, 60 // 6)
        self.assertEqual(w, M.PALETTE_MAX_COLS)
        self.assertEqual(x, (200 - w) // 2)

    def test_a_long_list_stops_at_the_window(self):
        x, y, w, h = M.palette_rect(120, 40, 500)
        self.assertLessEqual(y + h, 40)

    def test_a_narrow_window_is_the_card(self):
        self.assertEqual(M.palette_rect(40, 30, 5), (0, 0, 40, 30))

    def test_it_always_fits(self):
        for cols in range(1, 260, 9):
            for rows in range(1, 90, 7):
                for n in (1, 6, 300):
                    x, y, w, h = M.palette_rect(cols, rows, n)
                    self.assertTrue(x >= 0 and y >= 0 and x + w <= cols and y + h <= rows, (cols, rows, n))


if __name__ == "__main__":
    unittest.main()
