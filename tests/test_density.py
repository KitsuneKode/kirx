"""Golden contract tests for Step 4: one density setting (`comfortable` | `compact`), still working mark, and header attention."""
import contextlib
import importlib.machinery
import importlib.util
import io
import os
import re
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "python"))

import kittymux_groups as G  # noqa: E402
import kittymux_layout as L  # noqa: E402
import kittymux_pxbar as PX  # noqa: E402
import kittymux_theme as T  # noqa: E402

try:
    import kittymux_barpx as BP  # noqa: E402
except (ImportError, ValueError):
    BP = None


def _load_cli():
    loader = importlib.machinery.SourceFileLoader("kittymux_cli_density_test", os.path.join(ROOT, "bin", "kittymux"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _pal(dark=True):
    if dark:
        return T.from_colors({"background": 0x1A1B26, "foreground": 0xC0CAF5, "active_border_color": 0x7AA2F7,
                              "color9": 0xF7768E, "color10": 0x9ECE6A, "color11": 0xE0AF68, "color12": 0x7AA2F7})
    return T.from_colors({"background": 0xF2F4F8, "foreground": 0x1E222A, "active_border_color": 0x2563EB,
                          "color9": 0xDC2626, "color10": 0x16A34A, "color11": 0xD97706, "color12": 0x2563EB})


class DensityResolutionTests(unittest.TestCase):
    def test_precedence_env_over_file_over_default(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(L.resolve_density(d, {}), ("comfortable", "default"))
            self.assertEqual(L.density(d, {}), "comfortable")
            L.set_density("compact", d)
            self.assertEqual(L.resolve_density(d, {}), ("compact", "file"))
            self.assertEqual(os.stat(os.path.join(d, L.DENSITY_FILE)).st_mode & 0o777, 0o600)
            self.assertEqual(L.resolve_density(d, {L.DENSITY_ENV: "comfortable"}), ("comfortable", "env"))
            self.assertEqual(L.resolve_density(d, {L.DENSITY_ENV: "nonsense"}), ("compact", "file"))
            with open(os.path.join(d, L.DENSITY_FILE), "w", encoding="utf-8") as f:
                f.write("invalid-value\n")
            self.assertEqual(L.resolve_density(d, {}), ("comfortable", "default"))

    def test_set_density_rejects_unknown_values(self):
        with tempfile.TemporaryDirectory() as d:
            for bad in ("", "cozy", "ultra", "rail"):
                with self.assertRaises(ValueError):
                    L.set_density(bad, d)


class GatedConfDensityTests(unittest.TestCase):
    def test_split_focus_and_padding_contract(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(L.DENSITY_ENV, None)
            os.environ.pop("KITTYMUX_CARD_PADDING", None)
            with tempfile.TemporaryDirectory() as d:
                open(os.path.join(d, "pxbar-on"), "w").close()
                pads = dict(existing_padding=(0.0, 0.0, 0.0, 0.0), existing_single_padding=(-1.0, -1.0, -1.0, -1.0))

                comf = L.gated_conf((0, 50, 0), d, slangc=True, **pads)
                # kitty's inactive_text_alpha fades a pane alone in its tab and every pane of an unfocused window: never emitted
                self.assertNotIn("inactive_text_alpha", comf)
                shader_line = [x for x in comf.splitlines() if x.startswith("custom_shaders ")][0]
                self.assertTrue(shader_line.endswith(" " + L.PXBAR_PIPELINE), shader_line)
                self.assertIn("window_title_bar_min_windows 2", comf)          # pane headers once a tab is split
                self.assertIn("window_padding_width 6 8 6 8", comf)          # floor lifted from 0; user padding > floor is preserved
                self.assertIn("window_margin_width 6 6 6 0", comf)

                L.set_density("compact", d)
                comp = L.gated_conf((0, 50, 0), d, slangc=True, **pads)
                self.assertNotIn("inactive_text_alpha", comp)
                self.assertIn("custom_shaders " + L.PXBAR_COMPACT_PIPELINE, comp)
                self.assertNotIn("window_padding_width", comp)
                self.assertNotIn("window_margin_width", comp)                # compact: no card, no card gap
                self.assertNotIn("single_window_padding_width", comp)

                no_slang = L.gated_conf((0, 50, 0), d, slangc=False, **pads)
                self.assertNotIn("inactive_text_alpha", no_slang)
                self.assertNotIn("custom_shaders", no_slang)
                self.assertNotIn("window_padding_width", no_slang)

                open(os.path.join(d, L.DIM_FLAG), "w").close()
                both = [x for x in L.gated_conf((0, 50, 0), d, slangc=True, **pads).splitlines()
                        if x.startswith("custom_shaders ")]
                self.assertEqual(len(both), 1)
                self.assertIn("kittymux-splitdim.pipeline", both[0])
                self.assertNotIn("dim-inactive-windows", both[0])
                self.assertLess(both[0].index("kittymux-splitdim"), both[0].index("kittymux-pxbar-compact.pipeline"))

    def test_shaders_have_no_animation_step_66_and_support_compact_card_off(self):
        shaders = os.path.join(ROOT, "assets", "shaders")
        for name in ("kittymux-pxbar.pipeline", "kittymux-pxbar-card.pipeline", "kittymux-pxbar-compact.pipeline"):
            with open(os.path.join(shaders, name), encoding="utf-8") as f:
                text = f.read()
            self.assertNotIn("animation_step 66", text, name)
            self.assertNotIn("kittymux-pxwave", text, name)
            self.assertEqual([int(m.group(1)) for m in re.finditer(r"animation_step\s+(\d+)", text)], [0], name)
        with open(os.path.join(shaders, "kittymux-pxbar-compact.pipeline"), encoding="utf-8") as f:
            self.assertIn("var bool CARD_ON = false", f.read())
        with open(os.path.join(shaders, "kittymux-pxbar.slang"), encoding="utf-8") as f:
            slang = f.read()
        self.assertIn("static const bool CARD_ON = true;", slang)
        self.assertIn("if (!CARD_ON) return color;", slang)


class StillWaveAndCellFallbackTests(unittest.TestCase):
    def test_pxbar_publish_never_fires_wave_on_and_phase_stays_zero(self):
        from test_tab_bar_header import load_tab_bar, RecordingScreen
        tb, boss = load_tab_bar()
        self.assertEqual(tb._px_phase("working"), 0)

        fired = []
        saved_win = dict(PX._S.windows)
        saved_view = dict(PX._S.view)
        saved_wave = dict(PX._S.wave)
        try:
            PX._S.windows.clear()
            PX._S.view.clear()
            PX._S.wave.clear()
            groups = G.group([G.Row(tab_id=1, title="Claude Code", project="kitsunesnipe",
                                    state="working", mark="claude", meta="Working · 6m", meta_tone="working", active=True)])
            fake_pic = types.SimpleNamespace(png=b"png", hits=(), start=0, shown=1, total=1)
            fake_bp = types.SimpleNamespace(render=lambda *a, **kw: fake_pic)
            fdt = types.SimpleNamespace(
                get_boss=lambda: types.SimpleNamespace(os_window_map={1: None}, set_background_image=lambda *a, **kw: None),
                mark_os_window_dirty=lambda osw: None,
                wakeup_main_loop=lambda: None,
                fire_custom_shader_event=lambda name, osw: fired.append((name, osw)),
            )
            with mock.patch.dict(sys.modules, {"kitty.fast_data_types": fdt, "kittymux_barpx": fake_bp}), \
                    mock.patch.object(PX, "metrics", return_value=(268, 700, 1.0)), \
                    mock.patch.object(PX, "cross_shown", return_value=True):
                self.assertTrue(PX.publish(1, groups, _pal(True), "archlinux", animate=True))
            self.assertNotIn("kmx-wave-on", [n for n, _ in fired])
        finally:
            PX._S.windows.clear(); PX._S.windows.update(saved_win)
            PX._S.view.clear(); PX._S.view.update(saved_view)
            PX._S.wave.clear(); PX._S.wave.update(saved_wave)

    def test_draw_px_falls_back_silently_to_cell_bar_if_pxbar_fails(self):
        from test_tab_bar_header import load_tab_bar, RecordingScreen
        tb, boss = load_tab_bar()
        tm = types.SimpleNamespace(os_window_id=9, tab_bar_hidden=False, tab_bar_should_be_visible=True, tab_bar_data=[])
        boss.os_window_map[9] = tm
        self.addCleanup(boss.os_window_map.pop, 9, None)
        tb._MEMO.pop(("px_failed", 9), None)
        screen = RecordingScreen()
        fallback = mock.MagicMock(return_value=14)
        with mock.patch.object(tb.kittymux_pxbar, "publish", side_effect=ImportError("no cairo")), \
                mock.patch.object(tb.kittymux_pxbar, "clear"), \
                mock.patch.object(tb, "_host", return_value="archlinux"), \
                mock.patch.object(tb, "_features", return_value={}), \
                mock.patch.object(tb, "_draw_vertical", fallback):
            end = tb._draw_px(types.SimpleNamespace(os_window_id=9), screen, types.SimpleNamespace(tab_id=1), 1,
                             types.SimpleNamespace(for_layout=False), _pal(True))
        self.assertEqual(end, 14)
        fallback.assert_called_once()


@unittest.skipIf(BP is None, "cairo/pango/rsvg not installed")
class RenderDensityContractTests(unittest.TestCase):
    def _scene(self, *, waiting=0, phase=0):
        rows = [
            G.Row(tab_id=1, title="Claude Code", project="kitsunesnipe", state="working",
                  mark="claude", meta="Working · 6m", meta_tone="working", phase=phase, active=True),
            G.Row(tab_id=2, title="zsh", project="kitsunesnipe", state="idle"),
        ]
        if waiting:
            rows.append(G.Row(tab_id=3, title="Codex", project="kitsunesnipe", state="waiting",
                              mark="codex", meta="Allow bash?", meta_tone="waiting"))
        return G.group(rows)

    def test_comfortable_vs_compact_row_heights_and_hairline_light_dark(self):
        for dark in (True, False):
            p = _pal(dark)
            for width in (168, 268):
                comf = BP.render(self._scene(), p, width=width, height=400, host="archlinux", density="comfortable")
                comp = BP.render(self._scene(), p, width=width, height=400, host="archlinux", density="compact")
                tabs_comf = [h for h in comf.hits if h.kind == "tab"]
                tabs_comp = [h for h in comp.hits if h.kind == "tab"]
                self.assertEqual([h.y1 - h.y0 for h in tabs_comf], [BP.ROW2_H, BP.ROW_H])
                self.assertEqual([h.y1 - h.y0 for h in tabs_comp], [BP.DENSITIES["compact"]["row2_h"], BP.DENSITIES["compact"]["row_h"]])
                self.assertLess(tabs_comp[-1].y1, tabs_comf[-1].y1)
                for d in ("comfortable", "compact"):
                    self.assertEqual(len({BP.render(self._scene(phase=ph), p, width=width, height=400,
                                                    host="archlinux", density=d).png for ph in (0, 1, 2)}), 1)

    def test_compact_draws_right_edge_hairline(self):
        import cairo
        def right_edge_rgba(png_bytes, x, y):
            surf = cairo.ImageSurface.create_from_png(io.BytesIO(png_bytes))
            stride = surf.get_stride()
            data = surf.get_data()
            off = y * stride + x * 4
            return tuple(data[off:off + 3])

        p = _pal(True)
        comf = BP.render(self._scene(), p, width=240, height=300, host="archlinux", density="comfortable")
        comp = BP.render(self._scene(), p, width=240, height=300, host="archlinux", density="compact")
        self.assertNotEqual(right_edge_rgba(comp.png, comp.width - 1, 60), right_edge_rgba(comf.png, comf.width - 1, 60))

    def test_header_attention_pill_is_clickable_and_no_dock_chip_exists(self):
        calm = BP.render(self._scene(waiting=0), _pal(True), width=268, height=400, host="archlinux")
        self.assertNotIn("waiting", {h.project for h in calm.hits if h.kind == "act"})
        attn = BP.render(self._scene(waiting=1), _pal(True), width=268, height=400, host="archlinux")
        acts = {h.project: h for h in attn.hits if h.kind == "act"}
        self.assertIn("waiting", acts)
        w = acts["waiting"]
        self.assertEqual(BP.hit_at(attn.hits, (w.y0 + w.y1) // 2, (w.x0 + w.x1) // 2).project, "waiting")
        for forbidden in ("os-window-dock", "tab-dock"):
            for fname in ("kittymux_barpx.py", "kittymux_pxbar.py"):
                with open(os.path.join(ROOT, "python", fname), encoding="utf-8") as f:
                    self.assertNotIn(forbidden, f.read())

    def test_invalid_density_raises(self):
        with self.assertRaises(ValueError):
            BP.render(self._scene(), _pal(True), width=268, height=300, density="bogus")


class DensityCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = _load_cli()

    def test_show_set_and_reject_invalid(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"KITTYMUX_STATE": d}, clear=False):
            os.environ.pop(L.DENSITY_ENV, None)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = self.cli.density_cmd(["show"])
            self.assertEqual((rc, out.getvalue().strip()), (0, "density: comfortable"))

            out = io.StringIO()
            with mock.patch.object(self.cli, "_nudge_bars", return_value=1), contextlib.redirect_stdout(out):
                rc = self.cli.density_cmd(["compact"])
            self.assertEqual(rc, 0)
            self.assertIn("density: compact", out.getvalue())
            self.assertIn("reloaded 1 kitty", out.getvalue())
            self.assertEqual(L.density(d, {}), "compact")

            out = io.StringIO()
            with mock.patch.dict(os.environ, {L.DENSITY_ENV: "comfortable"}, clear=False), contextlib.redirect_stdout(out):
                rc = self.cli.density_cmd(["show"])
            self.assertEqual(rc, 0)
            self.assertEqual(out.getvalue().strip(), "density: comfortable  (env)")

            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = self.cli.density_cmd(["giant"])
            self.assertEqual(rc, 2)
            self.assertIn("unknown density", err.getvalue())


if __name__ == "__main__":
    unittest.main()
