"""Exercise the in-kitty menu, including the commands sent to its private screen."""
import os
import sys
import types
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import kittymux_small as S
import kittymux_tabmenu as M
from tests.test_ask import K, DARK


class Picks(unittest.TestCase):
    def setUp(self):
        kitty = types.ModuleType("kitty")
        kitty.fast_data_types = K
        self.enterContext(patch.dict(sys.modules, {"kitty": kitty, "kitty.fast_data_types": K}))
        self.enterContext(patch.object(K, "viewport_for_window", return_value=(0,) * 6, create=True))
        self.enterContext(patch.object(S, "scale_of", return_value=1))
        self.enterContext(patch.object(S.Layer, "paint"))
        self.enterContext(patch.object(S.Layer, "__init__", self.layer))
        self.theme = self.enterContext(patch.object(S, "palette", return_value=DARK))
        self.screen = Mock(columns=80, lines=25)
        self.items = [{"title": str(i), "action": {"do": "split"}} for i in range(4)]
        self.render = self.enterContext(patch("kittymux_cardpx.render", return_value=types.SimpleNamespace(
            png=b"png", width=220, height=130, hits=[(i*28, (i+1)*28, i) for i in range(4)])))
        made = []
        with patch.object(S, "open_over", lambda b, o, k, make: made.append(make)):
            M._open(None, None, (100, 50), self.items, Mock())
        self.menu = made[0](None, None, self.screen, (900, 700, 1, 0, 0))

    @staticmethod
    def layer(card, boss, origin, overlay, view, pointer):
        card.boss, card.view, card.place, card.size = Mock(), view, pointer, None
        card.overlay = types.SimpleNamespace(screen=overlay, os_window_id=1, destroyed=False, actions_on_removal=[])

    def last(self):
        return self.screen.restore_scrollback.call_args.args[0]

    def test_lazy_pair_replaces_the_hidden_pick(self):
        m = self.menu
        self.assertEqual(self.render.call_count, 1)
        m.key("down")
        self.assertIn(b"i=2,", self.last())
        m.key("up")
        self.assertEqual(self.render.call_count, 2)
        self.assertIn(b"a=p,", self.last())
        self.assertIn(b"d=i,i=2", self.last())
        m.key("up")
        m.key("down")
        self.assertEqual(self.render.call_count, 3)
        m.key("down")
        self.assertEqual(self.render.call_count, 4)

    def test_invalidations_release_the_second_image_and_close_drops_picks(self):
        m = self.menu
        for change in (lambda: setattr(self.screen, "lines", 27),
                       lambda: self.items[0].update(title="Rename"),
                       lambda: setattr(self.theme, "return_value", object()),
                       lambda: setattr(m, "view", (901, 700, 1, 0, 0)),
                       lambda: setattr(m, "pressed", 0)):
            m.key("down")
            change()
            m.draw()
            self.assertIn(b"d=I,i=2", self.screen.restore_scrollback.call_args_list[-2].args[0])
            self.assertIn(b"a=T,", self.last())
        m.close()
        self.assertFalse(m.picks)

    def point(self, i, button=-1, action=0):
        self.menu.mouse(types.SimpleNamespace(x=120, y=54 + 28 * i, button=button, action=action))

    def test_sweep_reverse_click_and_stale_tick(self):
        m = self.menu
        m.previous = None
        m.boss.mouse_handler = m.mouse
        self.enterContext(patch.object(K, "get_boss", return_value=m.boss, create=True))
        timer = self.enterContext(patch("kittymux_timers.add", side_effect=[11, 12, 13]))
        # First event of a burst draws at once with no timer; only the rest of the burst is held back.
        self.point(1)
        self.assertEqual((m.index, self.render.call_count, timer.call_count), (1, 2, 0))
        for i in (2, 3, 2):
            self.point(i)
        self.assertEqual((m.index, self.render.call_count, timer.call_count), (2, 2, 1))
        S._hover_tick(11)
        self.assertEqual(self.render.call_args.args[2], 2)
        self.assertEqual(self.render.call_count, 3)
        self.assertIsNone(m.hover_timer)
        # Once idle past the burst window, the next move draws immediately with no timer.
        m.hover_at -= 1
        self.point(0)
        self.assertEqual((m.index, timer.call_count), (0, 1))
        self.point(1)
        self.assertEqual(timer.call_count, 2)
        self.point(3, 0, 1)
        self.assertEqual(self.render.call_args.kwargs["pressed"], 3)
        self.point(0)
        self.point(0, 0, 0)
        self.assertFalse(m.over, "dragging off must cancel the press")
        self.point(1, 0, 1)
        self.point(1, 0, 0)
        self.assertTrue(m.over)
        self.assertEqual(len(m.overlay.actions_on_removal), 1)
        draws = self.render.call_count
        S._hover_tick(12)
        S._hover_tick(13)
        self.assertEqual(draws, self.render.call_count)

    def test_over_budget_uses_one_image(self):
        # Exact boundary: 256 * 512 * 8 == 1 << 20 fits; 257 * 512 * 8 exceeds PICK_BYTES.
        self.render.return_value.width, self.render.return_value.height = 256, 512
        self.screen.columns += 1
        self.menu.key("down")
        self.assertEqual(len(self.menu.picks), 1)
        self.menu.key("up")
        self.assertEqual(len(self.menu.picks), 2)
        self.render.return_value.width = 257
        self.screen.columns += 1
        for key in ("down", "up", "down", "up"):
            self.menu.key(key)
            self.assertIn(b"a=T,", self.last())
            self.assertNotIn(b"a=p,", self.last())
        self.assertFalse(self.menu.picks)

    def test_hover_timer_is_cancelled_on_press_and_close(self):
        m = self.menu
        m.previous = None
        m.boss.mouse_handler = m.mouse
        self.enterContext(patch.object(K, "get_boss", return_value=m.boss, create=True))
        removed = []
        self.enterContext(patch.object(K, "remove_timer", side_effect=removed.append, create=True))
        self.enterContext(patch("kittymux_timers.add", side_effect=[21, 22]))
        self.point(1)
        self.point(2)
        self.point(3, 0, 1)
        self.assertEqual(removed, [21])
        self.point(3, 0, 0)
        self.assertTrue(m.over)
