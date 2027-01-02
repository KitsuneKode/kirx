"""A new window is whole in its first frame (kittymux_start): when built shaders are trusted, and what happens when they are not."""
import importlib.util
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

import kittymux_layout as L  # noqa: E402
import kittymux_start as ST  # noqa: E402

CONF = "active_border_color none\ncustom_shaders a.slang b.slang\nwindow_margin_width 1\n"


class Helper:
    def __init__(self, answers, version="2025.1\n"):
        self.answers = list(answers)
        self.stdout = types.SimpleNamespace(readline=lambda: version, close=lambda: None)

    def poll(self):
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


class StartCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sdir = tmp.name
        self.rt = types.SimpleNamespace(shaders=(), helper=None, timer=None)
        self.boss, self.options, self.log = None, types.SimpleNamespace(custom_shaders=()), []
        fdt = types.ModuleType("kitty.fast_data_types")
        fdt.get_boss = lambda: self.boss
        fdt.get_options = lambda: self.options
        fdt.remove_timer = lambda t: self.log.append(f"timer {t} removed")
        slang = self.slang = types.ModuleType("kitty.shaders.slang")
        slang.build_custom_shader_pipeline_glsl = lambda pipeline: None
        slang.merge_pipelines = lambda pipelines: None
        slang.parse_pipeline = lambda name: None
        slang.slangc_version = lambda: "2025.1"
        slang.slangc_version.set_override = lambda v: self.log.append("version " + v)
        slang.load_shader_programs = types.SimpleNamespace(recompile_if_needed=lambda: self.log.append("shaders on"), custom_shader_errors=[])
        shaders = types.ModuleType("kitty.shaders")
        shaders.slang = slang
        constants = self.constants = types.ModuleType("kitty.constants")
        constants.kitty_exe = lambda: "kitty"
        constants.cache_dir = lambda: os.path.join(self.sdir, "cache")
        constants.slangc = lambda: (os.path.join(self.sdir, "slangc"),)
        constants.str_version = "0.51.1"
        kitty = types.ModuleType("kitty")
        kitty.__path__ = []
        mods = {"kitty": kitty, "kitty.fast_data_types": fdt, "kitty.shaders": shaders, "kitty.shaders.slang": slang,
                "kitty.constants": constants, "_kittymux_start_rt": self.rt}
        for p in (mock.patch.dict(sys.modules, mods), mock.patch.object(ST, "_RT", self.rt),
                  mock.patch.object(ST, "_redraw", lambda: self.log.append("redraw")),
                  mock.patch.dict(os.environ, {"KITTYMUX_STATE": self.sdir}),
                  mock.patch("kittymux_timers.add", lambda *a, **k: 7)):
            p.start()
            self.addCleanup(p.stop)

    def begin(self, helper):
        with mock.patch.object(ST.subprocess, "Popen", return_value=helper) as popen:
            ST.begin()
            ST.begin()                                  # a second caller starts nothing
        return popen


class HoldTests(StartCase):
    def test_a_first_start_gets_its_config_without_the_shaders(self):
        self.assertEqual(L.hold_shaders(CONF, self.sdir), "active_border_color none\nwindow_margin_width 1\n")
        self.assertEqual(self.rt.shaders, ("a.slang", "b.slang"))

    def test_a_reload_takes_the_ordinary_way(self):
        self.boss = object()
        self.assertEqual(L.hold_shaders(CONF, self.sdir), CONF)
        self.assertEqual(self.rt.shaders, ())

    def test_a_reload_before_they_are_on_keeps_them_waiting(self):
        L.hold_shaders(CONF, self.sdir)
        self.boss = object()
        self.assertNotIn("custom_shaders", L.hold_shaders(CONF, self.sdir))

    def test_another_python_reads_the_config_as_it_is(self):
        with mock.patch.dict(sys.modules, {"kitty.fast_data_types": None}):       # `kitten __watch_conf__`
            self.assertEqual(L.hold_shaders(CONF, self.sdir), CONF)


class RememberTests(StartCase):
    def setUp(self):
        super().setUp()
        built = Path(self.sdir, "cache", "shaders", "c")
        self.shader = self.file(Path(self.sdir, "pack", "a.pipeline"))
        self.neighbour = self.file(Path(self.sdir, "pack", "a.slang"))
        self.compiler = self.file(Path(self.sdir, "slangc"))
        self.cached = [self.file(built / n) for n in
                       ("slangc.version", "slangpy.version", "end/inputs.key", "glsl/end.vert.glsl", "glsl/end.frag.glsl", "glsl/end.glsl.json", "end/info.json", "lib/ct.key")]
        self.names = (str(self.shader),)
        self.conf = f"custom_shaders {self.shader}\n"
        ST.remember(self.names, self.sdir)

    def file(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
        return path

    def test_built_shaders_are_in_the_config_from_the_start(self):
        self.assertEqual(L.hold_shaders(self.conf, self.sdir), self.conf)
        self.assertEqual(self.rt.shaders, ())
        self.assertEqual(self.log, ["version 2025.1"])

    def test_anything_they_were_built_from_holds_them_back_when_it_changes(self):
        for path in (self.shader, self.neighbour, self.compiler, *self.cached):
            with self.subTest(path=path.name):
                self.assertTrue(ST.ready(self.names, self.sdir))
                path.write_text(path.read_text() + "x")
                self.assertNotIn("custom_shaders", L.hold_shaders(self.conf, self.sdir))
                ST.remember(self.names, self.sdir)
        self.constants.str_version = "0.52.0"
        self.assertFalse(ST.ready(self.names, self.sdir))

    def test_a_missing_cache_other_shaders_and_a_damaged_note_hold_them_back(self):
        self.assertFalse(ST.ready((str(self.neighbour),), self.sdir))
        self.cached[3].unlink()
        self.assertFalse(ST.ready(self.names, self.sdir))
        self.file(self.cached[3])
        memo = Path(self.sdir, ST.MEMO)
        good = memo.read_text()
        for long in (good[:-1] + " " * 5000 + "}", good + " " * 5000, good + " " * 4096 + "{"):       # far longer than any we write
            memo.write_text(long)
            self.assertFalse(ST.ready(self.names, self.sdir))
        for note in ("", "[]", '{"key": 1}', '{"version": ["x"]}'):
            Path(self.sdir, ST.MEMO).write_text(note)
            self.assertFalse(ST.ready(self.names, self.sdir), note)
        self.assertEqual(self.log, [])

    def test_a_kitty_that_writes_no_shader_info_is_remembered_too(self):           # 0.49.2
        info = next(p for p in self.cached if str(p).endswith("info.json"))
        Path(info).unlink()
        self.assertFalse(ST.ready(self.names, self.sdir))
        ST.remember(self.names, self.sdir)
        self.assertTrue(ST.ready(self.names, self.sdir))

    def test_shaders_that_failed_are_not_remembered(self):
        Path(self.sdir, ST.MEMO).unlink()
        self.slang.load_shader_programs.custom_shader_errors = ["no such shader"]
        ST.remember(self.names, self.sdir)
        self.assertEqual([n for n in os.listdir(self.sdir) if n.startswith(ST.MEMO)], [])


class TickTests(StartCase):
    def test_the_shaders_come_on_after_the_helper_and_then_the_timer_is_gone(self):
        self.rt.shaders = ("a.slang",)
        popen = self.begin(Helper([None, 0]))
        self.assertEqual(popen.call_count, 1)
        self.assertEqual(popen.call_args[0][0][-1], "a.slang")
        ST._tick(7)                                     # the helper is still at work
        self.assertEqual(self.log, [])
        ST._tick(7)
        self.assertEqual(self.log, ["version 2025.1", "shaders on", "redraw", "timer 7 removed"])
        self.assertEqual(self.options.custom_shaders, ("a.slang",))
        self.assertEqual((self.rt.timer, self.rt.shaders, self.rt.helper), (None, (), None))

    def test_a_failed_helper_leaves_the_work_to_kitty(self):
        self.rt.shaders = ("a.slang",)
        self.begin(Helper([1]))
        ST._tick(7)
        self.assertNotIn("version 2025.1", self.log)
        self.assertIn("shaders on", self.log)

    def test_without_held_shaders_there_is_no_timer(self):
        self.begin(None).assert_not_called()
        self.assertIsNone(self.rt.timer)

    def test_a_timer_that_is_not_ours_does_nothing(self):
        self.rt.shaders = ("a.slang",)
        self.begin(Helper([0]))
        ST._tick(8)
        self.assertEqual(self.log, [])

    def test_a_timed_out_helper_is_terminated_and_tracked_for_reaping(self):
        self.rt.shaders = ("a.slang",)
        h = Helper([None, None, None])
        terminated = []
        h.terminate = lambda: terminated.append(1)
        h.wait = lambda *a, **k: self.fail("must not block on kitty's main thread")
        self.begin(h)
        tracked = []
        with mock.patch("kittymux_scan.track_child", side_effect=tracked.append):
            self.rt.ticks = ST.PATIENCE
            ST._tick(7)
        self.assertEqual(terminated, [1])
        self.assertEqual(tracked, [h])
        self.assertIn("shaders on", self.log)


class FirstFrameTests(StartCase):
    def test_give_back_the_compiler_heap_once_after_the_first_frame(self):
        with mock.patch("kittymux_timers.add", return_value=17) as add, mock.patch("ctypes.CDLL") as libc:
            self.rt.shaders = ("a.slang",)
            ST.first_frame()
            add.assert_not_called()
            self.rt.shaders = ()
            ST.first_frame()
            ST.first_frame()
            ST._release(16)
            libc.assert_not_called()
            ST._release(17)
            ST.first_frame()
            ST._release(17)
            add.assert_called_once_with("kittymux_start", "_release", mock.ANY, False)
            libc.return_value.malloc_trim.assert_called_once_with(0)

    def test_cached_shaders_need_no_compiler_and_still_release_once(self):
        with mock.patch.object(L, "_shaders_ready", return_value=True):
            self.assertEqual(L.hold_shaders(CONF, self.sdir), CONF)
        with mock.patch("kittymux_timers.add", return_value=17) as add:
            self.begin(None).assert_not_called()
            add.assert_called_once_with("kittymux_start", "_release", mock.ANY, False)

    def test_no_trim_on_a_system_without_it(self):
        with mock.patch("ctypes.CDLL", return_value=object()):
            ST.first_frame()
            ST._release(7)


class ImportTests(unittest.TestCase):
    def test_drawing_does_not_load_asyncio_and_leaves_the_real_one_usable(self):
        code = "\n".join((
            "import sys; sys.path.insert(0, 'python'); import kittymux_paint",
            "assert not [m for m in sys.modules if m.startswith('asyncio')], 'asyncio was loaded'",
            "import asyncio; from gi import _ossighelper as helper",
            "assert getattr(helper, 'asyncio', asyncio).Task is asyncio.Task",
            "assert asyncio.run(asyncio.sleep(0, 'works')) == 'works'"))
        for name in ("cairo", "gi"):
            if importlib.util.find_spec(name) is None:
                self.skipTest(f"{name} is not installed")
        try:
            import gi
            gi.require_version("PangoCairo", "1.0")
            gi.require_version("Rsvg", "2.0")
        except ValueError as e:
            self.skipTest(str(e))
        subprocess.run([sys.executable, "-c", code], check=True, cwd=Path(__file__).resolve().parents[1],
                       env=os.environ | {"KITTYMUX_PAINTER": "cairo"})


if __name__ == "__main__":
    unittest.main()
