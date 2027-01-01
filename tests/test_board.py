"""Board storage, targeting, and safeguards with synthetic screens."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_board as B


class IdeasTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.path = self.root / "ideas.md"

    def test_cli_writers_merge_and_done_is_not_send_selection(self):
        def cli(*args):
            return json.loads(subprocess.check_output(
                [ROOT / "bin/kirx", "board", "ideas", *args, "--json"], cwd=self.root,
                env=dict(os.environ, KITTYMUX_STATE=str(self.root))))
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda i: cli("add", f"Plan {i}"), range(12)))
        snapshot = cli("list")
        self.assertEqual({i["text"] for i in snapshot["ideas"]}, {f"Plan {i}" for i in range(12)})
        self.assertTrue(cli("tick", "1")["ideas"][0]["ticked"])
        self.assertTrue(cli("done", "1")["ideas"][0]["done"])
        path = Path(snapshot["path"])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(B.paste(B.read(path)), b"")

    def test_stale_edit_refused_and_notes_preserved(self):
        self.path.write_text("# Notes\n\n- [ ] 台北\n")
        old = B.read(self.path)
        B.change(self.path, "add", text="Café")
        with self.assertRaises(ValueError):
            B.change(self.path, "delete", 0, expected=old)
        B.change(self.path, "up", 1)
        B.change(self.path, "edit", 0, "明天")
        self.assertEqual(self.path.read_text(), "# Notes\n\n- [ ] 明天\n- [ ] 台北\n")

    def test_one_paste_and_no_control_sequences(self):
        self.path.write_text("- [x] One\n- [ ] Two\n- [x] Three\n")
        self.assertEqual(B.paste(B.read(self.path)), b"\033[200~- One\n- Three\033[201~\r")
        for text in ("quit\033[201~", "a\rb", "x\ny", "a\x9b", " ", "bad <!-- done -->"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                B.change(self.path, "add", text=text)

    def test_prompt_requires_cursor_and_empty_composer(self):
        for agent, glyph in (("claude", "❯"), ("codex", "›")):
            self.assertFalse(B.refusal(agent, ["", glyph, ""], 2, 1))
            for rows, x, y in [(["", glyph + " draft"], 2, 1), (["", glyph, "  draft"], 2, 1),
                               (["esc to interrupt", glyph], 2, 1), (["", glyph], 3, 1),
                               ([glyph, ""], 2, 1), (["", ">"], 2, 1), (["", glyph, "  1. Allow"], 2, 1)]:
                with self.subTest(rows=rows):
                    self.assertTrue(B.refusal(agent, rows, x, y))

    def test_project_identity_and_strict_argv(self):
        subprocess.run(["git", "init", "-q", self.root], check=True)
        (self.root / "sub").mkdir()
        self.assertEqual(B.project(self.root), B.project(self.root / "sub"))
        self.assertNotEqual(B.project(self.root), B.project(self.root.parent))
        self.assertIsNone(B.program(["cat", "claude"]))
        self.assertIsNone(B.program(["bash", "-c", "codex"]))
        self.assertEqual(B.program(["node", "/bin/codex"]), "codex")

    def test_actions_edit_move_delete_and_explicit_agent(self):
        targets = (B.Target(1, 11, "1", "claude"), B.Target(3, 13, "1", "claude"))
        model = B.Ideas(self.path, B.read(self.path), targets)
        sent = []

        def act(key):
            model.act(key, lambda target, rev: sent.append(target) or "Sent")

        for item in ("First", "Second"):
            act("a")
            model.draft = item
            act("enter")
        act("K")
        act("e")
        model.draft = "Edited"
        act("enter")
        act(" ")
        act("J")
        self.assertEqual(B.read(self.path).ideas[1], B.Idea("Edited", True))
        act("c")
        self.assertEqual(sent, [])
        act("tab")
        act("right")
        act("enter")
        self.assertEqual(sent, [targets[1]])
        act("up")
        act("up")
        act("d")
        self.assertEqual(B.read(self.path).ideas, (B.Idea("First"),))

    def test_old_editor_does_not_overwrite_a_cli_change(self):
        old = B.change(self.path, "add", text="First")
        model = B.Ideas(self.path, old)
        model.act("e", None)
        model.draft = "A stale edit"
        B.change(self.path, "edit", text="Updated")
        model.reload()
        model.act("enter", None)
        self.assertIn("List changed", model.note)
        self.assertEqual(model.snapshot.ideas[0].text, "Updated")
        self.assertEqual(model.snapshot, B.read(self.path))

    def test_text_actions_follow_the_scrolled_list(self):
        self.path.write_text("".join(f"- [ ] Idea {i}\n" for i in range(60)))
        model = B.Ideas(self.path, B.read(self.path), (B.Target(2, 11, "1", "codex"),), current=45)
        text, hits = B.cells(model.view(), 40, 12, len)
        rows = text.splitlines()
        self.assertLessEqual(len(rows), 12)
        self.assertTrue(all(len(row) <= 40 for row in rows))
        hit = next(h for h in hits if h.key == " " and h.index == 45)
        self.assertIn("Idea 45", rows[hit.y])
        self.assertTrue(hit.contains(10, hit.y))
        self.assertFalse(hit.contains(40, hit.y))
        self.assertIn("Codex", rows[next(h.y for h in hits if h.key == "send")])

    def test_delivery_rechecks_identity_and_busy_signals(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        target = B.Target(1, 11, "1", "claude")
        cursor = SimpleNamespace(x=2, y=0)
        screen = SimpleNamespace(lines=1, line=lambda n: "❯ ", cursor=cursor,
                                 in_bracketed_paste_mode=True, scrolled_by=0)
        window = SimpleNamespace(id=1, screen=screen, is_focused=False, write_to_child=Mock())
        with patch("kittymux_board.target", return_value=target) as find, \
                patch("kittymux_closeguard.window_states", return_value={}), \
                patch("kittymux_scan._panes", return_value={}) as hooks, \
                patch("kittymux_psp.read_window", return_value=None) as status:
            for attr in ("scrolled_by", "in_bracketed_paste_mode"):
                with patch.object(screen, attr, not getattr(screen, attr)):
                    B.deliver(window, "project", target, b"test")
            hooks.return_value = {"1": {"status": "working"}}
            B.deliver(window, "project", target, b"test")
            hooks.return_value = {}
            status.return_value = {"state": "blocked"}
            B.deliver(window, "project", target, b"test")
            status.return_value = None
            find.side_effect = [target, target._replace(start="2")]
            B.deliver(window, "project", target, b"test")
            window.write_to_child.assert_not_called()
            find.side_effect = None
            B.deliver(window, "project", target, b"test")
            window.write_to_child.assert_called_once_with(b"test")
