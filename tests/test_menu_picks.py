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

    def test_over_budget_uses_one_image(self):
        self.render.return_value.width = 3000
        self.screen.columns += 1
        for key in ("down", "up", "down", "up"):
            self.menu.key(key)
            self.assertIn(b"a=T,", self.last())
            self.assertNotIn(b"a=p,", self.last())
        self.assertFalse(self.menu.picks)
