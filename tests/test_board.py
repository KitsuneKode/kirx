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
import kittymux_board_send as S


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
        self.assertEqual(B.paste(B.read(self.path)), b"\033[200~1) One 2) Three\033[201~")
        for text in ("quit\033[201~", "a\rb", "x\ny", "a\x9b", "a\u2028", " ", "bad <!-- done -->"):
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
            model.act(key, lambda target, rev, index: sent.append(target) or "Sent")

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
        write = Mock()
        window = SimpleNamespace(id=1, screen=screen, is_focused=False, write_to_child=write, actions_on_focus_change=[])
        boss = SimpleNamespace(window_id_map={1: window, 2: Mock()})
        S.observe(window)
        payload = B.paste(B.change(self.path, "add", text="test"), 0)
        def send():
            return S.deliver(window, "project", target, payload, boss, 2)
        self.assertIn("recent input", send())
        window._ideas_input -= 3
        with patch("kittymux_board_send.target", return_value=target) as find, \
                patch("kittymux_board_send.schedule", return_value=True), \
                patch("kittymux_closeguard.window_states", return_value={}), \
                patch("kittymux_scan._panes", return_value={}) as hooks, \
                patch("kittymux_psp.read_window", return_value=None) as status:
            for attr in ("scrolled_by", "in_bracketed_paste_mode"):
                with patch.object(screen, attr, not getattr(screen, attr)):
                    send()
            hooks.return_value = {"1": {"status": "working"}}
            send()
            hooks.return_value = {}
            status.return_value = {"state": "blocked"}
            send()
            status.return_value = None
            find.side_effect = [target, target._replace(start="2")]
            send()
            write.assert_not_called()
            find.side_effect = None
            self.assertIn("Checking", send())
            self.assertIn("Waiting", send())
            pending = window._ideas_pending
            S.check(boss, pending)
            write.assert_called_once_with(payload)
            screen.line = lambda n: "❯ test"
            cursor.x = 6
            S.check(boss, pending)
            self.assertEqual([c.args[0] for c in write.call_args_list], [payload, b"\r"])
            self.assertIn("Sent to Claude", str(boss.window_id_map[2].write_to_child.call_args))
            send()
            self.assertEqual(write.call_count, 2)

    def test_no_enter_after_change_or_timeout(self):
        from types import SimpleNamespace as N
        from unittest.mock import Mock, patch
        dest = B.Target(1, 11, "1", "claude")
        for case in ("input", "focus", "exit", "approval", "fold", "expired", "suffix", "owner closed"):
            with self.subTest(case=case), patch.object(S, "target", return_value=dest) as find, \
                    patch("kittymux_closeguard.window_states", return_value={}), \
                    patch("kittymux_scan._panes", return_value={}), \
                    patch("kittymux_psp.read_window", return_value=None), patch.object(S, "schedule", return_value=True):
                write = Mock()
                lines = ["", "❯ "]
                screen = N(lines=2, line=lines.__getitem__, cursor=N(x=2, y=1), in_bracketed_paste_mode=True, scrolled_by=0)
                w = N(id=1, screen=screen, is_focused=False, write_to_child=write, actions_on_focus_change=[])
                boss = N(window_id_map={1: w, 2: Mock()})
                S.observe(w)
                w._ideas_input -= 3
                payload = B.paste(B.change(self.path, "add", text="test"), 0)
                S.deliver(w, "project", dest, payload, boss, 2)
                pending = w._ideas_pending
                lines[1], screen.cursor.x = "❯ test", 6
                if case == "input":
                    w.write_to_child(b"z")
                if case == "focus":
                    w.is_focused = True
                if case == "approval":
                    lines[0] = "Do you want to proceed?"
                if case == "exit":
                    find.return_value = None
                if case == "expired":
                    pending.deadline = 0
                if case == "fold":
                    lines[1] = "❯ [Pasted text]"
                if case == "suffix":
                    lines[1] += "extra"
                if case == "owner closed":
                    del boss.window_id_map[2]
                S.check(boss, pending)
                self.assertEqual([c.args[0] for c in write.call_args_list], [payload] + ([b"z"] if case == "input" else []))

    def test_colour_notifications_only_when_live_values_change(self):
        from types import SimpleNamespace as N
        from unittest.mock import Mock
        board = N(current_colors={"background": 1}, refresh=Mock(), apply_options=Mock(), write_to_child=Mock())
        S.follow_colors(board)
        S.follow_colors(board)
        board.refresh()
        board.write_to_child.assert_not_called()
        board.current_colors = {"background": 2}
        board.refresh()
        board.apply_options(True)
        self.assertEqual(board.write_to_child.call_count, 1)


    def test_header_uses_real_room_and_omits_zero(self):
        model = B.Ideas(self.path, B.read(self.path))
        header = lambda lines: B.cells(model.view(), 60, lines, len)[0].splitlines()[0]
        self.assertNotIn("selected", header(8))
        for i in range(5):
            model.snapshot = B.change(self.path, "add", text=f"Task {i}")
        self.assertNotIn("1/5", header(8))
        for i in range(2):
            model.snapshot = B.change(self.path, "tick", i)
        self.assertIn("2 selected", header(8))
        self.assertNotIn("1/5", header(8))
        self.assertIn("1/5", header(7))

    def test_palette_has_fixed_ideas_action(self):
        import kittymux_palette as p
        row = p.filter_items(p.actions(), "Ideas")[0]
        self.assertEqual(p.validate_action(row["action"]), {"op": "run", "id": "ideas"})
        self.assertEqual(row["icon"], "list")
        self.assertEqual(p.ACTIONS["ideas"][2], ["board", "ideas"])

    def test_title_churn_and_inactive_boards_do_not_trigger_discovery(self):
        tabs = self.root / "tabs.json"
        pane = dict(window_id=1, agent="claude")
        tab = dict(active=True, cwd="/work", members=[pane, dict(window_id=2)])
        def signature():
            tabs.write_text(json.dumps(dict(windows=[dict(kitty_pid=42, tabs=[tab])])))
            return B.roster(tabs, 42, 2)
        before = signature()
        self.assertIsNotNone(before)
        for i in range(20):
            pane.update(title=f"Edit {i}", state="working")
            self.assertEqual(before, signature())
        pane.update(agent="codex")
        self.assertNotEqual(before, signature())
        tab.update(active=False)
        self.assertIsNone(signature())

    def test_pinned_composers_and_typed_placeholder_lookalikes(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        # Captured shapes with synthetic project/model. Home in a draft leaves
        # the same cursor position as the placeholder.
        footer = "  ⏵⏵ auto mode on (shift+tab to cycle) · ← for agents"
        claude = ["──────", "❯\u00a0", "──────", footer]
        self.assertFalse(B.refusal("claude", claude, 2, 1))
        self.assertTrue(B.refusal("claude", ["esc to interrupt", *claude], 2, 2))
        self.assertTrue(B.refusal("claude", ["❯\u00a0draft", "──────", footer], 2, 0))
        codex = ["› Ask Codex to do anything", "", "  offline default · /work", "  ← for agents · ? for shortcuts"]
        dim = lambda n: SimpleNamespace(dim=True)
        self.assertFalse(B.refusal("codex", codex, 2, 0, dim))
        for cell in (None, lambda n: SimpleNamespace(dim=False), lambda n: SimpleNamespace(dim=n != 10),
                     Mock(side_effect=IndexError)):
            self.assertTrue(B.refusal("codex", codex, 2, 0, cell))
        for unsafe in ("• Working (1s • esc to interrupt)", "You've hit your usage limit. Upgrade to Pro"):
            self.assertTrue(B.refusal("codex", [unsafe, *codex], 2, 1, dim))
        self.assertTrue(B.refusal("codex", ["› draft", *codex[1:]], 2, 0, dim))
        self.assertTrue(B.refusal("codex", [codex[0], "unfinished", *codex[2:]], 2, 0, dim))

    def test_highlighted_send_yields_to_ticks_and_never_sends_done(self):
        self.path.write_text("- [ ] One\n- [ ] Two\n- [x] Old <!-- done -->\n")
        model = B.Ideas(self.path, B.read(self.path), (B.Target(2, 7, "1", "claude"),), current=1)
        sent = []

        def send(dest, revision, index):
            self.assertEqual(revision, B.read(self.path).revision())
            sent.append(B.paste(model.snapshot, index))
            return "Sent"

        self.assertEqual(model.view().send_to, "Send this idea to")
        model.act("tab", send)
        model.act("enter", send)
        self.assertEqual(sent, [b"\033[200~Two\033[201~"])
        model.act("up", send)
        model.act("down", send)
        model.act("c", send)
        self.assertEqual(len(sent), 1)
        self.assertFalse(model.view().buttons)
        model.snapshot = B.change(self.path, "tick", 0)
        self.assertEqual(model.view().send_to, "Send 1 idea to")
        model.act("c", send)
        self.assertEqual(sent[-1], b"\033[200~One\033[201~")
        model.snapshot = B.change(self.path, "tick", 1)
        self.assertEqual(model.view().send_to, "Send 2 ideas to")
        model.act("c", send)
        self.assertEqual(sent[-1], b"\033[200~1) One 2) Two\033[201~")

    def test_destination_titles_duplicates_and_empty_list(self):
        targets = tuple(B.Target(i, 7, "1", "claude") for i in (11, 22, 33))
        model = B.Ideas(self.path, B.read(self.path), targets)
        def text():
            return B.cells(model.view(), 70, 16, len)[0]
        self.assertFalse(model.view().buttons)
        self.assertNotIn("Send", text())
        self.assertNotIn("Ideas", text())
        model.snapshot = B.change(self.path, "add", text="One")
        model.titles = {11: "Review", 22: "Review", 33: "Polish the pricing page"}
        self.assertIn("Claude  Polish the pricing page", text())
        self.assertNotIn("· 33", text())
        self.assertEqual(len(set(model.view().buttons)), 3)
        model.targets = ()
        self.assertIn("No agent is open in this project", text())
        self.assertNotIn("Sort", text())
        self.assertNotIn("0 selected", text())

    def test_digit_transitions_leave_neighbours_in_place(self):
        positions = []
        for n in (9, 10, 99, 100):
            items = tuple(B.Idea(f"Inspect {i}", i < n) for i in range(200))
            model = B.Ideas(self.path, B.Snapshot((), (), items), (B.Target(8, 5, "1", "codex"),), current=n - 1)
            text, hits = B.cells(model.view(), 40, 15, len)
            header, *rows = text.splitlines()
            self.assertIn(f"{n}/200", header)
            caption = next(row for row in rows if row.startswith("Send"))
            positions.append((header.index("selected"), header.index("/200"), header.index("Add"),
                              caption.index("ideas"), next(h for h in hits if h.key == "send")))
        self.assertEqual(len(set(positions)), 1)

    def test_titles_are_safe_and_do_not_change_the_target_signature(self):
        path = self.root / "tabs.json"
        tab = dict(active=True, members=[dict(window_id=4, agent="claude", title="Fix tests"), dict(window_id=5)])
        def snapshot(title):
            path.write_text(json.dumps(dict(windows=[dict(kitty_pid=8, tabs=[dict(tab, title=title)])])))
            names = {}
            return B.roster(path, 8, 5, names), names
        first, titles = snapshot("Review\nchanges\033")
        self.assertEqual(titles, {4: "Review changes"})
        second, titles = snapshot("Ideas")
        self.assertEqual(first, second)
        self.assertEqual(titles, {4: "Fix tests"})

    def test_same_idea_after_external_delete_and_reorder(self):
        self.path.write_text("- [ ] First\n- [ ] Repeat\n- [ ] Next\n- [ ] Repeat\n")
        model = B.Ideas(self.path, B.read(self.path), (B.Target(1, 2, "3", "claude"),), 3, 0)
        B.change(self.path, "delete", 0)
        model.reload()
        self.assertEqual((model.current, model.button), (2, 0))
        B.change(self.path, "up", 2)
        model.reload()
        self.assertEqual(model.current, 1)
        B.change(self.path, "delete", 1)
        model.reload()
        self.assertEqual(model.button, -1)
        model.act("enter", lambda *a: self.fail("sent a different idea"))

    def test_add_and_edit_survive_other_writers(self):
        model = B.Ideas(self.path, B.change(self.path, "add", text="Plan"))
        model.act("a", None)
        model.draft = "New draft"
        B.change(self.path, "tick")
        model.reload()
        model.act("enter", None)
        self.assertEqual(B.read(self.path).ideas, (B.Idea("Plan", True), B.Idea("New draft")))
        model.act("e", None)
        model.draft = "Keep this"
        B.change(self.path, "edit", 1, "Outside edit")
        model.act("enter", None)
        self.assertEqual(model.draft, "Keep this")
        self.assertIn("Keep this", model.view().field)
        self.assertIn("List changed", model.note)
        model.act("enter", None)
        self.assertEqual([i.text for i in B.read(self.path).ideas], ["Plan", "Outside edit", "Keep this"])

    def test_odd_bytes_round_trip_and_repair(self):
        odd = (b"- [ ] \r\n- [ ] tab\there\r\n- [ ] \xff\r\n"
               b"note\v- [ ] Hidden\r\n" + "note\u2028- [x] Hidden\r\n".encode())
        self.path.write_bytes(odd + b"- [ ] Good\r\n")
        model = B.Ideas(self.path, B.read(self.path))
        self.assertEqual(model.snapshot.ideas, (B.Idea("Good"),))
        B.change(self.path, "tick")
        B.change(self.path, "add", text="New")
        self.assertEqual(self.path.read_bytes(), odd + b"- [x] Good\r\n- [ ] New\r\n")
        model.note = "Cannot read Ideas"
        self.path.write_bytes(b"- [ ] Fixed\n")
        model.reload()
        self.assertEqual(model.note, "")
        self.assertEqual(model.snapshot.ideas, (B.Idea("Fixed"),))

    def test_undo_after_navigation_and_another_writer(self):
        self.path.write_bytes(b"# note\r\n- [X] One  \r\n- [ ] Two\r\n")
        model = B.Ideas(self.path, B.read(self.path))
        model.act("d", None)
        self.assertEqual(model.note, "Deleted. u to undo")
        model.act(" ", None)
        B.change(self.path, "add", text="Three")
        model.act("u", None)
        model.act("u", None)
        self.assertEqual(self.path.read_bytes(), b"# note\r\n- [X] One  \r\n- [x] Two\r\n- [ ] Three\r\n")

    def test_narrow_text_keeps_long_tokens_and_notes(self):
        model = B.Ideas(self.path, B.change(self.path, "add", text="台北"*14))
        model.snapshot = B.change(self.path, "add", text="https://example.org/" + "a"*30)
        model.note = "Added to Claude's prompt. Press Enter there to send."
        width = lambda s: sum(2 if c in "台北" else 1 for c in s)
        text, hits = B.cells(model.view(), 36, 12, width)
        self.assertTrue(all(width(row) <= 36 for row in text.splitlines()))
        self.assertIn("台北"*5, text)
        self.assertIn("https://example.org/", text)
        self.assertIn("Press Enter there to send.", " ".join(text.split()))
        self.assertEqual([h.index for h in hits if h.key == " "][:2], [0, 0])

    def test_stale_private_save_is_cleaned_up(self):
        temp = self.root / ".ideas.md.stale.tmp"
        temp.write_bytes(b"partial")
        (self.root / "other.tmp").touch()
        B.change(self.path, "add", text="Plan")
        self.assertFalse(temp.exists())
        self.assertTrue((self.root / "other.tmp").exists())

    def test_prompt_must_start_here(self):
        for agent, mark in (("claude", "❯"), ("codex", "›")):
            for above in (mark+" unfinished", "  [Image #1]", "Do you want to proceed?"):
                self.assertTrue(B.refusal(agent, [above, "  "+mark+" ", ""], 4, 1))

    def test_exact_echo_includes_end_of_line_and_cursor(self):
        for suffix in (" ", "x"):
            self.assertTrue(B.refusal("claude", ["❯ test" + suffix], 6, 0, expected="test"))
        self.assertTrue(B.refusal("claude", ["❯ unfinished", "", "❯ "], 2, 2))
        self.assertTrue(B.refusal("codex", ["› test"], 2, 0, expected="test"))
        self.assertFalse(B.refusal("codex", ["› 台北"], 6, 0, expected="台北", width=lambda _: 4))

    def test_rig_uses_high_display_helper(self):
        rig = (ROOT / "tests/smoke_board.sh").read_text()
        self.assertIn("tests/xvfb.sh", rig)
        self.assertNotRegex(rig, r"(?m)^Xvfb ")
