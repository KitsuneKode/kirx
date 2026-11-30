"""While an overlay is up (the palette, the Usage card, peek, one of kitty's kittens) it is the tab's active window. The bar must
keep naming the pane under it: with Usage open the row read "kittymux-usage" and wore a shell's mark instead of the agent's."""
import types
import unittest

from test_tab_bar_header import load_tab_bar


class OverlayTitleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tb, cls.boss = load_tab_bar()

    def _tab(self, active, name=""):
        tab = types.SimpleNamespace(active_window=active, name=name)
        self.boss.tab_for_id = lambda tid: tab if tid == 7 else None
        return types.SimpleNamespace(tab_id=7, title=active.title)

    def test_an_overlay_shows_the_pane_under_it(self):
        pane = types.SimpleNamespace(title="claude: fix the bar", overlay_parent=None)
        overlay = types.SimpleNamespace(title="kittymux-usage", overlay_parent=pane)
        self.assertEqual(self.tb._title_of(self._tab(overlay)), "claude: fix the bar")
        self.assertIs(self.tb._base_window(overlay), pane)

    def test_a_plain_pane_keeps_its_own_title(self):
        pane = types.SimpleNamespace(title="zsh", overlay_parent=None)
        self.assertEqual(self.tb._title_of(self._tab(pane)), "zsh")

    def test_a_tab_you_named_keeps_kittys_title(self):
        pane = types.SimpleNamespace(title="nvim", overlay_parent=None)
        overlay = types.SimpleNamespace(title="kittymux-usage", overlay_parent=pane)
        tab = self._tab(overlay, name="notes")
        tab.title = "notes"
        self.assertEqual(self.tb._title_of(tab), "notes")

    def test_nested_overlays_walk_down_but_stop(self):
        pane = types.SimpleNamespace(title="zsh", overlay_parent=None)
        a = types.SimpleNamespace(title="a", overlay_parent=pane)
        b = types.SimpleNamespace(title="b", overlay_parent=a)
        self.assertIs(self.tb._base_window(b), pane)
        loop = types.SimpleNamespace(title="loop")
        loop.overlay_parent = loop
        self.assertIs(self.tb._base_window(loop), loop)


if __name__ == "__main__":
    unittest.main()
