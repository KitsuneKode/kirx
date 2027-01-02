import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from kirx_app import screen, fuzz, runtime, checks, pictures


class Driver(unittest.TestCase):
    def test_cli_json_error(self):
        p = subprocess.run([ROOT / "bin/kirx", "app", "see", "--json", "--name", "../bad"],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)
        self.assertIn("error", json.loads(p.stdout))

    def test_compact(self):
        self.assertEqual(screen.compact("Save " + "─" * 50), "Save …")
        self.assertEqual(screen.compact("█ ▀█ ▄█ ▀█"), "")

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
                         [dict(line=3, text="")])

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
        with patch.object(fuzz, "trial", return_value=([], None)), patch.object(fuzz.reduce, "save"):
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
            _, _, issue = fuzz.play(dict(size=[5, 3]), [["press", k] for k in ("a", "enter", "tab", "down", "escape")])
        self.assertEqual(issue, ("no visible response", 5))

    def test_noise_resize_and_marker(self):
        old = dict(size=[50, 3], lines=["  ▀▀  Name ▄█", "▀▀▀", "gone"], styles=[], focus=[])
        new = dict(size=[50, 3], lines=[" █ Name ▀", "▀▀▄", "gone"], styles=["change"], focus=[])
        self.assertFalse(screen.diff(old, new, True)["changes"])
        new["size"] = [30, 1]
        self.assertEqual(screen.diff(old, new, True)["changes"], [dict(line=1, text="Name")])
        html = '<div>  ▌ <div style="font-weight: bold;">One</div>\n    Two\n    Three</div>'
        self.assertEqual(screen.focus(html), [1])
        self.assertEqual(screen.focus('<div>One\n<div style="color: red;">Two</div>\nThree</div>'), [2])
        self.assertEqual(screen.focus('<div>▌ One\n▌ Two\n▌ Three</div>'), [])

    def test_picture_and_crop(self):
        import tempfile
        from kirx_app import media
        frame = dict(html="<div>Line one\nLine two</div>", size=[32, 5], cursor=None)
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "expected.png"
            pic = media.render(frame, "2-3")
            a = media.png(path, pic, "2-3")
            b = media.png(Path(root) / "again.png", media.render(frame, "2-3"), "2-3")
            self.assertEqual(a["sha256"], b["sha256"])
            self.assertEqual(a["pixels"], [288, 36])
            self.assertTrue(media.compare(path, frame, None, None, None)["matched"])
            frame["html"] = frame["html"].replace("two", "too")
            delta = media.compare(path, frame, None, None, None)
            self.assertFalse(delta["matched"])
            self.assertLess(delta["pixels"][0], 50)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                media.png(path, pic)
            with self.assertRaises(ValueError):
                media.render(frame, "0-2")
            with patch.object(media, "LIMIT", 12), self.assertRaises(ValueError):
                media.png(Path(root) / "big.png", pic)

    def test_recording_limits_and_read_only(self):
        from kirx_app import capture, cli, mcp
        from unittest.mock import Mock
        with patch.object(capture, "cells", return_value={"html": "ok"}):
            record = capture.Recording()
            for _ in range(60):
                record.sample(None, final=True)
            self.assertEqual(len(record.frames), 50)
            self.assertTrue(record.capped)
        for bad in (["shot", "pic.png", "--block", "short"], ["press", "--block", "short", "enter"],
                    ["record", "start", "--socket", "/tmp/example"], ["shot", "wrong"]):
            with self.assertRaises(ValueError):
                cli.parse(bad)
        ident = "0a1b2c3d-0000-4000-8000-000000000001"
        req = cli.parse(["shot", "pic.png", "--session", "session:"+ident, "--block", "block:"+ident,
                         "--socket", "/tmp/example"])
        with self.assertRaises(ValueError):
            mcp.restrict(req, Path("/out"), "/work")
        ctrl = Mock()
        target = capture.Observer(ctrl, req)
        for method in ("input", "write", "resize", "reset"):
            with self.assertRaises(ValueError):
                target.call(method)
        ctrl.call.assert_called_once_with("session.attach", {"session_id": req["session"]})

    def test_timing_and_empty_result(self):
        term = object.__new__(runtime.Terminal)
        timing = dict(before="x", changes=0, start=0)
        with patch.object(term, "capture", side_effect=["x", "a", "b", "b"]), \
             patch("time.monotonic", side_effect=[0, .01, .02, .03, .1]), patch("time.sleep"):
            self.assertEqual(term.settle(timing=timing), ("b", False, True))
        self.assertEqual(timing["changes"], 2)
        self.assertEqual(timing["first_ms"], 20)
        line = next(screen.display(dict(cursor=None, size=[80, 24], screen="alternate", moving=True,
                                        changes=[], mouse=False)))
        self.assertNotIn("cursor", line)
        self.assertIn("no text change", line)

    def test_app_skill_separate_from_desktop_skill(self):
        import tempfile
        import kittymux_skill as skill
        import os
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, HOME=root, clear=True):
            rows = skill.manage("setup", "all", None, False, app=True)
            paths = [Path(row["path"]) for row in rows]
            self.assertEqual(len(paths), 4)
            self.assertIn("record stop", paths[0].read_text())
            self.assertFalse((Path(root) / ".claude/skills/kirx/SKILL.md").exists())
            paths[0].write_text("custom")
            rows = skill.manage("remove", "all", None, False, app=True)
            self.assertEqual([row["status"] for row in rows], ["conflict", "removed", "removed", "removed"])
            self.assertEqual(paths[0].read_text(), "custom")

    def test_selection_can_share_color_with_column_label(self):
        selected = '<div style="background-color: red;">'
        html = f'<div>Process {selected}sort</div> time\n{selected}First process</div>\nSecond process</div>'
        self.assertEqual(screen.focus(html), [2])
        footer = html[:-6] + f'\n\n{selected}Shortcuts</div></div>'
        self.assertIn(2, screen.focus(footer))
        old = dict(lines=["Cursor", "Hello", "World"], focus=[])
        new = dict(lines=["Cursor", "~", "~"], focus=[])
        self.assertEqual(screen.diff(old, new, False)["changes"], [dict(line=2, through=3, text="")])

    def test_nested_marker_and_separate_footer(self):
        html = '<div>│ ○ ✓ First\n│  ▌  ○ ✓ Second\n\n\n<div style="background-color: red;">Help</div></div>'
        self.assertEqual(screen.focus(html), [2])

    def test_forbid_applies_to_probes_and_generated_input(self):
        import itertools
        steps = list(itertools.islice(fuzz.actions(3, ["escape", "shift+/", "/", "q"]), 500))
        self.assertFalse(any(s[0] != "size" and s[1] in ("?", "/", "q", "escape") for s in steps))

    def test_exit_classification(self):
        from unittest.mock import Mock
        term = Mock()
        term.exit.return_value = {"exit_code": 0}
        term.modes.return_value = ("primary", set())
        self.assertEqual(checks.inspect(term, "", False), ("quit", 0))
        term.modes.return_value = ("alternate", {1000})
        self.assertEqual(checks.inspect(term, "", False)[0], "terminal not restored")
        self.assertEqual(checks.inspect(term, "Traceback", False)[0], "trace or invalid value")
        term.exit.return_value = {"signal": "killed"}
        self.assertEqual(checks.inspect(term, "", False)[0], "signal")

    def test_shrink_long(self):
        calls = []
        def fails(seq):
            calls.append(len(seq))
            return 18 in seq and 195 in seq
        self.assertEqual(fuzz.shrink(list(range(200)), fails), [18, 195])
        self.assertLess(len(calls), 90)
        self.assertIn(100, calls[:3])

    def test_input_race_preserves_last_accepted_step(self):
        from unittest.mock import Mock
        from kittymux_rexattach import ProtocolError
        term = Mock()
        term.act.side_effect = [None, ProtocolError("declined")]
        term.exit.side_effect = [None, {"exit_code": 17}]
        frame = ("screen", "text", False)
        with patch.object(runtime, "launch") as launch, patch.object(fuzz, "frame", side_effect=[
                (frame, None), (frame, None), (frame, ("exit", 17))]):
            launch.return_value.__enter__.return_value = term
            used, _, problem = fuzz.play({}, [["press", "a"], ["press", "b"]])
        self.assertEqual(used, [["press", "a"]])
        self.assertEqual(problem, ("exit", 17))

    def test_rejection_on_live_app_is_not_an_exit(self):
        from unittest.mock import Mock
        from kittymux_rexattach import ProtocolError
        term = Mock()
        term.act.side_effect = ProtocolError("declined")
        term.exit.return_value = None
        with patch("time.sleep"), self.assertRaises(ProtocolError):
            fuzz.send(term, ["press", "invalid"])

    def test_shrink_stops_at_deadline(self):
        self.assertEqual(fuzz.shrink([1, 2], lambda _: self.fail("over budget"), deadline=0), [1, 2])

    def test_fuzz_restarts_after_clean_quit_and_keeps_crash(self):
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            config = dict(op="fuzz", seed=3, duration=5, out=root, size=[80, 24])
            with patch.object(fuzz, "play", side_effect=[
                    ([["press", "q"]], None, ("quit", 0)),
                    ([["press", "a"]], None, ("exit", 17)),
                    ([], None, None)]), patch.object(fuzz, "trial", return_value=([], None)):
                result = fuzz.run(config)
            self.assertEqual((result["starts"], result["quits"], result["actions"]), (3, 1, 2))
            self.assertEqual(set(result["faults"]), {"exit"})
            self.assertEqual(fuzz.read_trace(result["faults"]["exit"]["file"])[1], [["press", "a"]])

    def test_question_mark_is_a_real_shifted_key(self):
        term = object.__new__(runtime.Terminal)
        with patch.object(term, "call") as send:
            term.act(["press", "?", "tab"])
        send.assert_called_once_with("input", parts=[{"key": "shift+/"}, {"key": "tab"}])

    def test_art_is_not_an_overlapping_label(self):
        wide = "▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀\n▀▀▀▀ ▀▀▀▀ ▀▀▀▀▀▀"
        self.assertIsNone(checks.overlap(wide, "▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀"))

    def test_duration_is_not_a_stale_cell(self):
        self.assertIsNone(fuzz.differences("done in 35ms", "done in 104ms"))
        self.assertEqual(fuzz.differences("done in 35ms stale", "done in 104ms"), ("redraw mismatch", [1]))


class AppPictures(unittest.TestCase):
    def test_split_upload_placement_and_delete(self):
        tracker = pictures.Pictures()
        tracker.feed(b"\033_Ga=q,i=8;AAAA\033\\\033_Ga=t,i=7,m=1;AAAA\033\\\033_Gm=0;AAAA\033\\")
        self.assertFalse(tracker.info())
        for byte in b"\033[11;16H\033_Ga=p,i=7,p=1,c=48,r=1,q=2\033\\":
            tracker.feed(bytes([byte]))
        self.assertEqual(tracker.info(), dict(pictures=1, placements=[[16, 11, 48, 1]]))
        tracker.feed(b"\033_Ga=d,d=I,i=7,q=2\033\\")
        self.assertFalse(tracker.info())

    def test_automatic_dimensions_are_unknown(self):
        tracker = pictures.Pictures()
        tracker.feed(b"\033[1;1H\033_Ga=p,i=9,c=0,r=1;\033\\")
        self.assertEqual(tracker.info(), dict(pictures=1, placements=[]))

    def test_fallback_does_not_hide_neighbouring_changes(self):
        boxes = [[4, 1, 3, 1]]
        self.assertIsNone(fuzz.differences("海 ─── a", "海     a", boxes))
        self.assertEqual(fuzz.differences("海 ─── a", "海     b", boxes), ("redraw mismatch", [1]))
        self.assertEqual(screen.mask("text", 2, boxes), "text")
