"""A card picture has just as much room for tabs as the ordinary sidebar."""
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_cards as cards
import kittymux_groups as groups
import kittymux_pxbar as px
import kittymux_theme as theme
try:
    import kittymux_barpx as bar
except (ImportError, ValueError):
    bar = None


@unittest.skipUnless(bar and cards.available(), "needs cairo and the native card encoder")
class AtlasViewport(unittest.TestCase):
    def test_cards_never_displace_rows_or_paging_controls(self):
        manager = NS(os_window_id=5)
        boss = NS(os_window_map={5: manager}, set_background_image=lambda *a, **k: None)
        palette = theme.from_colors(dict(background=0x0D1116, foreground=0xDCE0E5))
        opts = NS(custom_shaders=(cards.PIPE,), background=palette.bg, background_opacity=1, active_border_color=None, bell_border_color=None)
        fast = NS(get_boss=lambda: boss, get_options=lambda: opts, pt_to_px=lambda *_: 128,
                  wakeup_main_loop=lambda: None, mark_os_window_dirty=lambda _: None)
        projects = ["web"] * 2 + ["api"] * 5 + ["infra"] * 5
        model = groups.group([groups.Row(i, f"Task {i}", project, active=i == 1, mark="codex")
                              for i, project in enumerate(projects, 1)], collapse_after=99)
        with patch.dict(sys.modules, {"kitty.fast_data_types": fast}), patch.object(px._S, "windows", {}), \
                patch.object(px._S, "view", {}), patch.object(px, "font_points", return_value=10.5), \
                patch.multiple(cards, ready=lambda: True, install=lambda: True, shape=lambda *_: (),
                               foreground=lambda _: (("sh",), "/")):
            for width in (99, 330):
                fast.viewport_for_window = lambda _: (NS(left=width), None, 1600, 1000, 11, 24)
                expected = bar.render(model, palette, width / (4 / 3), 1000 / (4 / 3), scale=4 / 3)
                for n in (1, 3, 8):
                    with self.subTest(width=width, panes=n):
                        panes = []
                        for i in range(n):
                            g = NS(left=width, top=120*i, right=1600, bottom=120*i+120,
                                   spaces=NS(left=0, right=0, top=0, bottom=0))
                            panes.append(NS(windows=[NS(id=i+1, geometry=g, child=None, title="Review changes")]))
                        manager.active_tab = NS(_kirx_small=False, relayout=lambda: None,
                                                windows=NS(iter_visible_groups=lambda: panes, active_group=panes[0]))
                        with patch.object(px, "metrics", return_value=(width, 1000, 4 / 3)):
                            px.publish(5, model, palette)
                        pic = px._S.windows[5]
                        self.assertEqual(len(pic["cards"]), n)
                        self.assertEqual(pic["shown"], expected.shown)
                        self.assertEqual(pic["hits"], expected.hits)
