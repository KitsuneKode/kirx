import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import kittymux_cards as C
import kittymux_switches as S


class Cards(unittest.TestCase):
    def test_default(self):
        self.assertFalse(S.get("cards").default)

    def test_layout(self):
        for scale in (1, 4 / 3):
            p = lambda n: round(n * scale)
            a = C.card((0, 0, p(400), p(300)), (0, 0, p(800), p(300)), scale)
            b = C.card((p(400), 0, p(800), p(300)), (0, 0, p(800), p(300)), scale)
            self.assertEqual(a[:2], (p(8), p(8)))
            self.assertLessEqual(abs(b[0] - a[2] - p(8)), 1)
            drag, buttons = C.targets(a, scale, True, 40)
            self.assertEqual(len(buttons), 6)
            self.assertEqual(drag[2], buttons[0][1][0])
            self.assertEqual(drag[3] - drag[1], p(36))
            self.assertEqual(C.targets(a, scale, False, 40)[1], buttons)

    def test_narrow(self):
        self.assertFalse(C.targets((0, 0, 120, 200), 1, True, 90)[1])
        self.assertEqual(C.targets((0, 0, 120, 200), 1, True, 90)[0], (0, 0, 120, 36))

    def test_missing_library_is_inert(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from unittest.mock import patch
        import kittymux_layout as layout

        with TemporaryDirectory() as d, patch.object(C, "LIB", Path(d) / "missing.so"):
            self.assertFalse(C.available())
            before = layout.gated_conf((0, 51, 1), d, True)
            S.set_switch(d, "cards", True)
            self.assertEqual(before, layout.gated_conf((0, 51, 1), d, True))

    def test_an_upgrade_reaches_a_process_that_already_loaded_the_old_encoder(self):
        """A kitty that kept the old, colour-rounding encoder drew a blank pane with a cut header."""
        import ctypes
        import importlib
        import shutil
        import subprocess
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        cc = shutil.which("cc")
        if not cc:
            self.skipTest("no C compiler")
        code = """#include <stddef.h>
        size_t encode(const void *s, size_t w, size_t h, unsigned char *out, size_t cap) { out[25] = KIND; return 60; }"""
        with TemporaryDirectory() as d:
            lib = Path(d) / "libcards_encode.so"

            def build(kind):
                new = Path(d) / "new.so"
                subprocess.run([cc, "-shared", "-fPIC", "-xc", f"-DKIND={kind}", "-o", new, "-"], input=code.encode(), check=True)
                new.replace(lib)                                  # as cargo does: another file under the same name
                C.encoder.cache_clear()                           # as a reload does

            def kind_by_path():
                out = ctypes.create_string_buffer(64)
                ctypes.CDLL(str(lib)).encode(None, 1, 1, out, 64)
                return out.raw[25]

            self.addCleanup(lambda: C.encoder.cache_clear())   # the reload below replaces the wrapper
            with patch.object(C, "LIB", lib):
                build(3)
                self.assertFalse(C.available(), "an encoder that rounds colours must turn cards off")
                self.assertEqual(kind_by_path(), 3)
                build(6)
                self.assertEqual(kind_by_path(), 3, "control: the loader hands back the old library by path")
                self.assertTrue(C.available())
                opened = len(os.listdir("/proc/self/fd"))
                for _ in range(5):                                # five reloads of an unchanged library
                    importlib.reload(C)
                    C.LIB = lib
                    self.assertTrue(C.available())
                self.assertEqual(len(os.listdir("/proc/self/fd")), opened)

    def test_padding_and_compensatory_pixels(self):
        from collections import namedtuple

        E = namedtuple("Edges", "left top right bottom", defaults=[0] * 4)
        G = namedtuple("Geometry", "left top right bottom xnum ynum spaces compensatory")
        g = G(17, 16, 481, 386, 58, 18, E(17, 16, 19, 14), E(2, 3, 4, 1))
        for pad, x, y in [((11, 8, 11, 8), 18, 46), ((31, 58, 32, 24), 39, 66)]:
            result = C.reshape(g, (0, 0, 500, 400), 1, pad, (8, 18))
            self.assertEqual((result.left, result.top), (x, y))
            self.assertEqual(result.bottom + result.spaces.bottom, 400)
            self.assertGreaterEqual(result.spaces.right, 8 + pad[2])
        self.assertIsNone(C.reshape(g, (0, 0, 500, 400), 1, (500, 0, 0, 0), (8, 18)))

    def test_foreground_does_not_walk_the_process_table(self):
        from types import SimpleNamespace
        from unittest.mock import patch, mock_open

        child = SimpleNamespace(child_fd=7, argv=["sh"], current_cwd="/", cwd="/")
        with (
            patch.object(os, "tcgetpgrp", return_value=42),
            patch.object(os, "readlink", return_value="/src"),
            patch("builtins.open", mock_open(read_data=b"nvim\0x.py\0")) as read,
        ):
            self.assertEqual(C.foreground(child), (["nvim", "x.py"], "/src"))
            read.assert_called_once_with("/proc/42/cmdline", "rb")
        with patch.object(os, "tcgetpgrp", side_effect=OSError):
            self.assertEqual(C.foreground(child), (["sh"], "/"))

    def test_borders_track_the_theme(self):
        import kittymux_theme as theme

        for bg, fg, accent in [
            (0x0D1117, 0xE6EDF3, 0x4C9DF3),
            (0xFFFFFF, 0x1F2328, 0x0969DA),
            (0x777777, 0x797979, 0x757575),
            (0, 0xFFFFFF, 0xFFFFFF),
        ]:
            for opacity in (1, .85):
                active, quiet = theme.pane_lines(bg, fg, None, opacity)
                self.assertGreaterEqual(theme.contrast(active, bg), 4.3)
                self.assertGreaterEqual(theme.contrast(quiet, bg), 1.5)
                self.assertGreater(theme.contrast(active, bg), theme.contrast(quiet, bg) * 1.35)

    def test_coloured_focus_is_opt_in(self):
        import kittymux_theme as theme
        self.assertFalse(S.get("card-focus-color").default)
        self.assertEqual(theme.pane_lines(0, 0xffffff, 0x4c9df3)[0], 0x4c9df3)
        neutral = theme.pane_lines(0, 0xffffff, None)[0]
        self.assertEqual(neutral >> 16, neutral & 255)

    def test_task_titles_and_duplicates(self):
        self.assertEqual(C.agent_title("claude", "Claude Code", "web"), "Claude Code")
        self.assertEqual(C.agent_title("claude", "Claude: Add tests | web", "web"), "Add tests")
        self.assertEqual(C.agent_title("codex", "I'll review this now.", "web"), "Codex")
        panes = [(i, (), False, "Shell", "~/web", "") for i in (5, 9)]
        out = C.disambiguate(panes)
        self.assertNotEqual(out[0][3], out[1][3])
        self.assertEqual(C.disambiguate(panes[:1]), tuple(panes[:1]))

    def test_hit_boundaries(self):
        for scale in (1, 4 / 3):
            for count in (1, 4, 8):
                for width in (52, 422):
                    for i in range(count):
                        left = 241 + round(i % 4 * width * scale)
                        top = 8 + round(i // 4 * 280 * scale)
                        rect = left, top, left + round((width - 8) * scale), top + 260
                        for active in (False, True):
                            drag, buttons = C.targets(rect, scale, active, 60)
                            card = rect, drag, buttons
                            self.assertEqual(C.hit(card, left, top), "header")
                            self.assertIsNone(C.hit(card, rect[2], top))
                            self.assertIsNone(C.hit(card, left, drag[3]))
                            self.assertEqual(len(buttons), 6 if width > 100 else 0)
                            for name, (l, t, r, b) in buttons:
                                self.assertEqual(C.hit(card, l, t), name)
                                self.assertEqual(C.hit(card, r - .01, b - .01), name)
                                self.assertEqual(C.hit(card, r, t), "header")
                                self.assertEqual(C.hit(card, l, b), "header")
                                self.assertEqual(C.hit(card, l - .01, t), "header")
                                self.assertEqual(C.hit(card, l, t - .01), "header")

    def test_button_capture_does_not_repaint_on_motion_or_follow_focus(self):
        from types import SimpleNamespace as NS
        from unittest.mock import Mock, patch

        w = NS(id=7)
        tab = NS(active_window=w)
        tm = NS(active_tab=tab, _kirx_owner=tab, recent_title_bar_mouse_events=Mock(), os_window_id=1)
        boss = NS(window_id_map={7: w}, combine=Mock())
        rect = (0, 0, 500, 200)
        card = rect, *C.targets(rect, 1, True, 40)
        px = NS(_S=NS(windows={1: {"cards": {7: card}}}))
        fdt = NS(
            GLFW_MOUSE_BUTTON_LEFT=0, GLFW_PRESS=1, GLFW_RELEASE=0, get_boss=lambda: boss,
            get_window_being_dragged=lambda: (7, False, 347, 18),
            set_window_being_dragged=Mock(), mark_os_window_dirty=Mock(),
        )
        native = Mock()
        handle = C.title_mouse(native)
        with patch.dict(sys.modules, {"kitty.fast_data_types": fdt, "kittymux_pxbar": px}):
            handle(tm, 7, 347, 18, 0, 0, 1)
            for x in range(366, 381):
                handle(tm, 7, x, 18, -1, 0, -1)
            fdt.mark_os_window_dirty.assert_called_once_with(1)
            native.assert_not_called()
            boss.combine.assert_not_called()
            handle(tm, 7, 373, 18, 0, 0, 0)  # Released on split down.
            boss.combine.assert_not_called()
            handle(tm, 7, 347, 18, 0, 0, 1)
            tab.active_window = NS(id=8)
            handle(tm, 7, 347, 18, 0, 0, 0)
            boss.combine.assert_not_called()
            tab.active_window = w
            handle(tm, 7, 347, 18, 0, 0, 1)
            handle(tm, 7, 348, 20, 0, 0, 0)
            boss.combine.assert_called_once_with("launch --location=vsplit --cwd=current", window_for_dispatch=w)
            tm._kirx_owner = None
            handle(tm, 7, 347, 18, 0, 0, 1)
            native.assert_called_once_with(tm, 7, 347, 18, 0, 0, 1)

class Scene(unittest.TestCase):
    """When the cards may take over the layout, with kitty faked."""

    def setUp(self):
        # Never read the switches of the person running the tests.
        import tempfile
        from unittest import mock
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, KITTYMUX_STATE=tmp.name, KITTYMUX_CARD_FOCUS_COLOR="0")
        env.start()
        self.addCleanup(env.stop)

    def run_scene(self, bar, drawn, pane, times=1, change=None, zoomed=False, sliver=False):
        from collections import namedtuple
        from types import SimpleNamespace as N
        from unittest import mock

        Spaces = namedtuple("Spaces", "left top right bottom", defaults=(0, 0, 0, 0))
        Geometry = namedtuple("Geometry", "left top right bottom xnum ynum spaces compensatory")
        w = N(id=1, geometry=None, child=None, title="", effective_padding=lambda side: 8)
        group = N(id=1, windows=[w])
        tab = N(id=1, _kirx_small=False, relayouts=0, width=pane)
        groups = [group]
        if sliver:
            tiny = N(id=2, geometry=Geometry(1790, 0, 1800, 1000, 1, 50, Spaces(), Spaces()),
                     effective_padding=w.effective_padding)
            groups.append(N(id=2, windows=[tiny]))
        tab.windows = N(iter_visible_groups=lambda: groups, active_group=group)
        tab.current_layout = N(layout_state=lambda: {"maximized": zoomed})
        bounds = N(left=bar, top=0, right=1800, bottom=1000)

        def relayout():
            tab.relayouts += 1
            g = Geometry(bar, 0, bar + tab.width, 1000, 1, 1, Spaces(), Spaces())
            setup = getattr(tab, "_kirx_cards", None)
            tab._kirx_small = False
            if setup:
                new = C.reshape(g, setup[0], setup[1], (8, 8, 8, 8), setup[2], setup[3])
                w._kirx_header = bool(new)
                tab._kirx_small = sliver or new is None
                g = new or g
            w.geometry = g

        tab.relayout = relayout
        relayout()
        tab.relayouts = 0
        tm = N(active_tab=tab, os_window_id=1)
        fast = N(
            get_options=lambda: N(background=0, background_opacity=1),
            pt_to_px=lambda pt, osw: 96,
            viewport_for_window=lambda osw: (bounds, None, 1800, 1000, 10, 20),
        )
        with mock.patch.dict(sys.modules, {"kitty": N(fast_data_types=fast), "kitty.fast_data_types": fast}), \
                mock.patch.multiple(C, ready=lambda: True, available=lambda: True, install=lambda: True,
                                    foreground=lambda child: (("sh",), "/")):
            out = []
            for i in range(times):
                if change == i:
                    tab.width = 700
                    relayout()
                    tab.relayouts = 0
                out.append(C.scene(tm, bar, 1000, drawn))
        return out, tab

    def test_zoom_with_a_pill_reserves_space_only_for_rendered_cards(self):
        from unittest.mock import patch
        with patch.object(C.pills, "collect", return_value=((3, ()),)):
            (scene,), _ = self.run_scene(240, 1, 1550, zoomed=True, sliver=True)
        self.assertIsNotNone(scene)
        self.assertEqual([pane[0] for pane in scene[2]], [1])
        self.assertLess(scene[2][0][1][3], 1000 - C.pills.reserve(1))

    def test_rail_keeps_the_same_vertical_geometry(self):
        for width in (60, 72, 168, 240):
            out, tab = self.run_scene(width, 1.5, 700)
            self.assertTrue(out[0])
            self.assertEqual(tab.windows.active_group.windows[0].geometry.top, 46)

    def test_atlas_budget(self):
        from kittymux_atlas import plan
        for scale in (1, 4/3, 2):
            for count in (1, 3, 8):
                for width in (40, 64, 96):
                    w, h = round(width * scale), round(750 * scale)
                    a = plan(w, h, 1800, scale, scale, count)
                    self.assertIsNotNone(a)
                    self.assertGreaterEqual(a.title, 32 * scale)
                    self.assertLessEqual((count * a.title + a.buttons) * a.strip,
                                         3 * (3 * a.margin - 4) * ((h - 4) // 2))
                    if count == 3 and width >= 64:
                        self.assertGreaterEqual(a.title, 140 * scale)
        self.assertIsNone(plan(64, 140, 1200, 1, 1, 8))
        self.assertIsNone(plan(240, 140, 1200, 1, 1, 8))
        for height in range(260, 651, 10):
            for count in (1, 3, 8):
                self.assertEqual(bool(plan(72, height, 1200, 1, 1, count, 8)),
                                 bool(plan(240, height, 1200, 1, 1, count, 8)))

    def test_a_pane_too_small_for_a_card_is_laid_out_once(self):
        out, tab = self.run_scene(240, 1, 30, times=4)
        self.assertEqual(out, [None] * 4)
        self.assertEqual(tab.relayouts, 2)          # tried, put back, and then left alone

    def test_a_pane_that_grows_gets_its_card(self):
        out, tab = self.run_scene(240, 1, 30, times=4, change=2)
        self.assertEqual([bool(x) for x in out], [False, False, True, True])
        self.assertEqual(tab.relayouts, 1)

    def test_a_zoomed_pane_without_a_header_is_refused_once_too(self):
        out, tab = self.run_scene(240, 1, 30, times=4, zoomed=True)
        self.assertEqual((out, tab.relayouts), ([None] * 4, 2))


class OldHelpers(unittest.TestCase):
    """kitty reads the config before the bar refreshes the helpers it kept from the release before an upgrade."""

    def test_a_catalog_from_before_the_cards_does_not_break_the_config(self):
        import tempfile
        import kittymux_layout as L

        with tempfile.TemporaryDirectory() as sdir:
            real = S.enabled

            def old(name, *args, **kw):
                if name == "cards":
                    raise ValueError("unknown setting 'cards'")
                return real(name, *args, **kw)

            S.enabled = old
            self.assertIn("custom_shaders", L.gated_conf((0, 51, 1), sdir, True))
            self.assertIsNot(S.enabled, old)        # it read this release's catalog instead
