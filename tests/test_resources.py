import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_resources as R
import kittymux_activity as A
from kirx_cli import pick


class Resources(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        paths = patch.multiple(R, PROC=self.root, CGROUP=self.root, HZ=100, PAGE=4096)
        paths.start()
        self.addCleanup(paths.stop)
        self.process(42, 10, 15, 100)
        self.scope = self.root / "user.slice/kitty-10-9.scope"
        self.scope.mkdir(parents=True)
        (self.scope / "memory.current").write_text("123456")
        (self.scope / "cpu.stat").write_text("usage_usec 100000\nuser_usec 90000")
        (self.root / "42/cgroup").write_text("0::/user.slice/kitty-10-9.scope\n")

    def process(self, pid, parent, rss, ticks, start=10):
        proc = self.root / str(pid)
        proc.mkdir(exist_ok=True)
        fields = ["0"] * 22
        fields[0], fields[1], fields[11], fields[19], fields[21] = "S", str(parent), str(ticks), str(start), str(rss)
        (proc / "stat").write_text(f"{pid} (a ) b) " + " ".join(fields))
        task = proc / "task" / str(pid)
        task.mkdir(parents=True, exist_ok=True)
        (task / "children").write_text("")

    def test_scope_is_authoritative_and_cpu_can_exceed_one_core(self):
        first = R.snapshot(10, 42)
        (self.scope / "cpu.stat").write_text("usage_usec 300000")
        self.assertEqual(R.usage(first, R.snapshot(10, 42), .1),
                         dict(source="scope", memory_bytes=123456, cpu_percent=200.0))

    def test_wrong_kitty_scope_and_missing_controller_use_children_of_every_thread(self):
        self.process(43, 42, 3, 22)
        other = self.root / "42/task/44"
        other.mkdir()
        (other / "children").write_text("43 43 99")
        wrong = self.root / "user.slice/kitty-20-1.scope"
        wrong.mkdir()
        (wrong / "memory.current").write_text("333333")
        (wrong / "cpu.stat").write_text("usage_usec 10000")
        for group in ("0::/user.slice/kitty-20-1.scope", "0::/user.slice/kitty-10-9.scope"):
            (self.scope / "memory.current").unlink(missing_ok=True)
            (self.root / "42/cgroup").write_text(group)
            first = R.snapshot(10, 42)
            self.assertEqual(R.usage(first, first, .2), dict(source="tree", memory_bytes=18 * 4096, cpu_percent=0.0))

    def test_recycled_or_unrelated_process_is_never_credited(self):
        first = R.snapshot(10, 42)
        self.process(42, 10, 20, 130, start=50)
        self.assertIsNone(R.usage(first, R.snapshot(10, 42), .1))
        self.assertIsNone(R.snapshot(11, 42))
        self.assertIsNone(R.snapshot(10, 404))

    def test_activity_keeps_request_and_wait_age(self):
        row = dict(pid=10, w=7, state="waiting", asks="Allow?", since=60,
                   resources=dict(source="scope", memory_bytes=2**30, cpu_percent=24.5))
        item, = A.items([row], [], 180)
        self.assertEqual(item["detail"], "Allow?")
        self.assertIn("2m", item["right"])
        self.assertIn("1.0 GiB", item["right"])
        self.assertIn("25%", item["right"])

    def test_batch_uses_one_interval_and_nothing_when_empty(self):
        with patch.object(R.time, "sleep") as sleep:
            self.assertEqual(R.sample({}), {})
            sleep.assert_not_called()
            self.process(43, 10, 5, 20)
            readings = R.sample({(10, 1): 42, (10, 2): 43})
            sleep.assert_called_once()
            self.assertEqual([r["source"] for r in readings.values()], ["scope", "tree"])

    def test_all_panes_needs_no_agent_scan_and_labels_each_kitty_separately(self):
        listing = [{"tabs": [{"windows": [{"id": 1, "pid": 42}]}]}]
        with patch.object(pick, "_sockets", return_value=["unix:demo-10", "unix:demo-11"]), \
                patch.object(pick, "_ls", return_value=listing), patch.object(R.time, "sleep"), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(pick.activity_cmd(["--json", "--all-panes"]), 0)
        a, b = json.loads(out.getvalue())["panes"]
        self.assertEqual((a["pid"], a["resources"]["source"]), (10, "scope"))
        self.assertEqual((b["pid"], b["resources"]), (11, None))

    def test_opening_the_card_does_not_sample_in_the_launcher(self):
        with patch.object(R, "sample") as sample, patch("kirx_cli.modal.modal_cmd", return_value=0):
            self.assertEqual(pick.activity_cmd([]), 0)
            sample.assert_not_called()
