import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from kirx_app import screen, fuzz, runtime, checks


class Driver(unittest.TestCase):
    def test_cli_json_error(self):
        p = subprocess.run([ROOT / "bin/kirx", "app", "see", "--json", "--name", "../bad"],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)
        self.assertIn("error", json.loads(p.stdout))

    def test_compact(self):
        self.assertEqual(screen.compact("Save " + "─" * 50), "Save …")
        self.assertEqual(screen.compact("█ ▀█ ▄█ ▀█"), "[art]")

    def test_styles(self):
        html = ('<div><div style="filter: invert(100%);">Save</div>\n'
                '<div style="background-color: red;">Back</div>\nplain\nplain</div>')
        self.assertEqual(screen.focus(html), [1, 2])
        self.assertEqual(screen.focus('<div><div style="background-color: red;">a\nb\nc</div></div>'), [])

    def test_mouse(self):
        with self.assertRaisesRegex(ValueError, "mouse"):
            screen.mouse({1006}, 4, 2, 0)
        self.assertEqual(screen.mouse({1000, 1006}, 4, 2, 0), "\033[<0;4;2M\033[<0;4;2m")
        self.assertEqual(screen.locate(["海 Save"], "Save"), (4, 1))

    def test_shrink(self):
        self.assertEqual(fuzz.shrink(list("axbyzc"), lambda x: "xyz" in "".join(x)), list("xyz"))
        self.assertEqual(fuzz.shrink(["a"], lambda x: True), [])

    def test_bad(self):
        for text in ("TypeError: bad", "at foo.js:13", "undefined", "NaN", "[object Object]", "Traceback"):
            self.assertTrue(checks.BAD.search(text))

    def test_sandbox_required(self):
        with patch("shutil.which", return_value=None), self.assertRaisesRegex(ValueError, "bwrap"):
            runtime.command(["echo"], False, None)

    def test_plan(self):
        self.assertEqual(fuzz.plan(7, 100), fuzz.plan(7, 100))
        self.assertNotEqual(fuzz.plan(7, 100), fuzz.plan(8, 100))

    def test_sandbox_minimal_mounts(self):
        with patch("shutil.which", return_value="/usr/bin/true"):
            argv = runtime.command(["true", "--flag"], False, None)
        self.assertIn("--unshare-all", argv)
        self.assertIn("--clearenv", argv)
        self.assertNotIn("--new-session", argv)  # preserve SIGWINCH
        self.assertNotIn("--bind", argv)
        self.assertNotIn("/", argv)
        self.assertEqual(argv[-1], "--flag")

    def test_mcp_scope(self):
        from kirx_app import mcp, cli
        from kittymux_mcp import handle
        params = dict(jsonrpc="2.0", method="tools/list", id=1)
        with patch.dict("os.environ", KIRX_MCP_APP_DIR=""):
            self.assertNotIn("kirx_app", str(handle(params)))
        with patch.dict("os.environ", KIRX_MCP_APP_DIR="/fixture"):
            self.assertIn("kirx_app", str(handle(params)))
        for argv in (["open", "--unsafe", "--", "cat"], ["snapshot", "../file"],
                     ["open", "--ro", "/", "--", "cat"], ["open", "--", "/some/private/file"],
                     ["fuzz", "--out", "/tmp", "--", "cat"]):
            with self.assertRaises(ValueError):
                mcp.restrict(cli.parse(argv), Path("/out"), "/fixture")

    def test_replay_rejects_other_commands(self):
        for bad in (["open", "bad"], ["size", 0, 4], ["type", 1], ["size", True, 2]):
            data = dict(version=1, steps=[bad], size="80x24")
            with patch.object(Path, "read_text", return_value=json.dumps(data)), self.assertRaises(ValueError):
                fuzz.read_trace("trace")

    def test_overlapping_labels(self):
        wide = "abcdefghijklmn\nTest this label now"
        self.assertEqual(checks.overlap(wide, "Testethisjlabel"), 1)
        self.assertIsNone(checks.overlap(wide, "Test this label"))
        self.assertIsNone(checks.overlap(wide, "Test this other label"))

    def test_cleared_lines_and_art(self):
        new = dict(lines=["█████", "▀▀▀▀▀"], styles=[], focus=[])
        old = dict(lines=["", "", "gone"], styles=[], focus=[])
        self.assertEqual(screen.diff(old, new, True)["changes"],
                         [dict(line=1, through=2, text="[art]"), dict(line=3, text="")])

    def test_all_commands_json_and_literal_options(self):
        from kirx_app import cli
        self.assertEqual(cli.parse(["type", "--json", "--", "--json"])["text"], "--json")
        self.assertEqual(cli.parse(["open", "--json", "--", "echo", "--unsafe"])["unsafe"], False)
        for argv in (["open"], ["size", "99x0"], ["wait"], ["wait", "--idle", "--gone"],
                     ["wait", "x", "--timeout", "nan"], ["click", "--text", ""]):
            with self.assertRaises(ValueError):
                cli.parse(argv)

    def test_retain_intermittent_failure(self):
        steps = [["press", "up"]]
        with patch.object(fuzz, "trial", return_value=([], None)), patch.object(fuzz, "save"):
            fault = fuzz.record(dict(seed=9, size=[50, 10]), Path("."), ("exit", 17), steps)
        self.assertFalse(fault["confirmed"])
        self.assertEqual(fault["steps"], steps)

    def test_no_response_and_overflow(self):
        from unittest.mock import Mock
        term = Mock(size=[5, 3])
        term.modes.return_value = ("alternate", set())
        term.exit.return_value = None
        term.capture.return_value = "abcdef"
        self.assertEqual(checks.inspect(term, "abcde\nf", False), ("overflow", 5))
        with patch.object(runtime, "launch") as launch, patch.object(fuzz, "frame", return_value=(("a", "a", False), None)):
            launch.return_value.__enter__.return_value = term
            _, _, issue = fuzz.play(dict(size=[5, 3]), [["press", k] for k in "abcde"])
        self.assertEqual(issue, ("no visible response", 5))
