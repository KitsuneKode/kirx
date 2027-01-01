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
                  patch.object(R.time, "monotonic", lambda: self.now), patch.dict(os.environ, {"KITTYMUX_STATE": str(self.state)})):
            p.start()
            self.addCleanup(p.stop)
        self.process(42, 10, rss=15)
        (self.root / "42/cgroup").write_text("0::/user.slice/other.scope\n")

    def process(self, pid, parent, rss=1, ticks=0, kids=0, start=10, children=()):
        proc = self.root / str(pid)
        fields = ["0"] * 22
        fields[0], fields[1], fields[11], fields[13], fields[19], fields[21] = "S", str(parent), str(ticks), str(kids), str(start), str(rss)
        (proc / "task" / str(pid)).mkdir(parents=True, exist_ok=True)
        (proc / "stat").write_text(f"{pid} (a ) b) " + " ".join(fields))
        (proc / "task" / str(pid) / "children").write_text(" ".join(map(str, children)))

    def scope(self, current=500 * MIB, inactive=470 * MIB, usec=100000, name="kitty-10-9.scope"):
        scope = self.root / "user.slice" / name
        scope.mkdir(parents=True, exist_ok=True)
        (scope / "memory.current").write_text(str(current))
        (scope / "memory.stat").write_text(f"anon {20 * MIB}\ninactive_file {inactive}\nactive_file {3 * MIB}\n")
        (scope / "cpu.stat").write_text(f"usage_usec {usec}\nuser_usec 90000")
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


class Listing(Base):
    def all_panes(self, *commands):
        windows = [{"id": n, "pid": 42, "foreground_processes": [{"cmdline": c}]} for n, c in enumerate(commands, 1)]
        with patch.object(pick, "_sockets", return_value=["unix:demo-10"]), patch.object(pick, "_ls", return_value=[{"tabs": [{"windows": windows}]}]), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(pick.activity_cmd(["--json", "--all-panes"]), 0)
        return [p["resources"] is not None for p in json.loads(out.getvalue())["panes"]]

    def test_a_multiplexer_client_has_no_reading(self):
        home = "/opt/kirx/bin/kittymux"
        self.assertEqual(self.all_panes(
            ["tmux", "attach"], ["/usr/bin/tmux", "-S", "/run/x", "new"], ["tmux: client"], ["zellij"], ["screen", "-r"],
            ["python3", home, "rex", "-S", "unix:///x", "attach", "calm-otter"], ["/opt/native/target/release/kirx-rex-attach", home, "rex", "attach", "x"]),
            [False] * 7)
        self.assertEqual(self.all_panes(["zsh"], ["vim", "tmux"], ["claude"], ["python3", "rex.py"], ["rex", "serve"], []), [True] * 6)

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


if __name__ == "__main__":
    unittest.main()
