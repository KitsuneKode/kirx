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


class PaletteRect(unittest.TestCase):
    """The palette is a card high on the screen, sized to its list (it was a sheet over the whole pane)."""

    def test_a_short_list_makes_a_short_card_high_up(self):
        x, y, w, h = M.palette_rect(200, 60, 5)
        self.assertEqual(h, 5 + M.PALETTE_CHROME_ROWS)
        self.assertEqual(y, 60 // 6)
        self.assertEqual(w, M.PALETTE_MAX_COLS)
        self.assertEqual(x, (200 - w) // 2)

    def test_a_long_list_stops_at_the_window_and_the_room_says_how_much_fits(self):
        x, y, w, h = M.palette_rect(120, 40, 500)
        self.assertLessEqual(y + h, 40)
        self.assertEqual(M.palette_list_room(120, 40), h - M.PALETTE_CHROME_ROWS)

    def test_a_narrow_window_is_the_card(self):
        self.assertEqual(M.palette_rect(40, 30, 5), (0, 0, 40, 30))
        self.assertEqual(M.palette_list_room(40, 30), 27)

    def test_it_always_fits(self):
        for cols in range(1, 260, 9):
            for rows in range(1, 90, 7):
                for n in (1, 6, 300):
                    x, y, w, h = M.palette_rect(cols, rows, n)
                    self.assertTrue(x >= 0 and y >= 0 and x + w <= cols and y + h <= rows, (cols, rows, n))


if __name__ == "__main__":
    unittest.main()


class SettingsKind(unittest.TestCase):
    """The settings card is its own modal kind: its command line also names sidebar-kit.py, which usage's hints match."""

    def test_a_settings_overlay_is_settings_not_usage(self):
        w = {"id": 9, "overlay_parent": 3, "is_overlay": True, "cmdline": ["kitten", "sidebar-kit.py", "--settings"], "user_vars": {}}
        self.assertEqual(M.modal_kind_of(w), "settings")
        w["user_vars"] = {M.MODAL_KIND_VAR: "settings"}
        self.assertEqual(M.modal_kind_of(w), "settings")
        u = {"id": 8, "overlay_parent": 3, "is_overlay": True, "cmdline": ["kitten", "sidebar-kit.py", "--usage"], "user_vars": {}}
        self.assertEqual(M.modal_kind_of(u), "usage")
