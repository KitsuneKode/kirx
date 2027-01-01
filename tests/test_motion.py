import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import kittymux_switches as switches
import kittymux_motion as motion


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

    def test_no_replay_after_keyboard_change(self):
        a = motion.retarget(None, 1, 2, 10, .120)
        b = motion.retarget(a, 3, 1, 10.04, .120)
        self.assertEqual(motion.sample(b, 10.04), {3: 1})

    def test_agent_visibility_quiet_and_origin(self):
        tm = SimpleNamespace(active_tab=None)
        tab = SimpleNamespace(id=3, tab_manager_ref=lambda: tm)
        window = SimpleNamespace(id=7, tabref=lambda: tab, is_visible_in_layout=True)
        pulse = Mock()
        import unittest.mock as mock
        with mock.patch.object(motion, "pulse", pulse):
            for kind in ("permission", "question", "limit", "done"):
                motion.agent(window, kind, "agent", lambda w: None)
            self.assertEqual(pulse.call_count, 4)
            pulse.reset_mock()
            motion.agent(window, "done", "agent", lambda w: "snoozed")
            motion.agent(window, "question", "agent", lambda w: "muted")
            motion.agent(window, "question", "tool", lambda w: None)
            motion.agent(window, "error", "agent", lambda w: None)
            tm.active_tab = tab
            motion.agent(window, "done", "agent", lambda w: None)
            pulse.assert_not_called()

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
        self.assertEqual((fields[109], fields[110]), (44, 76))
        self.assertTrue(all(0 <= n < 4096 for n in fields.values()))

    def test_cancel_on_layout_and_keyboard_focus(self):
        panes = [(1, (0, 0, 25, 25), False), (2, (30, 0, 55, 25), True)]
        shape = tuple((wid, box) for wid, box, active in panes)
        smooth = motion.retarget(None, 1, 2, 1, motion.FOCUS)
        tm = SimpleNamespace(_kirx_tracks={"focus": (shape, smooth)}, active_tab=SimpleNamespace(id=1))
        self.assertIsNotNone(motion.snapshot(tm, (None, None, panes, None))[0])
        for changed in ([(w, b, not a) for w, b, a in panes], panes[::-1]):
            tm._kirx_tracks = {"focus": (shape, smooth)}
            self.assertIsNone(motion.snapshot(tm, (None, None, changed, None))[0])
            self.assertIsNone(motion.snapshot(tm, (None, None, panes, None))[0])

    def test_pulse_interruption(self):
        start = motion.intensity(.09, 0)
        self.assertGreater(start, 0)
        self.assertAlmostEqual(motion.intensity(0, start), start)
        self.assertEqual(motion.intensity(.045, start), 1)
        self.assertEqual(motion.intensity(.2, start), 0)

    def test_system_preferences_and_off(self):
        from unittest.mock import patch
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
