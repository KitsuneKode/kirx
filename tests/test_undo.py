"""Undo close without kitty: what is kept and what is not, the list other programs read, the row in the bar."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_palette as P  # noqa: E402
import kittymux_undo as U  # noqa: E402


CHANGED = U._changed


class Window:
    def __init__(self, wid, tab=None, **more):
        self.id, self.tab, self.title, self.user_vars, self.overlay_parent = wid, tab, f"pane {wid}", {}, None
        self.actions_on_removal = []
        vars(self).update(more)

    def tabref(self):
        return self.tab


class Group(list):
    """kitty's WindowGroup: a dock lies beside the tab's groups, in its owner or in the tab."""

    def __init__(self, windows, dock=None):
        super().__init__(windows)
        self.dock, self.docks = dock, []


class Tab(list):
    def __init__(self, tm, *windows):
        super().__init__(windows)
        self.tm, self.name, self.title = tm, "", "api\x07server"
        self.windows = types.SimpleNamespace(groups=[Group([w]) for w in windows], tab_docks=[])
        self.windows.group_for_window = lambda w: next(
            (g for g in [*self.windows.groups, *self.windows.tab_docks, *(d for g in self.windows.groups for d in g.docks)] if w in g), None)
        for w in windows:
            w.tab = self

    def tab_manager_ref(self):
        return self.tm


class Boss:
    def __init__(self, *tms):
        self.os_window_map, self.closed, self.active_window = {tm.os_window_id: tm for tm in tms}, [], None
        self.active_tab_manager = tms[0]

    def mark_window_for_close(self, w):
        if not U.took(self, w):
            self.closed.append(w.id)

    def close_tab_no_confirm(self, tab):
        self.closed += [w.id for w in tab]


def manager(osw=1):
    return types.SimpleNamespace(os_window_id=osw, tabs=[])


class Keeping(unittest.TestCase):
    def setUp(self):
        import kittymux_scan
        self.journal = self.enterContext(patch.dict(vars(kittymux_scan._RT), {"journal": {"recs": {}, "keys": {}}}))["journal"]
        self.rt = types.SimpleNamespace(kept=[], timer=None, number=0, asked=False)
        self.stay, self.changed = 30, 0
        self.hidden = []
        for name, value in (("_RT", self.rt), ("seconds", lambda: self.stay), ("_changed", lambda boss: None), ("_agent", lambda windows: False),
                            ("_hide_tab", lambda tm, e: (self.hidden.append(e.tab), tm.tabs.remove(e.tab), setattr(e, "windows", tuple(e.tab)))),
                            ("_hide_pane", lambda e, w: (self.hidden.append(w), setattr(e, "windows", (w,))))):
            self.enterContext(patch.object(U, name, value))
        self.tm = manager()
        self.a, self.b = Tab(self.tm, Window(1), Window(2)), Tab(self.tm, Window(3))
        self.tm.tabs += [self.a, self.b]
        self.boss = Boss(self.tm)

    def test_expired_before_the_timer_fires_cannot_return(self):
        U.close_tab(self.boss, self.b)
        entry, = U.kept()
        entry.until = time.monotonic() - 1
        with patch.object(U, "_show_tab") as show:
            self.assertFalse(U.undo(self.boss, entry.number))
            show.assert_not_called()

    def test_one_pane_of_a_closed_tab_can_end_and_the_rest_come_back(self):
        for w, pid in zip((*self.a, *self.b), (21, 22, 23)):
            w.as_dict = lambda w=w, pid=pid: dict(id=w.id, pid=pid, cwd="/srv", user_vars={}, foreground_processes=[], env={"HOME": "/srv"}, title="x")
        self.tm.tabs.append(Tab(self.tm, Window(9)))
        U.close_tab(self.boss, self.a)
        self.assertEqual(U.panes(), [dict(id=i, pid=i + 20, cwd="/srv", user_vars={}, foreground_processes=[], closed="tab") for i in (1, 2)])
        with patch("kittymux_closerule.ideas", lambda w: w.id == 1):
            self.assertEqual([p["id"] for p in U.panes()], [2], "Ideas loses nothing when it ends")
        self.assertFalse(U.end(self.boss, 1, 99), "another program has that pane's place")
        self.assertFalse(U.end(self.boss, 3, 23), "an open pane is not ours to end")
        self.assertEqual(self.boss.closed, [])
        self.assertTrue(U.end(self.boss, 1, 21))
        self.assertEqual((self.boss.closed, len(U.kept())), ([1], 1))
        entry, = U.kept()
        with patch.object(U, "_show_tab") as show:
            self.assertFalse(U.undo(self.boss), "kitty has not let go of the pane that ends: it would come back and close again")
            show.assert_not_called()
        self.assertEqual(U.kept(), [entry])
        entry.windows = entry.windows[1:]                       # kitty let go of it
        with patch.object(U, "_show_tab") as show:
            self.assertTrue(U.undo(self.boss), "the other pane can come back")
            show.assert_called_once()
        U._RT.kept.append(entry)
        self.assertTrue(U.end(self.boss, 2, 22))
        self.assertEqual((self.boss.closed, U.kept()), ([1, 2], []))

    def test_cli_needs_confirmation_for_this_specific_undo(self):
        from kirx_cli import undo
        with patch.object(undo, "kept", return_value=[]), patch.object(undo, "_run", return_value=(0, "")):
            self.assertFalse(undo.bring_back("unix:/test", 7))

    def test_hidden_pane_is_not_a_focus_target_or_an_alert_source(self):
        import kittymux_focushist as focus
        import kittymux_scan as scan
        w = self.b[0]
        self.boss.window_id_map = {w.id: w}
        with patch.object(scan._RT, "unread", {str(w.id)}, create=True), patch.object(scan, "_ack_window") as ack, patch.object(scan, "scan_window", return_value=False) as probe:
            U.close_tab(self.boss, self.b)
            scan.poke(w)
            probe.assert_not_called()
            self.assertFalse(focus._alive(self.boss)(w.id))
            self.assertTrue(scan._on_agent_notification(types.SimpleNamespace(channel_id=w.id)))
            ack.assert_called_once_with(str(w.id), auto=True)
            with patch.object(U, "_show_tab"):
                self.assertTrue(U.undo(self.boss))
                self.assertTrue(focus._alive(self.boss)(w.id))

    def test_a_hidden_limit_is_not_published_or_lost(self):
        import kittymux_scan as scan
        verdicts = {"3": {"state": "limited", "reset_at": 500}, "2": {"state": "working"}}
        with tempfile.TemporaryDirectory() as folder, patch.object(scan, "state_dir", return_value=folder), \
                patch.object(scan._RT, "verdicts", verdicts), patch.object(scan, "_ack_window"), \
                patch.object(scan._RT, "last_sig", ""), patch.object(scan._RT, "last_write", 0):
            U.close_tab(self.boss, self.b)
            scan._flush(100, force=True)
            self.assertEqual(set(json.loads(Path(scan.scan_path()).read_text())), {"2"})
            with patch.object(U, "_show_tab"):
                self.assertTrue(U.undo(self.boss))
            scan._flush(101, force=True)
            self.assertEqual(json.loads(Path(scan.scan_path()).read_text())["3"]["reset_at"], 500)

    def test_a_tab_and_a_pane_are_kept(self):
        U.close_pane(self.boss, self.a[1])
        U.close_tab(self.boss, self.b)
        self.assertEqual([(e.what, e.name) for e in U.kept()], [("tab", "apiserver"), ("pane", "pane 2")])
        self.assertEqual((self.boss.closed, U.windows(), U.row(1), U.row(2)), ([], {"2", "3"}, "apiserver", ""))

    def test_the_only_pane_takes_its_tab_with_it(self):
        U.close_pane(self.boss, self.b[0])
        self.assertEqual((U.kept()[0].what, self.tm.tabs), ("tab", [self.a]))

    def test_what_is_closed_the_ordinary_way(self):
        last = manager(2)
        last.tabs.append(Tab(last, Window(9)))
        rex = Window(5)
        rex.user_vars = {"kittymux_rex_session": "s", "kittymux_rex_block": "b"}
        over = Window(6, overlay_parent=self.a[0])
        for w in (rex, over):
            w.tab = self.a
        for w in (last.tabs[0][0], rex, over):
            U.close_pane(self.boss, w)
        self.stay = 0
        U.close_tab(self.boss, self.b)
        self.assertEqual((self.boss.closed, self.rt.kept), ([9, 5, 6, 3], []), "the last tab, a Rex view, an overlay, and anything with the setting off")

    def test_a_view_of_another_machine_comes_back_as_it_was(self):
        """It only shows a program there. Its server has no undo for us: nothing was closed on it."""
        import kittymux_ask as A
        for n, server in enumerate(("ssh://studio", "http://127.0.0.1:8010", "unix:///demo/socket", "/demo/socket", "")):
            with self.subTest(server=server):
                pane = Window(50 + n)
                pane.user_vars = {"kittymux_rex_session": "s", "kittymux_rex_block": "b", "kittymux_rex_server": server}
                self.tm.tabs.append(Tab(self.tm, pane))
                self.assertEqual(A.deadline(self.boss, [self.tm.tabs[-1]]), "", "nothing ends")
                U.close_tab(self.boss, self.tm.tabs[-1])
                self.assertEqual((pane.id in self.boss.closed, str(pane.id) in U.windows()), (n > 1, n < 2))

    def test_what_rex_named_by_a_number_is_called_by_what_runs_there(self):
        import kittymux_scan as scan
        for wid, agent, name in ((60, "", "shell"), (61, "claude", "Claude")):
            pane = Window(wid)
            pane.user_vars = {"kittymux_rex_session": "s", "kittymux_rex_block": "b", "kittymux_rex_server": "ssh://studio"}
            tab = Tab(self.tm, pane)
            tab.title = "Window 0a1b2c3d"
            self.tm.tabs.append(tab)
            with patch.object(scan._RT, "verdicts", {str(wid): {"agent": agent}}):
                U.close_tab(self.boss, tab)
            self.assertEqual(U.kept()[0].name, name)

    def dock(self, tab, owner, wid):
        w = Window(wid, tab)
        tab.append(w)
        (owner.docks if owner else tab.windows.tab_docks).append(Group([w], "bottom"))
        return w

    def test_a_dock_closes_alone_and_a_pane_with_docks_the_ordinary_way(self):
        import kittymux_ask as ask
        on_tab = self.dock(self.b, None, 30)
        on_pane = self.dock(self.b, self.b.windows.groups[0], 31)
        for w in (on_tab, on_pane):                          # beside the tab's only pane
            self.assertEqual(ask.deadline(self.boss, pane=w), "")
            U.close_pane(self.boss, w)
        self.dock(self.a, self.a.windows.groups[0], 32)
        self.assertEqual(ask.deadline(self.boss, pane=self.a[0]), "")
        U.close_pane(self.boss, self.a[0])
        self.assertEqual((self.boss.closed, self.rt.kept, self.hidden), ([30, 31, 1], [], []))
        self.assertIn("30 seconds", ask.deadline(self.boss, pane=self.b[0]))
        U.close_pane(self.boss, self.b[0])                   # the only pane: its tab goes, docks and all
        self.assertEqual([w.id for w in U.kept()[0].windows], [3, 30, 31])

    def test_what_it_is_sorted_by_is_the_close_not_the_end(self):
        self.journal.update(recs={"claude:x": {"open": True}}, keys={"3": "claude:x"})
        U.close_tab(self.boss, self.b)
        entry, = U.kept()
        self.assertEqual((self.b[0]._kirx_closed, self.journal["recs"]["claude:x"]["closed"]), (entry.closed, entry.closed))
        import kittymux_journal as J
        J.close_missing({"claude:x": {**self.journal["recs"]["claude:x"], "kitty_pid": 1}}, 1, set(), entry.closed + 30)
        self.assertEqual(self.journal["recs"]["claude:x"]["closed"], entry.closed)

    def test_the_published_agents_follow_though_no_verdict_changed(self):
        import kittymux_scan as scan
        with tempfile.TemporaryDirectory() as folder, patch.object(scan, "state_dir", return_value=folder), patch.object(scan, "_ack_window"), \
                patch.object(scan, "refresh_bar"), patch.object(U, "_changed", CHANGED), patch.object(U, "_write"), \
                patch.dict(sys.modules, {"kittymux_timers": types.SimpleNamespace(add=lambda *a: None)}), \
                patch.object(scan._RT, "verdicts", {"3": {"state": "working"}}), patch.object(scan._RT, "last_sig", ""), patch.object(scan._RT, "last_write", 0):
            def published():
                return list(json.loads(Path(scan.scan_path()).read_text()))
            scan._flush(time.monotonic())
            self.assertEqual(published(), ["3"])
            U.close_tab(self.boss, self.b)
            self.assertEqual(published(), [])
            with patch.object(U, "_show_tab"):
                self.assertTrue(U.undo(self.boss))
            self.assertEqual(published(), ["3"])

    def test_a_script_ends_it_a_person_may_change_their_mind(self):
        self.boss.mark_window_for_close(self.a[0])                               # `kitty @ close-window`
        self.assertEqual((self.boss.closed, self.rt.kept), ([1], []))
        U._asked(lambda boss: boss.mark_window_for_close(self.a[1]))(self.boss)  # kitty's own action
        self.assertEqual((self.boss.closed, U.kept()[0].what, self.rt.asked), ([1], "pane", False))

    def test_what_cannot_be_hidden_is_closed_and_never_lost(self):
        def broken(tm, entry):
            entry.windows = tuple(entry.tab)
            raise RuntimeError("no")
        with patch.object(U, "_hide_tab", broken), patch.object(U, "_log"):
            U.close_tab(self.boss, self.b)
        self.assertEqual((self.boss.closed, U.kept(), U.windows()), ([3], [], {"3"}))

    def test_the_eleventh_ends_the_oldest(self):
        for n in range(100, 111):
            self.tm.tabs.append(Tab(self.tm, Window(n)))
            U.close_tab(self.boss, self.tm.tabs[-1])
        self.assertEqual((len(U.kept()), self.boss.closed), (U.MOST, [100]))

    def test_time_up_and_a_closed_os_window(self):
        U.close_tab(self.boss, self.b)
        other = manager(2)
        other.tabs += [Tab(other, Window(20)), Tab(other, Window(21))]
        self.boss.os_window_map[2] = other
        U.close_tab(self.boss, other.tabs[0])
        with patch.object(U, "_changed") as changed:
            self.assertEqual([w.id for w in U.leaving(self.boss, 2)], [20])
            changed.assert_called_once_with(None)  # update timer and file only, never redraw a destroyed GLFW window
        self.assertEqual(self.boss.closed, [20])
        self.rt.kept[0].until = time.monotonic() - 1
        with patch.dict(sys.modules, {"kitty.fast_data_types": types.SimpleNamespace(get_boss=lambda: self.boss), "kitty": types.SimpleNamespace()}):
            U.expire()
        self.assertEqual((self.boss.closed, U.kept()), ([20, 3], []))

    def test_undo_takes_the_newest_of_this_os_window_and_keeps_what_fails(self):
        back = []
        U.close_tab(self.boss, self.b)
        U.close_pane(self.boss, self.a[1])
        with patch.object(U, "_show_pane", lambda tm, e: back.append(e.what)), patch.object(U, "_show_tab", lambda tm, e: 1 / 0), patch.object(U, "_log"):
            self.assertTrue(U.undo(self.boss))
            self.assertFalse(U.undo(self.boss))
            self.assertFalse(U.undo(self.boss, 77))
        self.assertEqual((back, [e.what for e in U.kept()]), (["pane"], ["tab"]))


class Listed(unittest.TestCase):
    def setUp(self):
        self.dir = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"KITTYMUX_STATE": self.dir}))
        now = time.monotonic()
        self.entries = [types.SimpleNamespace(number=n, what="tab", name=name, until=now + s, closed=0.0, agent=False, windows=()) for n, name, s in ((4, "api", 20), (3, "old", -5))]

    def test_the_list_is_private_and_goes_when_it_is_empty(self):
        U._write(self.entries)
        name = U.path(self.dir, os.getpid())
        self.assertEqual(os.stat(name).st_mode & 0o777, 0o600)
        self.assertEqual([r["name"] for r in U.load(self.dir, os.getpid())], ["api"], "what ended meanwhile is not offered")
        U._write([])
        U._write([])
        self.assertEqual((os.path.exists(name), U.load(self.dir, os.getpid())), (False, []))

    def test_a_broken_list_is_an_empty_one(self):
        for text in ("", "[]", '{"closed": [1]}'):
            Path(U.path(self.dir, 7)).write_text(text)
            self.assertEqual(U.load(self.dir, 7), [])

    def test_the_palette_offers_it_after_the_tabs(self):
        U._write(self.entries)
        item, = U.items(self.dir, os.getpid())
        self.assertEqual((item["group"], item["title"], P.validate_action(json.loads(json.dumps(item["action"])))),
                         ("Just closed", "Bring back api", {"op": "undo-close", "id": 4}))
        self.assertEqual(P.GROUPS.index("Just closed"), P.GROUPS.index("Tabs") + 1, "Enter in a card just opened still goes to a tab")
        self.assertIsNone(P.validate_action({"op": "undo-close", "id": "4"}))

    def test_the_choices(self):
        import kittymux_switches as SW
        self.assertEqual([v for v, _ in SW.get(U.SETTING).choices], list(U.SECONDS))
        self.assertEqual(U.seconds(), 30)
        for value, s in U.SECONDS.items():
            SW.set_choice(self.dir, U.SETTING, value)
            self.assertEqual(U.seconds(), s)


try:
    import kittymux_barpx as B
    from test_barpx import pal, session
except (ImportError, ValueError):
    B = None


@unittest.skipIf(B is None, "cairo/pango/rsvg not available")
class Row(unittest.TestCase):
    def acts(self, width, **kw):
        pic = B.render(session(), pal(), width=width, height=400, **kw)
        return pic, [h for h in pic.hits if h.kind == "act" and h.project == "undo"]

    def test_one_row_at_the_foot_only_when_something_can_come_back(self):
        for width in (268, 170, 90):
            plain, none = self.acts(width)
            self.assertEqual(none, [])
            pic, (hit,) = self.acts(width, closed="a name much longer than the bar is wide, " * 3)
            self.assertNotEqual(plain.png, pic.png)
            others = [h for h in pic.hits if h is not hit and h.y0 < hit.y1 and h.y1 > hit.y0]
            self.assertEqual(others, [], "nothing else answers a click there")

    def test_the_rows_above_make_room(self):
        for height in (200, 260, 320):
            pic = B.render(session(), pal(), width=268, height=height, closed="api")
            undo = next(h for h in pic.hits if h.project == "undo")
            self.assertTrue(all(h.y1 <= undo.y0 for h in pic.hits if h is not undo), height)


if __name__ == "__main__":
    unittest.main()
