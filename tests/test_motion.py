"""What kittymux_motion.py writes for the shaders, when it writes it, and that it leaves nothing behind. tests/smoke_motion.sh has the pixels."""
import os
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_motion as M  # noqa: E402
import kittymux_pxbar as px  # noqa: E402
import kittymux_switches as switches  # noqa: E402

SIZE = 2560, 1600
EDGE = 20                       # kitty adds the title's height to the number for the top


def single(v):
    return struct.unpack("f", struct.pack("f", v))[0]


def shader(values, added=EDGE, size=SIZE):
    """What `moving` in kittymux-cards.slang reads: kitty divides by the window in single precision, the shader multiplies again."""
    l, t, r, b = values
    w, h = size
    top = single(single(t / h) + single(added / h))
    numbers = [round(single(single(v) * n)) for v, n in ((l / w, w), (b / h, h), (r / w, w), (top, h))]
    first = numbers[0]
    return NS(tag=first >> 20, kind=first >> 16 & 7, number=first >> 12 & 15, start=first & 4095, bottom=numbers[1], right=numbers[2], top=numbers[3])


class Spaces(NS):
    def __iter__(self):
        return iter((self.left, self.top, self.right, self.bottom))


class Geometry(NS):
    def __getitem__(self, i):
        return (self.left, self.top, self.right, self.bottom)[i]


class Motion(unittest.TestCase):
    def setUp(self):
        self.now, self.timers, self.removed, self.dirty, self.written = 100.0, 0, [], 0, {}
        px._S.windows.clear()
        M._RT.windows.clear()
        vars(M._RT).update(timer=None, reduced=False, asked=self.now, job=None)

        def pane(wid, left):
            spaces = Spaces(left=12, top=40, right=9, bottom=7)
            return NS(id=wid, os_window_id=1, tab_id=1, destroyed=False, show_title_bar=False, _kirx_header=(0, 20, 0, 0),
                      progress=NS(state=NS(value=0)), screen=NS(has_scrollbar=lambda hovering: False),
                      geometry=Geometry(left=left, top=40, right=left + 400, bottom=700, spaces=spaces, compensatory=(0, 0, 0, 0)),
                      tabref=lambda: self.tab)

        self.panes = {i: pane(i, 300 + 500 * i) for i in range(1, 9)}
        self.tm = NS(os_window_id=1, active_window=self.panes[1], _kirx_owner=object())
        self.tab = NS(id=5, tab_manager_ref=lambda: self.tm)
        px._S.windows[1] = {"cards": {i: ((w.geometry.left, 0, w.geometry.left + 400, 700), None, ()) for i, w in self.panes.items()},
                            "hits": [NS(kind="tab", tab_id=5, x0=0, x1=300, y0=120, y1=160)], "right": 300,
                            "rows": {}, "sig": [(), NS(bg=0x0D1117, accent=0x4C9DF3, ok=0x3FB950, alert=0xF85149), 300, 1600, 1.25]}

        def write(osw, tab, wid, screen, *numbers):
            self.written[wid] = numbers[4:8]

        api = NS(monotonic=lambda: self.now, set_window_render_data=write, wakeup_main_loop=lambda: None,
                 mark_os_window_dirty=lambda osw: setattr(self, "dirty", self.dirty + 1), remove_timer=self.removed.append,
                 get_boss=lambda: NS(os_window_map={1: self.tm} if self.tm else {}))
        timers = NS(add=self.timer)
        cards = NS(frame=lambda osw: ((300, 0, *SIZE), 1.25, (9, 18)), card=lambda r, b, s: r, outer_box=lambda g: (g.left, g.top, g.right, g.bottom))
        for guard in (patch.dict(sys.modules, {"kitty": NS(), "kitty.fast_data_types": api, "kittymux_timers": timers, "kittymux_cards": cards}),
                      patch.object(switches, "enabled", lambda name: self.on), patch.dict(os.environ, {"REDUCE_MOTION": "0"})):
            guard.start()
            self.addCleanup(guard.stop)
        self.on = True

    def timer(self, module, name, interval):
        self.timers += 1
        return self.timers

    def run_out(self, most=200):
        """The timer until it is gone: the number of frames it asked for."""
        n = self.dirty
        for _ in range(most):
            if M._RT.timer is None:
                return self.dirty - n
            self.now += M.TICK
            M.tick(M._RT.timer)
        self.fail("the timer never ends")

    def click(self, wid):
        before = self.tm.active_window.id
        self.tm.active_window = self.panes[wid]
        M.focused(self.tm, before)

    def at(self, wid):
        return shader(self.written[wid])

    def rest(self):
        self.assertIsNone(M._RT.timer)
        self.assertEqual(len(self.removed), self.timers, "a timer was left")
        for wid, numbers in self.written.items():
            self.assertEqual(numbers, tuple(self.panes[wid].geometry.spaces), f"pane {wid} did not get its own numbers back")

    # what the shader reads
    def test_every_number_survives_the_way_to_the_shader(self):
        w = self.panes[1]
        for size in (SIZE, (1501, 907), (980, 610), (3840, 2160), (4095, 4095)):
            for bits in (0, 1, 0x2AAAA, 0x55555, (1 << 19) - 1):
                track = NS(kind=M.LIGHT, start=3.9995, number=15, words=(bits, bits << 1 | 1, bits << 1))
                got = shader(M.spaces(w, track), size=size)
                self.assertEqual((got.tag, got.kind, got.number, got.start), (1, M.LIGHT, 15, 4095))
                self.assertEqual((got.top & ~(1 << 19), got.right, got.bottom), (bits, bits << 1 | 1, bits << 1), size)

    def test_the_plate_keeps_every_pixel(self):
        rect = 1333, 7, 2557, 1595
        top, right, bottom = M.rect_words(rect, .6)
        self.assertEqual((right & 4095, bottom & 4095, right >> 12 << 4 | bottom >> 12 & 15, top), rect)
        self.assertEqual(bottom >> 16, 9)

    def test_no_kind_looks_like_a_card_or_a_preview(self):
        for kind in M.LASTS:
            self.assertGreaterEqual(M.word(kind, 0) / 4096, 16)     # a card says 1 to 2 windows, a preview 2 to 4 (kittymux_above.py)

    def test_the_shaders_and_python_agree(self):
        cards = (ROOT / "assets/shaders/kittymux-cards.slang").read_text()
        bar = (ROOT / "assets/shaders/kittymux-pxbar.slang").read_text()
        for name in ("FOCUS", "OPEN", "LAND", "BAR", "DROP", "HOVER", "LIGHT"):
            said = f"{name} = {getattr(M, name)}"
            self.assertIn(said, cards)
            if name not in ("FOCUS", "OPEN"):
                self.assertIn(said, bar)
        self.assertIn(f"left(v.age, {M.LASTS[M.FOCUS]:g})", cards)
        self.assertIn(f"left(since(d, w & 4095), {M.LASTS[M.LAND]:g})", bar)
        self.assertIn(f"left(age, {M.LASTS[M.BAR]:g})", bar)
        self.assertIn(f"left(age, {M.LASTS[M.HOVER]:g})", bar)
        self.assertEqual(M.LASTS[M.OPEN], .14)                     # 0.1 and up to 0.04 later at the far corner
        self.assertIn("left(v.age - 0.04 * away, 0.1)", cards)
        for text in cards, bar:
            self.assertIn("age - 0.029, 0.155", text)               # LIGHT: 0.184 together

    # focus
    def test_a_click_starts_at_the_old_pane_and_leaves_nothing(self):
        self.click(2)
        got = self.at(2)
        self.assertEqual((got.kind, got.start, got.right, got.bottom), (M.FOCUS, M.stamp(100.0), 31, 0))
        frames = self.run_out()
        self.assertTrue(20 <= frames <= 26, frames)
        self.rest()

    def test_interrupted_it_goes_on_from_where_the_lines_are(self):
        self.click(2)
        self.now += .040
        k = M.ease(.040, .120)
        self.click(6)
        got = self.at(6)
        self.assertEqual(got.right & 31, round(31 * k))               # pane 1 still goes out
        self.assertEqual(got.right >> 5 & 31, round(31 * (1 - k)))    # pane 2 had come up that far
        self.assertEqual(self.written[2], tuple(self.panes[2].geometry.spaces))
        self.now += .020
        self.click(2)                                                 # and back again
        k2 = M.ease(.020, .120)
        got = self.at(2)
        self.assertEqual(got.right >> 5 & 31, round(31 * k2 * (1 - k)))
        self.assertEqual(got.bottom >> 5 & 31, round(31 * (1 - k2)))  # pane 6 is the second of the other four
        self.run_out()
        self.rest()

    def test_a_key_in_between_does_not_replay(self):
        self.click(2)
        self.tm.active_window = self.panes[3]                         # a key: nothing tells us
        self.now += .03
        self.click(4)
        self.assertEqual(self.at(4).right, 31 << 10)
        self.run_out()
        self.rest()

    def test_500_reversals_grow_nothing(self):
        for i in range(500):
            self.click(2 - i % 2)
            self.now += .004
            M.tick(M._RT.timer)
        self.assertLessEqual(len(M._RT.windows[1].track.lit), 2)
        self.assertEqual(self.timers, 1)
        self.run_out()
        self.rest()

    def test_nothing_without_cards_with_the_switch_off_or_with_a_progress_bar(self):
        self.on = False
        self.click(2)
        self.on = True
        del self.tm._kirx_owner
        self.click(3)
        self.tm._kirx_owner = object()
        self.panes[4].progress.state.value = 1
        self.click(4)
        self.panes[5].screen.has_scrollbar = lambda hovering: True
        self.click(5)
        self.rest()
        self.assertEqual(self.timers, 0)
        self.assertEqual(self.written, {})

    def test_a_card_or_a_preview_owns_the_numbers(self):
        self.panes[2]._kirx_above = True
        self.click(2)
        self.assertNotIn(2, self.written)
        with patch.dict(sys.modules, {"_kittymux_peek_rt": NS(windows={1: NS(layer=object())})}):
            self.click(3)
        self.assertNotIn(3, self.written)
        self.assertIsNone(M._RT.timer)

    def test_a_layout_in_the_middle_does_not_end_it(self):
        self.click(2)
        mine = self.written[2]
        self.written[2] = tuple(self.panes[2].geometry.spaces)        # kitty's own set_geometry
        M.again(self.panes[2])
        self.assertEqual(self.written[2], mine)
        M.again(self.panes[1])
        self.assertEqual(self.written.get(1), None)
        self.run_out()
        self.rest()

    def test_a_closed_window_is_forgotten(self):
        self.click(2)
        self.tm = None
        M.tick(M._RT.timer)
        self.assertEqual(M._RT.windows, {})
        self.assertIsNone(M._RT.timer)

    # the plate
    def test_the_plate_glides_and_then_waits_for_free(self):
        self.assertTrue(M.dropping(self.tm, 2, 1))
        self.assertEqual(self.at(1).bottom >> 16, 0)                  # it comes up from nothing, in its place
        self.assertEqual(self.at(1).right & 4095, 1300)
        self.run_out()
        self.assertEqual(self.at(1).bottom >> 16, 15)
        self.assertEqual(len(self.removed), 1, "a held plate needs no timer")
        self.assertTrue(M.dropping(self.tm, 2, 2))
        self.now += .03
        M.tick(M._RT.timer)
        self.assertTrue(1300 < self.at(1).right & 4095 < 1500)
        part = self.at(1).right & 4095
        self.assertTrue(M.dropping(self.tm, 2, 1))                    # back, in the middle
        self.assertAlmostEqual(self.at(1).right & 4095, part, delta=1)
        self.run_out()
        M.dropping(self.tm, 0, 0)                                    # away from every pane: it goes out where it is
        self.assertEqual(self.at(1).right & 4095, 1300)
        self.run_out()
        self.rest()

    def test_the_plate_is_there_without_motion_and_does_not_travel_when_reduced(self):
        with patch.dict(os.environ, {"REDUCE_MOTION": "1"}):
            M.dropping(self.tm, 2, 1)
            self.run_out()
            M.dropping(self.tm, 2, 2)
            self.assertEqual(self.at(1).right & 4095, 1500)
            M.dropping(self.tm, 0, 0)
            self.run_out()
        self.on = False
        self.assertTrue(M.dropping(self.tm, 3, 6))
        self.assertEqual((self.at(1).right & 4095, self.at(1).bottom >> 16), (1800, 15))
        M.dropping(self.tm, 0, 0)
        self.run_out()
        self.rest()

    def test_landing(self):
        M.settle(self.tm)
        got = self.at(1)
        self.assertEqual((got.kind, got.right & 4095, got.bottom & 4095, got.top & 4095), (M.LAND, 800, 40, 700))
        self.run_out()
        self.rest()

    # the sidebar
    def test_the_row_under_the_pointer_waits_for_nothing(self):
        a, b = (NS(kind="tab", tab_id=i, y0=40 * i, y1=40 * i + 40) for i in (3, 4))
        M.hover(1, a)
        self.assertEqual(self.timers, 0, "the shader lights it by itself: nothing may start, or it would come up slowly")
        M.hover(1, b)
        got = self.at(1)                                             # what moves is the surface of the row it left
        self.assertEqual((got.kind, got.right & 4095, got.right >> 16, got.bottom & 4095, got.top & 0x7FFFF), (M.HOVER, 120, M.LEFT, 160, 0x7FFFF))
        self.now += .02
        M.hover(1, a)
        self.assertEqual((self.at(1).right & 4095, self.at(1).bottom & 4095), (160, 200))
        M.hover(1, a)                                                # the same row: nothing starts again
        self.assertEqual(self.timers, 1)
        M.hover(1, None)
        M.hover(1, a)                                                # back while it is going out: it is there again at once
        self.assertEqual(self.written[1], tuple(self.panes[1].geometry.spaces))
        M.hover(1, None)
        self.assertLessEqual(self.run_out() * M.TICK, .1)
        self.rest()

    def test_a_key_ends_what_moves_but_not_a_pane_in_the_hand(self):
        M.typed(1)
        M.resized(self.tm)
        M.published(self.tm)
        M._RT.windows[1].light = 5, 1, "waiting", "accent", self.now
        M.typed(1)
        self.assertIsNone(M._RT.windows[1].track)
        self.assertIsNone(M._RT.windows[1].light)
        M.dropping(self.tm, 2, 1)
        M.typed(1)
        self.assertEqual(M._RT.windows[1].track.kind, M.DROP)

    def test_the_sidebar_comes_up_with_its_picture(self):
        M.published(self.tm)
        M.resized(self.tm)
        self.assertIsNone(M._RT.timer)
        M.published(self.tm)
        self.assertEqual(self.at(1).kind, M.BAR)
        self.run_out()
        M.published(self.tm)
        self.rest()

    # agents
    def picture(self, **state):
        """A new picture of the sidebar, whose row for the tab shows this."""
        px._S.windows[1]["rows"] = {5: NS(**{"state": "", "muted": False, **state})}
        M.published(self.tm)

    def test_the_light_comes_in_the_picture_with_its_mark(self):
        self.picture(state="working")
        for kind, quiet in (("info", None), ("done", "muted")):
            M.news(self.panes[2], kind, quiet)
            self.picture(state="done")
        self.assertEqual(self.timers, 0)
        M.news(self.panes[2], "error", None)
        self.assertEqual(self.timers, 0, "no mark yet, so no light")
        self.picture(state="working")
        self.assertEqual(self.timers, 0)
        self.picture(state="error")
        got = self.at(1)
        self.assertEqual((got.kind, got.right & 4095, got.right >> 12 & 15, got.bottom & 4095, got.bottom >> 12), (M.LIGHT, 120, 2, 160, 8))
        self.assertEqual((got.top >> 13 & 63, got.right >> 16), (0xF8 >> 2, M.PEAK))
        self.run_out()
        M.news(self.panes[2], "error", None)                         # told again, with the mark still there
        self.assertIsNone(M._RT.timer)
        self.picture(state="working")
        self.picture(state="error")
        self.assertIsNone(M._RT.timer, "a mark alone is no news")
        M.news(self.panes[2], "error", None)                         # the mark was there first (a busy inbox)
        self.assertEqual(self.at(1).kind, M.LIGHT)
        self.run_out()
        self.rest()

    def test_no_light_without_a_mark(self):
        self.picture(state="waiting")
        M.news(self.panes[2], "done", None)                          # another pane of this tab asks: the row says that, not this
        self.picture(state="waiting", muted=True)
        M.news(self.panes[3], "question", None)
        self.assertEqual(self.timers, 0)
        self.now += M.MARK_S + 1
        self.picture(state="done")                                   # too late to be news
        self.assertEqual(self.timers, 0)
        px._S.windows[1]["hits"] = []                                # scrolled away, or folded
        M.news(self.panes[2], "done", None)
        self.assertEqual(self.timers, 0)

    def test_in_a_burst_the_first_one_shines(self):
        M.news(self.panes[2], "error", None)
        M.news(self.panes[3], "error", None)
        self.picture(state="error")
        self.assertEqual(self.at(1).right >> 12 & 15, 2)
        self.run_out()
        self.rest()

    def test_a_pale_theme_gets_less_light(self):
        px._S.windows[1]["sig"][1].bg = 0xFFFFFF
        M.news(self.panes[2], "done", None)
        self.picture(state="done")
        self.assertEqual(self.at(1).right >> 16, M.PEAK_PALE)

    def test_news_waits_for_what_moves(self):
        self.click(2)
        M.news(self.panes[3], "question", None)
        self.picture(state="waiting")
        self.assertEqual(self.at(2).kind, M.FOCUS)
        while self.at(2).kind == M.FOCUS:
            self.now += M.TICK
            M.tick(M._RT.timer)
            if self.now > 101:
                self.fail("the light never came")
        self.assertEqual(self.at(2).kind, M.LIGHT)
        self.run_out()
        self.rest()

    # the desktop's answer
    def test_reduced_motion(self):
        self.assertTrue(M.says_reduced("({'org.freedesktop.appearance': {'reduced-motion': <uint32 1>}},)"))
        self.assertTrue(M.says_reduced("({'org.gnome.desktop.interface': {'enable-animations': <false>}},)"))
        self.assertFalse(M.says_reduced("({'org.freedesktop.appearance': {'reduced-motion': <uint32 0>, 'contrast': <uint32 1>}},)"))
        with patch.dict(os.environ, {"REDUCE_MOTION": "1"}):
            self.assertTrue(M.reduced())
        self.assertFalse(M.reduced())
        answer = NS(poll=lambda: None)
        with patch.dict(os.environ, {"REDUCE_MOTION": "", "DBUS_SESSION_BUS_ADDRESS": ""}):
            vars(M._RT).update(reduced=None, asked=self.now, job=answer)
            self.assertTrue(M.reduced(), "until the desktop has answered nothing travels")
            vars(M._RT).update(job=None, asked=None)
            self.assertFalse(M.reduced())

    def test_switch(self):
        with tempfile.TemporaryDirectory() as path:
            self.assertTrue(switches.resolve("motion", path, {})[0])
            switches.set_switch(path, "motion", False)
            self.assertFalse(switches.resolve("motion", path, {})[0])


if __name__ == "__main__":
    unittest.main()
