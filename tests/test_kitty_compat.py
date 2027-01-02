"""Compatibility probe for kitty internals (kittymux_kitty) and isolated optional hooks."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import NamedTuple
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

try:
    import kittymux_paint  # noqa: F401  # loaded once, outside the patched sys.modules: PyGObject cannot be imported a second time
except Exception:
    pass


def _make_kitty(version=(0, 52, 0), *, linux=True):
    """Build a complete fake kitty package matching what above, barwidth and peek use."""
    class Region:
        left = top = right = bottom = width = height = 0

    class Screen:
        columns = 80
        lines = 24
        def restore_scrollback(self, data):
            pass

    class WindowGeometry(NamedTuple):
        left: int = 0
        top: int = 0
        right: int = 0
        bottom: int = 0
        xnum: int = 0
        ynum: int = 0
        spaces: object = None
        compensatory: object = None

    class Edges(NamedTuple):
        left: int = 0
        top: int = 0
        right: int = 0
        bottom: int = 0

    class DrawData(NamedTuple):
        max_tab_title_length: int = 20

    class Options:
        tab_title_max_length = 20
        tab_bar_edge = 1
        tab_bar_style = "custom"
        tab_separator = " "
        tab_bar_min_tabs = 2
        input_delay = 3

    class Mappings:
        def dispatch_possible_special_key(self, ev):
            return False

    class Boss:
        all_tab_managers = ()
        def visual_window_select_mouse_handler(self, ev):
            pass
        def handle_tab_bar_mouse(self, os_window_id, x, y, button, modifiers, action):
            pass
        def mark_window_for_close(self, q=None):
            pass
        def confirm(self, msg, callback, *args, window=None, confirm_on_cancel=False, confirm_on_accept=True, title=""):
            pass
        def _change_font_size(self, sz_map):
            pass
        def cache_process_data(self, enable):
            pass

    class TabManager:
        def destroy(self, close_event=None):
            pass
        def layout_tab_bar(self):
            pass
        def update_tab_bar_data(self):
            pass
        def remove(self, removed_tab):
            pass
        def set_active_tab(self, tab, for_keep_focus=None):
            return True

    class Tab:
        def relayout(self):
            pass
        def remove_window(self, window, destroy=True, do_post_removal_update=True):
            pass
        def new_special_window(self, special_window, location=None, copy_colors_from=None):
            pass

    class TabBar:
        def layout(self):
            pass

    class Window:
        def __init__(self, *args, **kwargs):
            pass
        def set_title(self, title):
            pass
        def add_kitten_result_processor(self, callback):
            pass
        def set_geometry(self, new_geometry):
            pass
        def set_visible_in_layout(self, val):
            pass
        def write_to_child(self, data):
            pass
        def set_user_var(self, key, val):
            pass

    def SpecialWindow(cmd, overlay_for=None, cwd=None):
        return (cmd, overlay_for, cwd)

    def is_wayland(opts=None):
        return False
    is_wayland.ans = False

    def glfw_path(module):
        return f"/fake/glfw-{module}.so"

    constants = types.ModuleType("kitty.constants")
    constants.version = version
    constants.is_wayland = is_wayland
    constants.glfw_path = glfw_path

    fdt = types.ModuleType("kitty.fast_data_types")
    fdt.Region = Region
    fdt.Screen = Screen
    fdt.LEFT_EDGE = 1
    for name in (
        "GLFW_PRESS", "GLFW_RELEASE", "GLFW_REPEAT",
        "GLFW_MOUSE_BUTTON_LEFT", "GLFW_MOUSE_BUTTON_RIGHT",
        "GLFW_MOD_SHIFT", "GLFW_MOD_ALT", "GLFW_MOD_CONTROL", "GLFW_MOD_SUPER",
        "GLFW_FKEY_ENTER", "GLFW_FKEY_KP_ENTER", "GLFW_FKEY_ESCAPE",
        "GLFW_FKEY_LEFT", "GLFW_FKEY_RIGHT", "GLFW_FKEY_UP", "GLFW_FKEY_DOWN", "GLFW_FKEY_TAB",
    ):
        setattr(fdt, name, 1)
    fdt.viewport_for_window = lambda osw: (types.SimpleNamespace(left=48, top=0, right=1240, bottom=800), types.SimpleNamespace(width=48), 1240, 800, 8, 16)
    fdt.pt_to_px = lambda pt, osw=None: 96
    fdt.set_window_render_data = lambda *a: None
    fdt.set_window_padding = lambda *a: None
    fdt.set_window_title_bar_render_data = lambda *a: None
    fdt.update_window_visibility = lambda *a: None
    fdt.redirect_mouse_handling = lambda on: None
    fdt.add_window = lambda osw, tab, title="": 9
    fdt.remove_window = lambda osw, tab, wid: None
    fdt.mark_os_window_dirty = lambda osw: None
    fdt.wakeup_main_loop = lambda: None
    fdt.get_options = lambda: Options()
    fdt.get_boss = lambda: None
    fdt.is_modifier_key = lambda k: False
    fdt.set_options = lambda *a: None
    fdt.os_window_font_size = lambda osw, sz: None
    fdt.handle_for_window_id = lambda osw: 1
    fdt.get_os_window_size = lambda osw: {"width": 1240, "height": 800, "framebuffer_width": 1240, "framebuffer_height": 800}
    fdt.remove_timer = lambda t: None

    boss_mod = types.ModuleType("kitty.boss")
    boss_mod.Boss = Boss
    boss_mod.Mappings = Mappings

    tabs_mod = types.ModuleType("kitty.tabs")
    tabs_mod.TabManager = TabManager
    tabs_mod.Tab = Tab
    tabs_mod.SpecialWindow = SpecialWindow

    tab_bar_mod = types.ModuleType("kitty.tab_bar")
    tab_bar_mod.DrawData = DrawData
    tab_bar_mod.TabBar = TabBar

    window_mod = types.ModuleType("kitty.window")
    window_mod.Window = Window

    types_mod = types.ModuleType("kitty.types")
    types_mod.WindowGeometry = WindowGeometry
    types_mod.Edges = Edges

    opt_types = types.ModuleType("kitty.options.types")
    opt_types.Options = Options
    opt_mod = types.ModuleType("kitty.options")
    opt_mod.types = opt_types

    kitty_pkg = types.ModuleType("kitty")
    kitty_pkg.__path__ = []
    kitty_pkg.constants = constants
    kitty_pkg.fast_data_types = fdt
    kitty_pkg.boss = boss_mod
    kitty_pkg.tabs = tabs_mod
    kitty_pkg.tab_bar = tab_bar_mod
    kitty_pkg.window = window_mod
    kitty_pkg.types = types_mod
    kitty_pkg.options = opt_mod

    glfw = types.SimpleNamespace(**{
        f"glfwSet{n}Callback": object()
        for n in ("CursorPos", "CursorEnter", "MouseButton", "Scroll", "WindowFocus")
    })
    mods = {
        "kitty": kitty_pkg,
        "kitty.constants": constants,
        "kitty.fast_data_types": fdt,
        "kitty.boss": boss_mod,
        "kitty.tabs": tabs_mod,
        "kitty.tab_bar": tab_bar_mod,
        "kitty.window": window_mod,
        "kitty.types": types_mod,
        "kitty.options": opt_mod,
        "kitty.options.types": opt_types,
    }
    return mods, glfw


class KittyCompatTests(unittest.TestCase):
    def _rail_call(self):
        import kittymux_barwidth as bw
        import kittymux_layout as L
        opts = types.SimpleNamespace(tab_title_max_length=L.COMPACT_WIDTH, tab_bar_edge=1, tab_bar_style="custom")
        tm = types.SimpleNamespace(os_window_id=1)
        return bw._rail(tm, opts)

    def _run_with(self, mods, glfw, fn):
        import kittymux_kitty as compat
        compat.supported.cache_clear()                                     # each case is another kitty
        self.addCleanup(compat.supported.cache_clear)
        with (mock.patch.dict(sys.modules, mods),
              mock.patch.object(compat, "_load_glfw", return_value=glfw),
              mock.patch("kittymux_switches.enabled", return_value=True),
              mock.patch.dict(os.environ, {"KITTYMUX_NO_PIXELS": "0"})):
            return fn(compat)

    def test_newer_versions_pass_when_all_methods_arguments_and_fields_match(self):
        import kittymux_above as above
        import kittymux_peek as peek
        for version in ((0, 51, 1), (0, 51, 2), (0, 52, 0), (1, 0, 0)):
            mods, glfw = _make_kitty(version)
            with self.subTest(version=version):
                def body(compat):
                    ok, detail = compat.check()
                    self.assertTrue(ok, detail)
                    self.assertEqual(detail, "")
                    self.assertTrue(above.drawn())
                    self.assertIsNotNone(self._rail_call())
                    with mock.patch.object(peek, "install") as inst, \
                            mock.patch.object(peek._RT, "windows", {}), \
                            mock.patch.object(mods["kitty.fast_data_types"], "get_boss", lambda: types.SimpleNamespace(os_window_map={})):
                        peek.observe(1, False)
                        inst.assert_not_called()  # disabled returns early after compat passes
                self._run_with(mods, glfw, body)

    def test_older_ci_matrix_versions_fall_back_together(self):
        import kittymux_above as above
        import kittymux_peek as peek
        for version in ((0, 49, 1), (0, 49, 2), (0, 50, 0)):
            mods, glfw = _make_kitty(version)
            with self.subTest(version=version):
                def body(compat):
                    ok, detail = compat.check()
                    self.assertFalse(ok)
                    self.assertIn("0.51.1", detail)
                    self.assertFalse(above.drawn())
                    self.assertIsNone(self._rail_call())
                    with mock.patch.object(peek, "install") as inst:
                        peek.observe(1, True)
                        inst.assert_not_called()
                self._run_with(mods, glfw, body)

    def test_missing_or_changed_method_argument_or_field_falls_back_together(self):
        import kittymux_above as above
        import kittymux_peek as peek

        def mutate_cases():
            return [
                ("missing C helper", lambda m, g: delattr(m["kitty.fast_data_types"], "set_window_render_data")),
                ("missing Boss method", lambda m, g: delattr(m["kitty.boss"].Boss, "_change_font_size")),
                ("extra required arg on Boss._change_font_size", lambda m, g: setattr(m["kitty.boss"].Boss, "_change_font_size", lambda self, sz_map, reason: None)),
                ("renamed kwarg on Tab.new_special_window", lambda m, g: setattr(m["kitty.tabs"].Tab, "new_special_window", lambda self, sw, colors=None: None)),
                ("changed Tab.remove_window args", lambda m, g: setattr(m["kitty.tabs"].Tab, "remove_window", lambda self: None)),
                ("changed SpecialWindow args", lambda m, g: setattr(m["kitty.tabs"], "SpecialWindow", lambda cmd: None)),
                ("changed Boss.handle_tab_bar_mouse args", lambda m, g: setattr(m["kitty.boss"].Boss, "handle_tab_bar_mouse", lambda self, osw, x, y: None)),
                ("missing Mappings.dispatch_possible_special_key", lambda m, g: delattr(m["kitty.boss"].Mappings, "dispatch_possible_special_key")),
                ("missing Options.tab_separator", lambda m, g: delattr(m["kitty.options.types"].Options, "tab_separator")),
                ("missing DrawData.max_tab_title_length", lambda m, g: setattr(m["kitty.tab_bar"], "DrawData", NamedTuple("DrawData", [("sep", str)]))),
                ("reordered WindowGeometry", lambda m, g: setattr(m["kitty.types"], "WindowGeometry", NamedTuple("WindowGeometry", [("x", int), ("y", int)]))),
                ("missing Region.left", lambda m, g: delattr(m["kitty.fast_data_types"].Region, "left")),
                ("missing Screen.restore_scrollback", lambda m, g: delattr(m["kitty.fast_data_types"].Screen, "restore_scrollback")),
                ("missing GLFW callback", lambda m, g: delattr(g, "glfwSetCursorPosCallback")),
            ]

        for label, mutate in mutate_cases():
            mods, glfw = _make_kitty((0, 52, 0))
            mutate(mods, glfw)
            with self.subTest(case=label):
                def body(compat):
                    ok, detail = compat.check()
                    self.assertFalse(ok, f"{label} unexpectedly passed")
                    self.assertTrue(detail, f"{label} returned empty detail")
                    self.assertFalse(above.drawn())
                    self.assertIsNone(self._rail_call())
                    with mock.patch.object(peek, "install") as inst:
                        peek.observe(1, True)
                        inst.assert_not_called()
                self._run_with(mods, glfw, body)

    def test_optional_new_parameter_still_passes(self):
        mods, glfw = _make_kitty((0, 52, 0))
        mods["kitty.boss"].Boss._change_font_size = lambda self, sz_map, reason="user": None
        def body(compat):
            ok, detail = compat.check()
            self.assertTrue(ok, detail)
        self._run_with(mods, glfw, body)

    def test_doctor_reports_fallback_in_one_plain_line(self):
        from kirx_cli import doctor
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "cfg")
            os.makedirs(cfg)
            with open(os.path.join(cfg, "kitty.conf"), "w") as f:
                f.write("include kittymux.conf\ninclude kittymux-keys.conf\ngeninclude kittymux_layout.py\nallow_remote_control socket-only\nlisten_on unix:/run/mykitty\n")
            probe_bad = {"compat": False, "detail": "kitty.boss.Boss._change_font_size changed", "paint": "cairo", "why": "", "encoder": True, "shader": True}
            probe_ok = {"compat": True, "detail": "", "paint": "cairo", "why": "", "encoder": True, "shader": True}
            with (mock.patch.object(doctor, "CFG", cfg),
                  mock.patch.object(doctor, "STATE", d),
                  mock.patch.object(doctor, "_kitty_version", return_value=(0, 52, 0)),
                  mock.patch.object(doctor, "live_checkout", return_value=str(ROOT)),
                  mock.patch("kittymux_switches.enabled", return_value=True),
                  mock.patch.object(doctor.shutil, "which", return_value="/usr/bin/true")):
                for probe, expect in ((probe_bad, True), (probe_ok, False)):
                    buf = io.StringIO()
                    with mock.patch.object(doctor, "_probe_kitty", return_value=probe), redirect_stdout(buf):
                        rc = doctor.quick_check()
                    self.assertEqual(rc, 0)
                    lines = [ln for ln in buf.getvalue().splitlines() if "fell back" in ln]
                    self.assertEqual(len(lines), 1 if expect else 0, buf.getvalue())
                    if expect:
                        self.assertIn("Boss._change_font_size", lines[0])

                report = doctor.Report()
                buf = io.StringIO()
                with mock.patch.object(doctor, "_probe_kitty", return_value=probe_bad), redirect_stdout(buf):
                    doctor._check_requirements(report)
                lines = [ln for ln in buf.getvalue().splitlines() if "fell back" in ln]
                self.assertEqual(len(lines), 1, buf.getvalue())
                self.assertIn("Boss._change_font_size", lines[0])

    @unittest.skipUnless(shutil.which("kitty"), "kitty not installed")
    def test_installed_kitty_matches_when_at_least_0_51_1(self):
        out = subprocess.check_output(["kitty", "--version"], text=True)
        ver = tuple(int(x) for x in out.split()[1].split(".")[:3])
        code = "import json, sys; sys.path.insert(0, sys.argv[1]); import kittymux_kitty as k; print(json.dumps(k.check()))"
        res = json.loads(subprocess.check_output(["kitty", "+runpy", code, str(ROOT / "python")], text=True))
        if ver >= (0, 51, 1):
            self.assertEqual(res, [True, ""])
        else:
            self.assertFalse(res[0])


class IsolatedHooksTests(unittest.TestCase):
    def test_missing_cache_process_data_leaves_letter_off_without_raising(self):
        import kittymux_letter as letter
        mods, _ = _make_kitty((0, 51, 1))
        delattr(mods["kitty.boss"].Boss, "cache_process_data")
        with mock.patch.dict(sys.modules, mods):
            self.assertFalse(letter.install())
            self.assertFalse(letter._S.on)

    def test_missing_start_helper_does_not_hold_shaders_or_spawn_helper(self):
        import kittymux_layout as L
        import kittymux_start as ST
        with tempfile.TemporaryDirectory() as sdir:
            rt = types.SimpleNamespace(shaders=(), helper=None, timer=None)
            fdt = types.ModuleType("kitty.fast_data_types")
            fdt.get_boss = lambda: None
            slang = types.ModuleType("kitty.shaders.slang")
            slang.slangc_version = lambda: "2025.1"
            slang.slangc_version.set_override = lambda v: None
            slang.load_shader_programs = types.SimpleNamespace(recompile_if_needed=lambda: None, custom_shader_errors=[])
            # Development kitty replaced build_custom_shader_pipeline_glsl.
            shaders = types.ModuleType("kitty.shaders")
            shaders.slang = slang
            kitty = types.ModuleType("kitty")
            kitty.__path__ = []
            mods = {"kitty": kitty, "kitty.fast_data_types": fdt, "kitty.shaders": shaders, "kitty.shaders.slang": slang, "_kittymux_start_rt": rt}
            conf = "active_border_color none\ncustom_shaders a.pipeline\n"
            with (mock.patch.dict(sys.modules, mods),
                  mock.patch.object(ST, "_RT", rt),
                  mock.patch.object(ST.subprocess, "Popen") as popen,
                  mock.patch("kittymux_timers.add") as add_timer):
                self.assertFalse(ST.supported())
                self.assertEqual(L.hold_shaders(conf, sdir), conf)
                self.assertEqual(rt.shaders, ())
                rt.shaders = ("a.pipeline",)
                ST.begin()
                popen.assert_not_called()
                add_timer.assert_not_called()

    def test_tab_bar_installs_cards_even_when_letter_hook_raises(self):
        import ast
        src = (ROOT / "python/tab_bar.py").read_text(encoding="utf-8")
        # Extract and run just the hook-installation statements between reload_all() and _SESSION_SOFT_MAX.
        tree = ast.parse(src)
        start = next(i for i, n in enumerate(tree.body) if "_SESSION_SOFT_MAX" in ast.unparse(n))
        reload_idx = next(i for i, n in enumerate(tree.body) if "reload_all" in ast.unparse(n))
        boot_mod = ast.Module(body=tree.body[reload_idx + 1:start], type_ignores=[])
        called = []
        fake_scan = types.SimpleNamespace(restart=lambda: called.append("scan"))
        fake_barsize = types.SimpleNamespace(install=lambda: called.append("barsize"))
        fake_ports = types.SimpleNamespace(install=lambda: called.append("ports"))
        fake_letter = types.SimpleNamespace(install=lambda: (_ for _ in ()).throw(AttributeError("no cache_process_data")))
        fake_cards = types.SimpleNamespace(install=lambda: called.append("cards"))
        ns = {
            "sys": sys,
            "kittymux_scan": fake_scan,
            "kittymux_barsize": fake_barsize,
            "get_options": lambda: types.SimpleNamespace(custom_shaders=("kittymux-pxbar-cards.pipeline",)),
        }
        with mock.patch.dict(sys.modules, {"kittymux_scan": fake_scan, "kittymux_barsize": fake_barsize,
                                           "kittymux_ports": fake_ports, "kittymux_letter": fake_letter,
                                           "kittymux_cards": fake_cards}):
            exec(compile(boot_mod, "tab_bar.py", "exec"), ns)
        self.assertEqual(called, ["scan", "barsize", "ports", "cards"])


if __name__ == "__main__":
    unittest.main()
