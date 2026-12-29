"""What waits until kitty's window is open (kittymux_start) and what the geninclude leaves for it (kittymux_layout.hold_shaders)."""
import sys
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
        self.rt = types.SimpleNamespace(shaders=(), helper=None, timer=None, pictures=False)
        self.boss, self.options, self.log = None, types.SimpleNamespace(custom_shaders=()), []
        fdt = types.ModuleType("kitty.fast_data_types")
        fdt.get_boss = lambda: self.boss
        fdt.get_options = lambda: self.options
        fdt.remove_timer = lambda t: self.log.append(f"timer {t} removed")
        slang = types.ModuleType("kitty.shaders.slang")
        slang.slangc_version = types.SimpleNamespace(set_override=lambda v: self.log.append("version " + v))
        slang.load_shader_programs = types.SimpleNamespace(recompile_if_needed=lambda: self.log.append("shaders on"))
        shaders = types.ModuleType("kitty.shaders")
        shaders.slang = slang
        constants = types.ModuleType("kitty.constants")
        constants.kitty_exe = lambda: "kitty"
        kitty = types.ModuleType("kitty")
        kitty.__path__ = []
        mods = {"kitty": kitty, "kitty.fast_data_types": fdt, "kitty.shaders": shaders, "kitty.shaders.slang": slang,
                "kitty.constants": constants, "_kittymux_start_rt": self.rt}
        for p in (mock.patch.dict(sys.modules, mods), mock.patch.object(ST, "_RT", self.rt),
                  mock.patch.object(ST, "_redraw", lambda: self.log.append("redraw")),
                  mock.patch.object(ST.kittymux_timers, "add", lambda *a, **k: 7)):
            p.start()
            self.addCleanup(p.stop)

    def begin(self, helper):
        with mock.patch.object(ST.subprocess, "Popen", return_value=helper) as popen:
            ST.begin()
            ST.begin()                                  # a second caller starts nothing
        return popen


class HoldTests(StartCase):
    def test_a_starting_kitty_gets_its_config_without_the_shaders(self):
        self.assertEqual(L.hold_shaders(CONF), "active_border_color none\nwindow_margin_width 1\n")
        self.assertEqual(self.rt.shaders, ("a.slang", "b.slang"))

    def test_a_reload_takes_the_ordinary_way(self):
        self.boss = object()
        self.assertEqual(L.hold_shaders(CONF), CONF)
        self.assertEqual(self.rt.shaders, ())

    def test_a_reload_before_they_are_on_keeps_them_waiting(self):
        L.hold_shaders(CONF)
        self.boss = object()
        self.assertNotIn("custom_shaders", L.hold_shaders(CONF))

    def test_another_python_reads_the_config_as_it_is(self):
        with mock.patch.dict(sys.modules, {"kitty.fast_data_types": None}):       # `kitten __watch_conf__`
            self.assertEqual(L.hold_shaders(CONF), CONF)


class TickTests(StartCase):
    def test_the_sidebar_comes_first_then_the_shaders_and_then_the_timer_is_gone(self):
        self.rt.shaders = ("a.slang",)
        popen = self.begin(Helper([None, 0]))
        self.assertEqual(popen.call_count, 1)
        self.assertEqual(popen.call_args[0][0][-1], "a.slang")
        self.assertFalse(ST.pictures_ready())
        ST._tick(7)
        self.assertTrue(ST.pictures_ready())
        self.assertEqual(self.log, ["redraw"])
        ST._tick(7)                                     # the helper is still at work
        self.assertEqual(self.log, ["redraw"])
        ST._tick(7)
        self.assertEqual(self.log[1:], ["version 2025.1", "shaders on", "redraw", "timer 7 removed"])
        self.assertEqual(self.options.custom_shaders, ("a.slang",))
        self.assertEqual((self.rt.timer, self.rt.shaders, self.rt.helper), (None, (), None))

    def test_a_failed_helper_leaves_the_work_to_kitty(self):
        self.rt.shaders = ("a.slang",)
        self.begin(Helper([1]))
        ST._tick(7)
        ST._tick(7)
        self.assertNotIn("version 2025.1", self.log)
        self.assertIn("shaders on", self.log)

    def test_without_shaders_only_the_first_picture_waits(self):
        popen = self.begin(None)
        popen.assert_not_called()
        ST._tick(7)
        ST._tick(7)
        self.assertEqual(self.log, ["redraw", "timer 7 removed"])

    def test_a_timer_that_is_not_ours_does_nothing(self):
        self.begin(None)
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
            ST._tick(7)
            self.rt.ticks = ST.PATIENCE
            ST._tick(7)
        self.assertEqual(terminated, [1])
        self.assertEqual(tracked, [h])
        self.assertIn("shaders on", self.log)


if __name__ == "__main__":
    unittest.main()
