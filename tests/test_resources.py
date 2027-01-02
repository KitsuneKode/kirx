import io
import json
import os
import re
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_resources as R
import kittymux_activity as A
import kittymux_tabsnap as tabsnap
from kirx_cli import pick
try:
    import kittymux_cardpx as CP
except (ImportError, ValueError):
    CP = None

MIB = 2**20


class Base(unittest.TestCase):
    """A /proc and a cgroup folder of files. Kitty is 10, its pane's process 42."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"
        self.state.mkdir()
        self.now = 1000.0
        for p in (patch.multiple(R, PROC=str(self.root), CGROUP=str(self.root), HZ=100, PAGE=4096), patch.object(R.os, "cpu_count", return_value=16),
                  patch.object(R, "_clock", lambda: self.now) if hasattr(R, "_clock") else patch.object(R.time, "monotonic", lambda: self.now),
                  patch.dict(os.environ, {"KITTYMUX_STATE": str(self.state)})):
            p.start()
            self.addCleanup(p.stop)
        self.process(42, 10, rss=15)
        (self.root / "42/cgroup").write_text("0::/user.slice/other.scope\n")

    def process(self, pid, parent, rss=1, ticks=0, kids=0, start=10, children=(), pss_kb=None, state="S"):
        proc = self.root / str(pid)
        fields = ["0"] * 22
        fields[0], fields[1], fields[11], fields[13], fields[19], fields[21] = state, str(parent), str(ticks), str(kids), str(start), str(rss)
        (proc / "task" / str(pid)).mkdir(parents=True, exist_ok=True)
        (proc / "stat").write_text(f"{pid} (a ) b) " + " ".join(fields))
        (proc / "task" / str(pid) / "children").write_text(" ".join(map(str, children)))
        if pss_kb is not None:
            (proc / "smaps_rollup").write_text(f"0000-ffff ---p 0 00:00 0 [rollup]\nRss: {rss * 4} kB\nPss: {pss_kb} kB\n")

    def scope(self, current=500 * MIB, inactive=470 * MIB, usec=100000, name="kitty-10-9.scope", procs=(42,), groups=0):
        scope = self.root / "user.slice" / name
        scope.mkdir(parents=True, exist_ok=True)
        (scope / "memory.current").write_text(str(current))
        (scope / "memory.stat").write_text(f"anon {20 * MIB}\ninactive_file {inactive}\nactive_file {3 * MIB}\n")
        (scope / "cpu.stat").write_text(f"usage_usec {usec}\nuser_usec 90000")
        (scope / "cgroup.procs").write_text("\n".join(map(str, procs)) + ("\n" if procs else ""))
        (scope / "cgroup.stat").write_text(f"nr_descendants {groups}\nnr_dying_descendants 3\n")
        (self.root / "42/cgroup").write_text(f"0::/user.slice/{name}\n")
        return scope

    def read(self, later=2.0):
        self.now += later
        return R.sample({(10, 1): 42}, str(self.state)).get((10, 1))


class Readings(Base):
    def test_a_scope_leaves_out_the_files_it_read_once(self):
        self.scope()
        self.assertEqual(self.read(), dict(source="scope", memory_bytes=30 * MIB, cpu_percent=None))
        self.scope(usec=4100000)
        self.assertEqual(self.read()["cpu_percent"], 200.0)
        self.scope(current=5, inactive=9)
        self.assertEqual(self.read()["memory_bytes"], 0)

    def test_another_kittys_scope_and_a_missing_controller_fall_back_to_the_tree(self):
        self.scope(name="kitty-20-1.scope")
        self.assertEqual(self.read()["source"], "tree")
        (self.scope() / "memory.stat").unlink()
        self.assertEqual(self.read()["source"], "tree")

    def test_the_tree_follows_every_thread(self):
        self.process(43, 42, rss=3)
        other = self.root / "42/task/44"
        other.mkdir()
        (other / "children").write_text("43 43 99")
        self.assertEqual(self.read()["memory_bytes"], 18 * 4096)

    def test_children_that_came_and_went_count(self):
        # A build: the shell waits for one short process after another. None of them is there at both readings.
        self.process(42, 10, ticks=5, children=[50])
        self.process(50, 42, ticks=40, start=99000)
        self.read(0)
        self.process(42, 10, ticks=5, kids=180, children=[51])     # 50 ended after 90 ticks, others took 90 more
        self.process(51, 42, ticks=40, start=100100)
        self.assertEqual(self.read()["cpu_percent"], 90.0)          # 40 + 180 - 40 ticks in 2 s

    def test_a_child_that_left_without_a_wait_hides_nothing_else(self):
        self.process(42, 10, children=[50, 51])
        self.process(50, 42, ticks=9000)
        self.process(51, 42, ticks=10)
        self.read()
        self.process(42, 10, children=[51])
        self.process(51, 42, ticks=110)
        self.assertEqual(self.read()["cpu_percent"], 50.0)

    def test_an_old_process_that_joins_brings_no_burst(self):
        self.read()
        self.process(42, 10, children=[60])
        self.process(60, 42, ticks=900000, start=20)
        self.assertEqual(self.read()["cpu_percent"], 0.0)

    def test_a_process_born_in_the_tick_of_the_reading_keeps_its_first_interval(self):
        self.now = 1000.003                                         # the kernel rounds a start down to a whole tick
        self.read(0)
        self.process(42, 10, children=[60])
        self.process(60, 42, ticks=100, start=100000)
        self.assertEqual(self.read()["cpu_percent"], 50.0)

    def test_a_process_born_during_a_slow_reading_is_new_to_the_next_one(self):
        # The walk takes a while, and a child starts behind its back: the clock has to be read before the walk.
        tree = R._tree

        def slow(*args):
            got = tree(*args)
            self.now += .1
            return got
        with patch.object(R, "_tree", slow):
            self.read(0)
        self.process(42, 10, children=[60])
        self.process(60, 42, ticks=100, start=100005)
        self.assertEqual(self.read(1.9)["cpu_percent"], 50.0)

    def test_new_work_counts_when_old_work_left_without_a_wait(self):
        self.process(42, 10, children=[50])
        self.process(50, 42, children=[51])
        self.process(51, 50, ticks=1000)
        self.read(0)
        self.process(42, 10, children=[60])                         # 50 ended without waiting for 51; 60 came later and did one second
        self.process(60, 42, ticks=70, kids=30, start=100050)
        self.assertEqual(self.read()["cpu_percent"], 50.0)

    def test_a_recycled_or_unrelated_process_is_never_credited(self):
        self.read()
        self.process(42, 10, ticks=130, start=50)
        self.assertIsNone(self.read()["cpu_percent"])
        self.assertEqual(R.sample({(11, 1): 42, (10, 2): 404, (10, 3): None, (None, 4): 5, (10, 5): "7"}, str(self.state)), {})

    def test_readings_are_measured_against_the_refresh_before(self):
        # 3% of a core in lumps: two refreshes apart it is steady.
        seen = []
        for n in range(1, 6):
            self.process(42, 10, ticks=6 * n)
            seen.append(self.read()["cpu_percent"])
        self.assertEqual(seen, [None, 3.0, 3.0, 3.0, 3.0])

    def test_a_second_reader_right_behind_gets_the_same_answer(self):
        self.read()
        self.process(42, 10, ticks=100)
        self.assertEqual(self.read()["cpu_percent"], 50.0)
        self.process(42, 10, ticks=130)
        self.assertEqual(self.read(.1)["cpu_percent"], 50.0)
        self.process(42, 10, ticks=200)
        self.assertEqual(self.read(1.9)["cpu_percent"], 50.0)       # and the base stayed where it was

    def test_an_old_or_broken_file_is_no_reading(self):
        self.read()
        self.assertIsNone(self.read(R.KEEP_S + 1)["cpu_percent"])
        path = self.state / R.NAME
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        for text in ("", "{", "[]", '{"panes": {"10:1": {"t": 1}}}', '{"panes": {"10:1": {"t": %f, "start": 10, "cpu": {"42": [10]}}}}' % self.now):
            path.write_text(text)
            self.assertIsNone(self.read()["cpu_percent"])

    def test_nothing_waits(self):
        with patch.object(time, "sleep") as sleep:
            self.read()
            self.read()
            sleep.assert_not_called()

    def test_shared_memory_uses_pss_and_is_not_counted_twice(self):
        # Four processes sharing one 100 MiB region: RSS reports 400 MiB, PSS reports 100 MiB.
        self.process(42, 10, rss=25600, pss_kb=25600, children=[43, 44, 45])
        for pid in (43, 44, 45):
            self.process(pid, 42, rss=25600, pss_kb=25600)
        got = self.read()
        self.assertEqual(got["source"], "tree")
        self.assertEqual(got["memory_bytes"], 100 * MIB)

    def test_a_detached_helper_or_shared_scope_is_not_blamed_on_one_pane(self):
        # Case 1: a daemonized helper (ppid=1) sitting in pane 1's systemd scope.
        self.process(900, 1, rss=50000, pss_kb=200000)
        self.scope(current=250 * MIB, inactive=0, procs=(42, 900))
        got = self.read()
        self.assertEqual(got["source"], "tree")
        self.assertEqual(got["memory_bytes"], 15 * 4096)

        # Case 2: two panes sharing the same scope.
        self.process(43, 10, rss=10, pss_kb=40)
        self.scope(current=200 * MIB, inactive=0, procs=(42, 43))
        (self.root / "43/cgroup").write_text("0::/user.slice/kitty-10-9.scope\n")
        res = R.sample({(10, 1): 42, (10, 2): 43}, str(self.state))
        self.assertEqual(res[(10, 1)]["source"], "tree")
        self.assertEqual(res[(10, 2)]["source"], "tree")
        self.assertEqual(res[(10, 2)]["memory_bytes"], 40 * 1024)

        # Case 3: kitty itself in the scope.
        self.process(10, 1, rss=80000)
        self.scope(current=300 * MIB, inactive=0, procs=(10, 42))
        self.assertEqual(self.read()["source"], "tree")

    def test_a_scope_with_groups_inside_it_is_not_taken_at_its_word(self):
        # 900 is nobody's child here and sits in a group a program made inside the scope: the scope's counters include it.
        inner = self.scope(current=250 * MIB, inactive=0, groups=1) / "inner"
        inner.mkdir()
        (inner / "cgroup.procs").write_text("900\n")
        self.process(900, 1, rss=50000, pss_kb=200000)
        got = self.read()
        self.assertEqual((got["source"], got["memory_bytes"]), ("tree", 15 * 4096))
        (self.scope(groups=0) / "cgroup.stat").unlink()             # a kernel that does not say: not taken at its word either
        self.assertEqual(self.read()["source"], "tree")

    def test_nested_kitty_in_background_is_not_charged_to_outer_pane(self):
        # Outer kitty 10 -> pane 1 (pid 42) -> nested kitty 50 -> pane 1 (pid 55).
        self.process(42, 10, rss=10, pss_kb=40, children=[50])
        self.process(50, 42, rss=5000, pss_kb=20000, children=[55])
        self.process(55, 50, rss=8000, pss_kb=32000)
        res = R.sample({(10, 1): 42, (50, 1): 55}, str(self.state))
        self.assertEqual(res[(10, 1)]["memory_bytes"], 40 * 1024)
        self.assertEqual(res[(50, 1)]["memory_bytes"], 32000 * 1024)

    def test_a_kept_pane_is_charged_for_its_program_in_rex(self):
        # Kitty 10: pane 1 (42) started the Rex server 70 by hand. Pane 2 shows the program 80 through the viewer 60, kitty 11 shows 81,
        # and 82 runs without a window. All three are Rex's children. `ls` names the program, or the viewer in an older kitty.
        self.process(42, 10, rss=10, pss_kb=40, children=[70])
        self.process(70, 42, rss=50, pss_kb=200, children=[80, 81, 82])
        self.process(60, 10, rss=20, pss_kb=80)
        self.process(61, 11, rss=20, pss_kb=80)
        self.process(80, 70, rss=100, pss_kb=400, start=20, children=[90])
        self.process(90, 80, rss=1000, pss_kb=4000)
        self.process(81, 70, rss=300, pss_kb=1200, start=21)
        self.process(82, 70, rss=5000, pss_kb=20000, start=22)
        view = lambda pid, start, viewer, kitty, shown=True: {"pid": pid, "start": start, "viewer": viewer, "kitty": kitty, "alive": True, "shown": shown,      # noqa: E731
                                                              "env": {"KITTY_WINDOW_ID": "2"}}
        kept = [view(80, 20, 60, 10), view(81, 21, 61, 11), view(82, 22, 60, 10, shown=False)]
        for named in (80, 60):
            with self.subTest(ls=named), patch("kittymux_kept.views", return_value=kept):
                self.now += 2
                got = R.sample({(10, 1): 42, (10, 2): named, (11, 2): 81}, str(self.state))
                self.assertEqual({k: v["memory_bytes"] // 1024 for k, v in got.items()}, {(10, 1): 240, (10, 2): 4400, (11, 2): 1200})
        with patch("kittymux_kept.views", return_value=kept):
            self.process(90, 80, rss=1000, ticks=100, pss_kb=4000)
            self.now += 2
            self.assertEqual(R.sample({(10, 2): 80}, str(self.state))[10, 2]["cpu_percent"], 50.0)
            self.assertEqual(R.sample({(10, 1): 42}, str(self.state))[10, 1]["memory_bytes"], 240 * 1024, "only this pane is asked about")
        with patch("kittymux_kept.views", return_value=[view(80, 19, 60, 10)]):
            self.assertEqual(R.sample({(10, 2): 80}, str(self.state)), {}, "its number is somebody else's by now")

    def test_200_processes_zombies_dying_and_unreadable_entries(self):
        # Build a 200-process tree + zombies + dying process + unreadable entries.
        self.process(42, 10, rss=10, pss_kb=40, children=list(range(100, 300)) + [301, 302, 303, 304])
        for pid in range(100, 300):
            self.process(pid, 42, rss=5, pss_kb=10, ticks=1)
        # 301: zombie child (0 memory, preserves CPU ticks)
        self.process(301, 42, rss=99, pss_kb=999, ticks=25, state="Z")
        # 302: vanishes after children listed (no directory)
        # 303: unreadable stat / task / smaps_rollup
        self.process(303, 42, rss=5, pss_kb=10)
        # 304: unreadable smaps_rollup only (falls back to rss)
        self.process(304, 42, rss=8, pss_kb=10)
        orig_read = R._read

        def flaky_read(path):
            if f"/{303}/" in path:
                raise PermissionError(13, "denied", path)
            if path.endswith(f"/{304}/smaps_rollup"):
                raise PermissionError(13, "denied", path)
            if path.endswith(f"/{150}/smaps_rollup"):
                raise ProcessLookupError(3, "gone", path)
            return orig_read(path)

        with patch.object(R, "_read", side_effect=flaky_read):
            t0 = time.perf_counter()
            got = self.read()
            elapsed_ms = (time.perf_counter() - t0) * 1000
        self.assertIsNotNone(got)
        # 42 (40 kB) + 199 alive children (199 * 10 kB, 150 died on smaps_rollup -> 0) + 301 zombie (0) + 304 fallback rss (8 * 4096)
        self.assertEqual(got["memory_bytes"], 40 * 1024 + 199 * 10 * 1024 + 8 * 4096)
        self.assertLess(elapsed_ms, 500.0)


class Listing(Base):
    def all_panes(self, *commands):
        windows = [{"id": n, "pid": 42, "foreground_processes": [{"cmdline": c}]} for n, c in enumerate(commands, 1)]
        with patch.object(pick, "_sockets", return_value=["unix:demo-10"]), patch.object(pick, "_ls", return_value=[{"tabs": [{"windows": windows}]}]), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(pick.activity_cmd(["--json", "--all-panes"]), 0)
        return [p["resources"] for p in json.loads(out.getvalue())["panes"]]

    def test_a_multiplexer_client_is_named_honestly(self):
        home = "/opt/kirx/bin/kittymux"
        clients = self.all_panes(
            ["tmux", "attach"], ["/usr/bin/tmux", "-S", "/run/x", "new"], ["tmux: client"], ["zellij"], ["screen", "-r"],
            ["python3", home, "rex", "-S", "unix:///x", "attach", "calm-otter"], ["/opt/native/target/release/kirx-rex-attach", home, "rex", "attach", "x"],
            ["kitty"], ["/usr/bin/kitty", "--session", "s"], ["env", "TERM=xterm", "kitty"])
        self.assertEqual([r["source"] for r in clients], ["client"] * 10)
        self.assertEqual([r["client"] for r in clients], ["tmux", "tmux", "tmux", "zellij", "screen", "rex", "rex", "kitty", "kitty", "kitty"])
        self.assertEqual([r["memory_bytes"] for r in clients], [None] * 10)
        self.assertEqual([R.label(r) for r in clients], [
            "tmux client", "tmux client", "tmux client", "zellij client", "screen client",
            "Rex client", "Rex client", "nested kitty", "nested kitty", "nested kitty"])
        ordinary = self.all_panes(
            ["zsh"], ["vim", "tmux"], ["vim", "rex", "attach"], ["claude"], ["python3", "rex.py"],
            ["rex", "serve"], ["kitty", "@", "ls"], ["kitty", "+kitten", "icat"], [])
        self.assertEqual([r["source"] for r in ordinary], ["tree"] * 9)

    def test_a_kitty_without_agents_is_not_charged_to_the_agent_it_runs_under(self):
        # Kitty 50 was started from the agent's pane and shows a plain shell: no agent there, so no row, and no memory on the agent's row either.
        self.process(42, 10, rss=10, pss_kb=40, children=[50])
        self.process(50, 42, rss=5000, pss_kb=20000, children=[55])
        self.process(55, 50, rss=8000, pss_kb=32000)
        panes = {"unix:demo-10": 42, "unix:demo-50": 55}

        def collect(_state, _now, sockets, listing):
            for sock in sockets:
                listing(sock)
            return [], [{"pid": 10, "w": 1, "agent": "claude"}], None, None
        with patch.object(pick, "_sockets", return_value=list(panes)), patch.object(pick.kittymux_pick, "collect", collect), \
                patch.object(pick, "_ls", lambda sock: [{"tabs": [{"windows": [{"id": 1, "pid": panes[sock]}]}]}]), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(pick.activity_cmd(["--json"]), 0)
        self.assertEqual(json.loads(out.getvalue())["windows"][0]["resources"]["memory_bytes"], 40 * 1024)

    def test_each_kitty_is_its_own(self):
        with patch.object(pick, "_sockets", return_value=["unix:demo-10", "unix:demo-11"]), \
                patch.object(pick, "_ls", return_value=[{"tabs": [{"windows": [{"id": 1, "pid": 42}]}]}]), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(pick.activity_cmd(["--json", "--all-panes"]), 0)
        a, b = json.loads(out.getvalue())["panes"]
        self.assertEqual((a["pid"], a["resources"]["source"]), (10, "tree"))
        self.assertEqual((b["pid"], b["resources"]), (11, None))

    def test_opening_the_card_does_not_sample_in_the_launcher(self):
        with patch.object(R, "sample") as sample, patch("kirx_cli.modal.modal_cmd", return_value=0):
            self.assertEqual(pick.activity_cmd([]), 0)
            sample.assert_not_called()


class Page(Base):
    def item(self, **load):
        row = dict(pid=10, w=7, state="waiting", asks="Allow?", since=60, resources=dict(source="scope", **load))
        return A.items([row], [], 180)[0]

    def test_rest_is_memory_alone(self):
        for cpu, text in ((None, "1.0 GiB"), (0.0, "1.0 GiB"), (0.9, "1.0 GiB"), (1.0, "1.0 GiB · 1%"), (24.5, "1.0 GiB · 25%"), (1564.0, "1.0 GiB · 1564%")):
            self.assertEqual(self.item(memory_bytes=2**30, cpu_percent=cpu)["load"], text)
        self.assertEqual(self.item(memory_bytes=180 * 1024, cpu_percent=None)["load"], "180 KiB")
        self.assertEqual(self.item(memory_bytes=0, cpu_percent=None)["load"], "0 MiB")
        self.assertEqual(self.item(memory_bytes=1024 * 2**20 - 1, cpu_percent=None)["load"], "1.0 GiB")
        for bad in (dict(memory_bytes=True, cpu_percent=1), dict(memory_bytes=-1, cpu_percent=1), dict(memory_bytes="1", cpu_percent=1), {}):
            self.assertNotIn("load", self.item(**bad))

    def test_the_request_and_its_age_are_untouched(self):
        it = self.item(memory_bytes=2**30, cpu_percent=24.5)
        self.assertEqual((it["detail"], it["right"]), ("Allow?", "2m"))

    def test_text_rows_drop_the_numbers_before_the_question(self):
        import kittymux_palette as P
        import kittymux_theme as T
        import kittymux_ui as U
        it = self.item(memory_bytes=2**30, cpu_percent=24.5)
        kit = U.Kit(T.from_colors({}), cells=len)

        def row(item, cols):
            return re.sub(r"\x1b\[[0-9;:]*m", "", "".join(getattr(s, "text", str(s)) for s in P.view([item], "", 0, 0, cols, 2, kit).lines[-1]))
        shown = set()
        for cols in range(16, 70):
            with_it, without = row(it, cols), row({k: v for k, v in it.items() if k != "load"}, cols)
            self.assertEqual(len(with_it), len(without), cols)
            if with_it != without:
                shown.add(cols)
                self.assertEqual(with_it.replace("1.0 GiB · 25%", " " * 13), without, cols)     # nothing but free room was used
        self.assertEqual(shown, set(range(min(shown), 70)))

    def test_a_card_in_a_tab_behind_another_reads_nothing(self):
        def tabs(active):
            member = {"window_id": 7}
            (self.state / tabsnap.NAME).write_text(json.dumps({"windows": [
                {"kitty_pid": 11, "tabs": [{"active": True, "members": [member]}]}, {"kitty_pid": 10, "tabs": [{"active": active, "members": [member]}]}]}))
        calls = []

        def ask():
            calls.append(1)
            return {"windows": [len(calls)], "events": []}
        read = lambda last: A.read(ask, str(self.state), 10, 7, last)  # noqa: E731
        self.assertEqual(read(None), ([1], []))                 # nothing known about tabs: it reads
        tabs(False)
        for _ in range(5):
            self.assertEqual(read(([1], [])), ([1], []))
        self.assertEqual(len(calls), 1)
        self.assertEqual(read(None), ([2], []))                 # the first read always runs
        tabs(True)
        self.assertEqual(read(([2], [])), ([3], []))

    def test_idle_kitty_modules_never_import_resources(self):
        root = Path(__file__).resolve().parents[1] / "python"
        for name in ("kittymux_scan.py", "tab_bar.py", "kittymux_pxbar.py", "modal-kit.py", "kittymux_pick.py"):
            self.assertNotIn("kittymux_resources", (root / name).read_text(), name)

    def test_leaving_activity_cancels_refresh_timer_and_reopening_never_duplicates(self):
        class FakeTimer:
            def __init__(self, fn):
                self.fn, self.cancelled = fn, False

            def cancel(self):
                self.cancelled = True

        timers, page, runs = [], ["activity"], []
        follow = A.Follower()
        schedule = lambda fn: (timers.append(FakeTimer(fn)), timers[-1])[1]  # noqa: E731
        run = lambda again: (runs.append(1), again())                        # noqa: E731
        follow.start(run, schedule, lambda: page[0] == "activity")
        self.assertEqual(len([t for t in timers if not t.cancelled]), 1)
        # Leaving Activity cancels immediately.
        page[0] = "palette"
        follow.cancel()
        self.assertEqual(len([t for t in timers if not t.cancelled]), 0)
        # Reopening Activity twice quickly cancels the previous timer so only one stays live.
        page[0] = "activity"
        follow.start(run, schedule, lambda: page[0] == "activity")
        first = timers[-1]
        follow.start(run, schedule, lambda: page[0] == "activity")
        self.assertTrue(first.cancelled)
        self.assertEqual(len([t for t in timers if not t.cancelled]), 1)
        # Even if an old callback were still invoked, the generation guard ignores it.
        before = len(runs)
        first.fn()
        self.assertEqual(len(runs), before)


class Clock(unittest.TestCase):
    def test_clock_uses_boottime(self):
        if hasattr(time, "CLOCK_BOOTTIME"):
            with patch.object(time, "clock_gettime", return_value=12345.0) as gt:
                self.assertEqual(R._clock(), 12345.0)
                gt.assert_called_once_with(time.CLOCK_BOOTTIME)


@unittest.skipIf(CP is None, "cairo/pango/rsvg not available")
class Picture(unittest.TestCase):
    """The same card with and without numbers: every difference lies in room that no word used."""
    ASKS = (("Fix login redirect on Safari", "Allow rm -rf build?"), ("Migrate billing tables", "Do you want to proceed with the migration?"))

    def rows(self, load):
        return A.items([dict(pid=10, w=n, agent="claude", state="waiting", tab=tab, asks=asks, since=60,
                             resources=dict(memory_bytes=1288490188, cpu_percent=103.0) if load else None) for n, (tab, asks) in enumerate(self.ASKS)], [], 7260)

    def test_the_question_is_the_same_at_every_width(self):
        from test_barpx import decode_png
        from test_cardpx import dark_pal, light_pal
        drawn = {}
        for pal in (dark_pal(), light_pal()):
            for width in (300, 380, 480, 560, 620, 700):
                with_it, without = (decode_png(CP.render(self.rows(load), "", 0, 0, pal, width, 170, 1.0, title="Activity").png) for load in (True, False))
                changed = [(x, y) for y, (a, b) in enumerate(zip(with_it[2], without[2])) for x in range(len(a)) if a[x] != b[x]]
                drawn[width] = bool(changed)
                if not changed:
                    continue
                first = min(x for x, _ in changed)
                for y in {y for _, y in changed}:
                    words = without[2][y][first - 2:max(x for x, _ in changed) + 1]
                    self.assertEqual(len(set(words)), 1, (width, y))                                  # the numbers stand on bare card
                ink = lambda rows: max(abs(sum(rows[y][x][:3]) - sum(rows[y][first - 2][:3])) for x, y in changed)  # noqa: E731
                text = lambda rgb: abs(sum(rgb >> s & 255 for s in (0, 8, 16)) - sum(pal.bg >> s & 255 for s in (0, 8, 16)))  # noqa: E731
                self.assertLess(ink(with_it[2]), (text(pal.text) + text(pal.faint)) / 2)              # and they are quiet
        self.assertFalse(drawn[380])
        self.assertTrue(drawn[700])

    def test_no_layout_shift_when_numbers_change_and_narrow_cards_fit(self):
        from test_barpx import decode_png
        from test_cardpx import dark_pal, light_pal
        samples = [
            dict(source="tree", memory_bytes=12 * MIB, cpu_percent=None),
            dict(source="tree", memory_bytes=480 * MIB, cpu_percent=0.4),
            dict(source="tree", memory_bytes=480 * MIB, cpu_percent=8.0),
            dict(source="tree", memory_bytes=480 * MIB, cpu_percent=11.0),
            dict(source="tree", memory_bytes=480 * MIB, cpu_percent=88.0),
            dict(source="tree", memory_bytes=int(1.2 * 2**30), cpu_percent=103.0),
            dict(source="client", client="kitty", memory_bytes=None, cpu_percent=None),
            dict(source="client", client="tmux", memory_bytes=None, cpu_percent=None),
            dict(source="client", client="rex", memory_bytes=None, cpu_percent=None),
        ]
        # Working row with long detail that fades out before the load slot: the fade edge must not shift when numbers change.
        for pal in (dark_pal(), light_pal()):
            renders = []
            for res in samples:
                rows = A.items([dict(pid=10, w=1, agent="claude", state="working", tab="Redesign the pricing page",
                                     cwd="/home/u/very-long-workspace-folder-name", resources=res)], [], 7260)
                renders.append(decode_png(CP.render(rows, "", 0, 0, pal, 560, 140, 1.0, title="Activity").png))
            # Left 390 px (tile + title + faded detail) must be pixel-identical across every sample!
            base_rows = [row[:390] for row in renders[0][2]]
            for idx, (_, _, px_rows) in enumerate(renders[1:], 1):
                self.assertEqual([row[:390] for row in px_rows], base_rows, f"layout shifted on sample {idx}: {samples[idx]}")
            # Narrowest cards (MIN_CARD_W=160 up to 380) render cleanly with no overlap or crash.
            for narrow in (160, 200, 260, 320):
                rows = A.items([dict(pid=10, w=1, agent="claude", state="waiting", tab="Fix login redirect",
                                     asks="Allow rm -rf build?", since=60, resources=samples[5])], [], 7260)
                card = CP.render(rows, "", 0, 0, pal, narrow, 140, 1.0, title="Activity")
                self.assertLessEqual(card.width, narrow)


if __name__ == "__main__":
    unittest.main()
