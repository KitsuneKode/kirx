import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import kittymux_switches as switches
import kittymux_motion as motion
from kittymux_atlas import CardField as slot


class Motion(unittest.TestCase):
    def test_policy(self):
        with tempfile.TemporaryDirectory() as path:
            self.assertTrue(switches.enabled("motion", path, {}))
            switches.set_switch(path, "motion", False)
            self.assertFalse(switches.enabled("motion", path, {}))
        for name in ("focus", "preview", "row", "land", "open"):
            self.assertFalse(motion.allowed(name, False, False))
            self.assertTrue(motion.allowed(name, True, False))
            self.assertEqual(motion.allowed(name, True, True), name in ("focus", "preview", "row"))

    def test_reversal_and_third_target_keep_current_ink(self):
        a = motion.retarget(None, 1, 2, 10, .120)
        self.assertEqual(motion.sample(a, 10), {1: 1})
        current = motion.sample(a, 10.04)
        self.assertAlmostEqual(current[1], (2/3)**3)
        b = motion.retarget(a, 2, 3, 10.04, .120)
        self.assertEqual(motion.sample(b, 10.04), current)
        c = motion.retarget(b, 3, 1, 10.06, .120)
        self.assertEqual(motion.sample(c, 10.06), motion.sample(b, 10.06))
        self.assertEqual(motion.sample(c, 10.19), {1: 1})
        self.assertIsNone(motion.retarget(c, 1, 1, 11, .120))

    def test_non_pointer_restore_does_not_start_a_pulse(self):
        import kittymux_minimise as minimise
        base = SimpleNamespace(_kirx_min="split")
        group = SimpleNamespace(windows=[base])
        tab = SimpleNamespace(id=1, windows=SimpleNamespace(active_main_group=group),
                              current_layout=None, _kirx_cards=True, tab_manager_ref=Mock(), relayout=Mock())
        with patch.object(minimise, "unzoom"), patch.object(motion, "pulse") as pulse:
            minimise.focus(Mock())(tab)
            self.assertIsNone(base._kirx_min)
            pulse.assert_not_called()

    def test_no_replay_after_keyboard_change(self):
        a = motion.retarget(None, 1, 2, 10, .120)
        b = motion.retarget(a, 3, 1, 10.04, .120)
        self.assertEqual(motion.sample(b, 10.04), {3: 1})

    def test_agent_visibility_quiet_and_origin(self):
        tm = SimpleNamespace(active_tab=None)
        tab = SimpleNamespace(id=3, tab_manager_ref=lambda: tm)
        window = SimpleNamespace(id=7, tabref=lambda: tab, is_visible_in_layout=True)
        pulse = Mock()
        with patch.object(motion, "pulse", pulse):
            for kind in ("permission", "question", "limit", "done"):
                motion.agent(window, kind, "agent", lambda w: None)
            self.assertEqual(pulse.call_count, 4)
            pulse.reset_mock()
            motion.agent(window, "done", "agent", lambda w: "snoozed")
            motion.agent(window, "question", "agent", lambda w: "muted")
            motion.agent(window, "question", "tool", lambda w: None)
            motion.agent(window, "info", "agent", lambda w: None)
            tm.active_tab = tab
            motion.agent(window, "done", "agent", lambda w: None)
            pulse.assert_not_called()

    def rig(self):
        self.now = 10.
        api = SimpleNamespace(monotonic=lambda: self.now, fire_custom_shader_event=Mock(return_value=True))
        for guard in (patch.dict(sys.modules, {"kitty.fast_data_types": api}),
                      patch.object(motion, "enabled", return_value=True)):
            guard.start()
            self.addCleanup(guard.stop)
        self.fire = api.fire_custom_shader_event
        self.tm = SimpleNamespace(active_tab=SimpleNamespace(id=1), os_window_id=1, mark_tab_bar_dirty=Mock())

    def event(self, kind, tab_id=2):
        tab = SimpleNamespace(id=tab_id, tab_manager_ref=lambda: self.tm)
        w = SimpleNamespace(id=tab_id, tabref=lambda: tab, is_visible_in_layout=False)
        motion.agent(w, kind, "agent", lambda w: None)

    def test_each_destination_requests_live_theme_ink(self):
        self.rig()
        for target in (("restore", 9), ("tab", 3), ("land", 3)):
            with self.subTest(target=target):
                motion.pulse(self.tm, target, "land" if target[0] == "land" else "row")
                self.assertEqual(self.tm._kirx_pulse[-1], "fg")
        for event, token in (("question", "accent"), ("permission", "accent"), ("limit", "accent"),
                             ("done", "ok"), ("error", "alert")):
            with self.subTest(event=event):
                self.now += 1
                self.tm._kirx_pulse = None
                self.event(event)
                self.assertEqual((self.tm._kirx_pulse or [None])[-1], token)

    def test_eight_events_share_one_pulse_and_do_not_replay(self):
        self.rig()
        for i in range(8):
            self.event("question", i + 2)
            self.now += .010
        self.fire.assert_called_once_with("kirx-row", 1)
        self.tm.mark_tab_bar_dirty.assert_called_once()
        self.now += .3
        self.event("done")
        self.assertEqual(self.fire.call_count, 2)

    def test_active_tab_even_when_minimised_is_quiet(self):
        self.rig()
        tab = self.tm.active_tab
        tab.tab_manager_ref = lambda: self.tm
        w = SimpleNamespace(tabref=lambda: tab, id=3, is_visible_in_layout=False, _kirx_min=True)
        motion.agent(w, "question", "agent", lambda w: None)
        self.fire.assert_not_called()

    def test_only_prompt_pointer_readers_fade(self):
        self.rig()
        for delay, event in ((.050, "open"), (.101, "cancel"), (.485, "cancel")):
            with self.subTest(delay=delay):
                ticket = self.tm._kirx_opening = (self.tm, 1, self.now)
                self.now += delay
                motion.opened(ticket)
                self.fire.assert_called_with("kirx-" + event, 1)

    def test_clipped_title_waits_then_stops_at_the_end(self):
        import kittymux_slide as slide
        self.assertEqual([slide.offset(ms / 1000, 83) for ms in (0, 599, 600, 850, 1600, 9000)],
                         [0, 0, 0, 10, 40, 83])
        self.assertFalse(motion.allowed("title", True, True))
        self.assertFalse(motion.allowed("title", False, False))

    def test_reader_budget_starts_at_input_including_dispatch(self):
        self.rig()
        origin = SimpleNamespace(tabref=lambda: SimpleNamespace(tab_manager_ref=lambda: self.tm))
        self.tm._kirx_input = self.now - .08
        ticket = motion.prime(origin)
        self.now += .04
        motion.opened(ticket)
        self.fire.assert_called_with("kirx-cancel", 1)
        self.fire.reset_mock()
        self.assertIsNone(motion.prime(origin))
        self.fire.assert_not_called()

    def test_hover_timers_are_finite_and_leave_cancels_stale_ticks(self):
        import kittymux_pxbar as px
        import kittymux_slide as slide
        self.rig()
        boss = SimpleNamespace(mouse_handler=None, os_window_map={1: self.tm})
        fdt = sys.modules["kitty.fast_data_types"]
        fdt.get_boss = lambda: boss
        fdt.remove_timer = Mock()
        state = {"right": 240, "clipped": ((80, 112, (1, 0, "Long", 96, 25)),)}
        with patch.dict(px._S.windows, {1: state}), patch.object(slide, "redraw") as paint, \
                patch.object(slide.timers, "add", side_effect=range(1, 10)) as add, \
                patch.object(motion, "reduced", return_value=True) as reduce, \
                patch.object(switches, "enabled", return_value=True) as enabled:
            slide.point(self.tm, 100, 90)
            reduce.return_value = False
            enabled.return_value = False
            slide.point(self.tm, 100, 90)
            enabled.return_value = True
            slide.point(self.tm, 100, 113)
            slide.point(self.tm, 241, 90)
            add.assert_not_called()
            slide.point(self.tm, 100, 90)
            slide.point(self.tm, 102, 90)
            add.assert_called_once_with("kittymux_slide", "tick", .6, False)
            self.now += .85
            slide.tick(1)
            self.assertEqual(self.tm._kirx_slide.pixels, 10)
            slide.point(self.tm, -1, -1)
            fdt.remove_timer.assert_called_once_with(2)
            self.assertIsNone(self.tm._kirx_slide)
            slide.tick(2)
            self.assertEqual(paint.call_count, 2)
            slide.point(self.tm, 100, 90)
            self.now += 2
            slide.tick(3)
            self.assertEqual(self.tm._kirx_slide.pixels, 25)
            self.assertIsNone(self.tm._kirx_slide.timer)
            self.assertEqual(add.call_count, 3)

    def test_bound_sidebar_reversals_and_atlas(self):
        track = None
        for i in range(500):
            track = motion.retarget(track, ("tab", i), ("tab", i+1), 1 + i*.001, motion.PREVIEW)
            self.assertLessEqual(len(track[2]), 3)
        fields = {}
        panes = [(i,) for i in range(8)]
        hits = [SimpleNamespace(kind="tab", tab_id=i, y0=44+i%4*32, y1=76+i%4*32) for i in range(495, 501)]
        motion.encode(fields.__setitem__, (None, ((), track), None), panes, hits, 800, 1)
        self.assertLess(max(fields), 4*(32-4))
        self.assertEqual((fields[slot.TARGET_TOP], fields[slot.TARGET_BOTTOM]), (44, 76))
        self.assertTrue(all(0 <= n < 4096 for n in fields.values()))

    def test_cancel_on_layout_and_keyboard_focus(self):
        panes = [(1, (0, 0, 25, 25), False), (2, (30, 0, 55, 25), True)]
        shape = tuple((wid, box) for wid, box, active in panes)
        smooth = motion.retarget(None, 1, 2, 1, motion.FOCUS)
        tm = SimpleNamespace(_kirx_tracks={"focus": (shape, smooth)}, active_tab=SimpleNamespace(id=1))
        self.assertIsNotNone(motion.snapshot(tm, (None, None, panes, None))[0])
        self.assertIsNotNone(motion.snapshot(tm, (None, None, panes[::-1], None))[0])
        for changed in ([(w, b, not a) for w, b, a in panes], panes[:-1]):
            tm._kirx_tracks = {"focus": (shape, smooth)}
            self.assertIsNone(motion.snapshot(tm, (None, None, changed, None))[0])
            self.assertIsNone(motion.snapshot(tm, (None, None, panes, None))[0])

    def test_split_and_swap_bounds(self):
        panes = [(12, (8, 10, 600, 400)), (11, (604, 10, 1010, 400))]
        for edge, expected in enumerate(((604,10,807,400), (807,10,1010,400), (604,10,1010,205),
                                         (604,205,1010,400), (604,10,1010,400)), 1):
            fields = {}
            motion.encode_drop(fields.__setitem__, 16 + edge, panes)
            self.assertEqual(tuple(fields[slot.DROP_BOUNDS + i] for i in range(4)), expected)

    def test_simultaneous_tracks_do_not_overwrite_each_other(self):
        writes = {}
        def put(i, value):
            self.assertNotIn(i, writes)
            writes[i] = value

        panes = [(i,) for i in range(8)]
        focus = motion.retarget(None, 1, 2, 5., motion.FOCUS)
        preview = motion.retarget(None, (1, 3), (2, 4), 5., motion.PREVIEW)
        tracks = ((), focus), ((), preview), (1, 5., ("land", 7), 0., "fg")
        self.assertEqual(motion.encode(put, tracks, panes, (), 800, 1), 8)
        self.assertNotIn(slot.PULSE_INK, writes)
        self.assertNotIn(slot.MOTION_FLAGS, writes)
        self.assertNotIn(slot.PILL_HEIGHT, writes)
        self.assertEqual(writes[slot.FOCUS_WEIGHTS+1], 4095)

    def test_pulse_interruption(self):
        start = motion.intensity(.09, 0)
        self.assertGreater(start, 0)
        self.assertAlmostEqual(motion.intensity(0, start), start)
        self.assertEqual(motion.intensity(.045, start), 1)
        self.assertEqual(motion.intensity(.2, start), 0)

    def test_system_preferences_and_off(self):
        animations = Mock()
        animations.get_boolean.return_value = True
        a11y = Mock()
        a11y.get_enum.return_value = 0
        with patch.dict(os.environ, {}, clear=True), patch.object(motion, "desktop", return_value=(animations, a11y)), \
                patch.object(motion, "portal", return_value=False) as portal:
            self.assertFalse(motion.reduced())
            portal.return_value = True
            self.assertTrue(motion.reduced())
            portal.return_value = False
            a11y.get_enum.return_value = 1
            self.assertTrue(motion.reduced())
            a11y.get_enum.return_value = 0
            animations.get_boolean.return_value = False
            self.assertTrue(motion.reduced())
            animations.get_boolean.return_value = True
            os.environ["REDUCE_MOTION"] = "1"
            self.assertTrue(motion.reduced())
