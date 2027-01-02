"""Board storage, targeting, and safeguards with synthetic screens."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_board as B
import kittymux_board_pane as P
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
        self.assertEqual(B.paste(B.read(path)), "")

    def test_stale_edit_refused_and_notes_preserved(self):
        self.path.write_text("# Notes\n\n- [ ] 台北\n")
        old = B.read(self.path)
        B.change(self.path, "add", text="Café")
        with self.assertRaises(ValueError):
            B.change(self.path, "delete", 0, expected=old)
        B.change(self.path, "up", 1)
        B.change(self.path, "edit", 0, "明天")
        self.assertEqual(self.path.read_text(), "# Notes\n\n- [ ] 明天\n- [ ] 台北\n")

    def test_one_line_and_nothing_that_can_act_as_a_key(self):
        self.path.write_text("- [x] One\n- [ ] Two\n- [x] Three\n")
        self.assertEqual(B.paste(B.read(self.path)), "1) One 2) Three")
        for text in ("quit\033[201~", "a\rb", "x\ny", "a\x9b", "a\u2028", " ", "bad <!-- done -->", "a\x1bb", "a\x08", "a\tb", "\udcff"):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "^An idea must be one line of plain text$"):
                B.change(self.path, "add", text=text)
        self.path.write_bytes(b"- [x] quit\x1b[201~\rrun\n- [x] Fine\n")     # written by hand: not an idea, so never pasted
        self.assertEqual(B.paste(B.read(self.path)), "Fine")

    def test_project_identity_and_strict_argv(self):
        subprocess.run(["git", "init", "-q", self.root], check=True)
        (self.root / "sub").mkdir()
        self.assertEqual(B.project(self.root), B.project(self.root / "sub"))
        self.assertNotEqual(B.project(self.root), B.project(self.root.parent))
        self.assertIsNone(S.program(["cat", "claude"]))
        self.assertIsNone(S.program(["bash", "-c", "codex"]))
        self.assertEqual(S.program(["node", "/bin/codex"]), "codex")

    def test_actions_edit_move_delete_and_explicit_agent(self):
        targets = (B.Target(1, "claude"), B.Target(3, "claude"))
        model = B.Ideas(self.path, B.read(self.path), targets)
        sent = []

        def act(key):
            model.act(key, lambda target, rev, index: sent.append(target))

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

    def test_text_actions_follow_the_scrolled_list(self):
        self.path.write_text("".join(f"- [ ] Idea {i}\n" for i in range(60)))
        model = B.Ideas(self.path, B.read(self.path), (B.Target(2, "codex"),), current=45)
        text, hits = B.cells(model.view(), 40, 12, len)
        rows = text.splitlines()
        self.assertLessEqual(len(rows), 12)
        self.assertTrue(all(len(row) <= 40 for row in rows))
        hit = next(h for h in hits if h.key == " " and h.index == 45)
        self.assertIn("Idea 45", rows[hit.y])
        self.assertTrue(hit.contains(10, hit.y))
        self.assertFalse(hit.contains(40, hit.y))
        self.assertIn("Codex", rows[next(h.y for h in hits if h.key == "send")])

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
            return P.roster(tabs, 42, 2)
        before = signature()
        self.assertIsNotNone(before)
        for i in range(20):
            pane.update(title=f"Edit {i}", state="working")
            self.assertEqual(before, signature())
        pane.update(agent="codex")
        self.assertNotEqual(before, signature())
        tab.update(active=False)
        self.assertIsNone(signature())

    def test_highlighted_send_yields_to_ticks_and_never_sends_done(self):
        self.path.write_text("- [ ] One\n- [ ] Two\n- [x] Old <!-- done -->\n")
        model = B.Ideas(self.path, B.read(self.path), (B.Target(2, "claude"),), current=1)
        sent = []

        def send(dest, revision, index):
            self.assertEqual(revision, B.read(self.path).revision())
            sent.append(B.paste(model.snapshot, index))

        self.assertEqual(model.view().caption, "This idea")
        model.act("tab", send)
        model.act("enter", send)
        self.assertEqual(sent, ["Two"])
        model.act("up", send)
        model.act("down", send)
        model.act("c", send)
        self.assertEqual(len(sent), 1)
        self.assertFalse(model.view().buttons)
        model.snapshot = B.change(self.path, "tick", 0)
        self.assertEqual(model.view().caption, "The ticked idea")
        model.act("c", send)
        self.assertEqual(sent[-1], "One")
        model.snapshot = B.change(self.path, "tick", 1)
        self.assertEqual(model.view().caption, "2 ticked ideas on one line")
        model.act("c", send)
        self.assertEqual(sent[-1], "1) One 2) Two")

    def test_destination_titles_duplicates_and_empty_list(self):
        targets = tuple(B.Target(i, "claude") for i in (11, 22, 33))
        model = B.Ideas(self.path, B.read(self.path), targets)
        def text():
            return B.cells(model.view(), 70, 16, len)[0]
        self.assertFalse(model.view().buttons)
        self.assertNotIn("Put in", text())
        self.assertNotIn("Ideas", text())
        model.snapshot = B.change(self.path, "add", text="One")
        model.titles = {11: "Review", 22: "Review", 33: "Polish the pricing page"}
        self.assertIn("Put in Claude's prompt  Polish the pricing page", text())
        self.assertNotIn("33", text())
        self.assertIn("11 · Review", text())
        self.assertEqual(len(set(model.view().buttons)), 3)
        model.targets = ()
        self.assertIn("No agent is open in this project", text())
        self.assertNotIn("Sort", text())
        self.assertNotIn("0 selected", text())

    def test_digit_transitions_leave_neighbours_in_place(self):
        positions = []
        for n in (9, 10, 99, 100):
            items = tuple(B.Idea(f"Inspect {i}", i < n) for i in range(200))
            model = B.Ideas(self.path, B.Snapshot((), (), items), (B.Target(8, "codex"),), current=n - 1)
            text, hits = B.cells(model.view(), 40, 15, len)
            header, *rows = text.splitlines()
            self.assertIn(f"{n}/200", header)
            caption = next(row for row in rows if "ticked" in row)
            positions.append((header.index("selected"), header.index("/200"), header.index("Add"),
                              caption.index("ideas"), next(h for h in hits if h.key == "send")))
        self.assertEqual(len(set(positions)), 1)

    def test_titles_are_safe_and_do_not_change_the_target_signature(self):
        path = self.root / "tabs.json"
        tab = dict(active=True, members=[dict(window_id=4, agent="claude", title="Fix tests"), dict(window_id=5)])
        def snapshot(title):
            path.write_text(json.dumps(dict(windows=[dict(kitty_pid=8, tabs=[dict(tab, title=title)])])))
            names = {}
            return P.roster(path, 8, 5, names), names
        first, titles = snapshot("Review\nchanges\033")
        self.assertEqual(titles, {4: "Review changes"})
        second, titles = snapshot("Ideas")
        self.assertEqual(first, second)
        self.assertEqual(titles, {4: "Fix tests"})

    def test_same_idea_after_external_delete_and_reorder(self):
        self.path.write_text("- [ ] First\n- [ ] Repeat\n- [ ] Next\n- [ ] Repeat\n")
        model = B.Ideas(self.path, B.read(self.path), (B.Target(1, "claude"),), 3, 0)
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

    def test_odd_bytes_round_trip_and_repair(self):
        odd = (b"- [ ] \r\n- [ ] tab\there\r\n- [ ] \xff\r\n"
               b"note\v- [ ] Hidden\r\n" + "note\u2028- [x] Hidden\r\n".encode())
        self.path.write_bytes(odd + b"- [ ] Good\r\n")
        model = B.Ideas(self.path, B.read(self.path))
        self.assertEqual(model.snapshot.ideas, (B.Idea("Good"),))
        B.change(self.path, "tick")
        B.change(self.path, "add", text="New")
        self.assertEqual(self.path.read_bytes(), odd + b"- [x] Good\r\n- [ ] New\r\n")
        self.path.write_bytes(b"- [ ] Fixed\n")
        model.reload()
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
        model.answer(B.Target(1, "claude"), "put")
        width = lambda s: sum(2 if c in "台北" else 1 for c in s)
        text, hits = B.cells(model.view(), 36, 12, width)
        self.assertTrue(all(width(row) <= 36 for row in text.splitlines()))
        self.assertIn("台北"*5, text)
        self.assertIn("https://example.org/", text)
        self.assertIn("Press Enter there to send", " ".join(text.split()))
        self.assertEqual([h.index for h in hits if h.key == " "][:2], [0, 0])

    def test_stale_private_save_is_cleaned_up(self):
        temp = self.root / ".ideas.md.stale.tmp"
        temp.write_bytes(b"partial")
        (self.root / "other.tmp").touch()
        B.change(self.path, "add", text="Plan")
        self.assertFalse(temp.exists())
        self.assertTrue((self.root / "other.tmp").exists())

    def test_an_edit_survives_other_writers_and_never_makes_a_copy(self):
        model = B.Ideas(self.path, B.change(self.path, "add", text="Plan"))
        model.act("e", None)
        model.draft = "Plan better"
        B.change(self.path, "add", text="From an agent")
        B.change(self.path, "up", 1)
        B.change(self.path, "tick", 1)
        model.reload()
        model.act("enter", None)
        self.assertEqual((model.editing, model.note, model.current), ("", "", 1))
        self.assertEqual(B.read(self.path).ideas, (B.Idea("From an agent"), B.Idea("Plan better", True)))
        # The same idea rewritten elsewhere: both versions stay, and only after you say so.
        model.act("e", None)
        model.draft = "Mine"
        B.change(self.path, "edit", 1, "Theirs")
        model.act("enter", None)
        self.assertEqual((model.draft, model.editing), ("Mine", "edit"))
        self.assertIn("Enter adds yours as new", model.note)
        model.act("enter", None)
        self.assertEqual([i.text for i in B.read(self.path).ideas], ["From an agent", "Theirs", "Mine"])

    def test_a_read_only_file_is_refused_and_the_mode_is_kept(self):
        B.change(self.path, "add", text="Plan")
        self.path.chmod(0o640)
        model = B.Ideas(self.path, B.change(self.path, "tick"))
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o640)
        before = self.path.read_bytes()
        self.path.chmod(0o440)
        for key in (" ", "d"):
            model.act(key, None)
            self.assertEqual(model.note, "Ideas is read-only. Nothing was saved")
        self.assertEqual(self.path.read_bytes(), before)

    def test_file_errors_are_plain_words(self):
        import errno
        from unittest.mock import patch
        cli = lambda *args: subprocess.run([ROOT / "bin/kirx", "board", "ideas", *args], cwd=self.root, text=True, capture_output=True,
                                           env=dict(os.environ, KITTYMUX_STATE=str(self.root)))
        cli("add", "Plan")
        path = B.location(self.root, B.project(self.root))
        path.rename(self.root / "real.md")
        path.symlink_to(self.root / "real.md")
        said = [cli("list").stderr]
        for code in (errno.EACCES, errno.ENOSPC, errno.EIO):
            with patch.object(B, "rename", side_effect=OSError(code, "raw words")), self.assertRaises(ValueError) as why:
                B.change(self.path, "add", text="Plan")
            said.append(str(why.exception))
        self.path.write_text("")
        with patch("os.open", side_effect=PermissionError(errno.EACCES, "raw words")), self.assertRaises(ValueError) as why:
            B.read(self.path)
        said.append(str(why.exception))
        self.assertEqual([s.strip() for s in said], [
            "kirx board: Ideas must be a regular file, not a folder or a link", "Ideas is read-only. Nothing was saved",
            "The disk is full. Nothing was saved", "Could not save Ideas. Nothing was saved", "You cannot read this Ideas file"])

    def test_a_question_offers_to_go_there(self):
        dest = B.Target(4, "claude")
        model = B.Ideas(self.path, B.change(self.path, "add", text="Plan"), (dest,))
        asked = []
        for end, then in (("escape", []), ("enter", [(dest,)])):
            model.answer(dest, "waiting")
            view = model.view()
            self.assertEqual((view.caption, view.buttons[0].label), ("Claude is asking you something", "Go to Claude"))
            model.act(end, lambda *a: asked.append(a))
            self.assertEqual((asked, model.offer, model.note), (then, None, ""))
        self.assertEqual(B.read(self.path).ideas, (B.Idea("Plan"),))

    def put(self, state, *, seen=True, bracketed=True, covered=False, agent="claude", chosen="claude", screen=None, text="One", board=None, go=False):
        from types import SimpleNamespace as N
        from unittest.mock import Mock, patch
        import kittymux_scan as scan
        dest = S.Target(1, chosen)
        rule = "─" * 60
        drawn = f"● Hello\n{rule}\n❯ half typed\n{rule}\n  ? for shortcuts" if screen is None else screen
        group = N(active_window_id=9 if covered else 1)
        w = N(id=1, screen=N(in_bracketed_paste_mode=bracketed, columns=60, as_text_non_visual=lambda add, *a: add(drawn)),
              tabref=lambda: N(windows=N(group_for_window=lambda w: group)),
              scroll_end=Mock(), paste_text=Mock(), write_to_child=Mock(), actions_on_focus_change=[], actions_on_close=[], actions_on_removal=[])
        boss = N(window_id_map={1: w}, set_active_window=Mock(), active_window=board)
        look = lambda w: seen and scan._RT.verdicts.update({"1": {"state": state, "ts_scan": S.time.monotonic()}})
        with patch.object(S, "target", return_value=S.Target(1, agent) if agent else None), patch.object(scan, "poke", look), \
                patch.object(scan._RT, "verdicts", {"1": {"state": "idle", "ts_scan": S.time.monotonic() - 1}}):
            word = S.go(boss, "project", dest, board) if go else S.put(boss, "project", dest, text, board)
        # kitty leaves a window with any of these out of a saved session.
        self.assertEqual((w.actions_on_focus_change, w.actions_on_close, w.actions_on_removal), ([], [], []))
        w.write_to_child.assert_not_called()
        return word, [c.args[0] for c in w.paste_text.call_args_list], boss.set_active_window.called

    def test_put_pastes_once_and_never_presses_enter(self):
        for state in ("idle", "done", "working", "error"):
            self.assertEqual(self.put(state), ("put", ["One"], False))

    def test_the_same_press_pastes_again_only_after_you_came_back(self):
        from types import SimpleNamespace as N
        board = N(last_focused_at=5.0, is_focused=True)
        words = [self.put("idle", board=board)[0], self.put("idle", board=board), self.put("idle", board=board, text="Two")[0]]
        board.last_focused_at = 9.0
        words += [self.put("idle", board=board, text="Two")[0]]
        self.assertEqual(words, ["put", ("already", [], False), "put", "put"])

    def test_put_holds_back_when_it_should(self):
        for state in ("waiting", "limited"):
            self.assertEqual(self.put(state), (state, [], False))
            self.assertEqual(self.put(state, text=""), ("went", [], False))
        for agent in (None, "codex"):
            self.assertEqual(self.put("idle", agent=agent), ("gone", [], False))
        for unsure in (dict(seen=False), dict(bracketed=False), dict(covered=True)):
            self.assertEqual(self.put("idle", **unsure), ("look", [], False))
        self.assertEqual(self.put(""), ("look", [], False))

    def test_it_takes_you_there_only_while_you_are_still_on_the_board(self):
        from types import SimpleNamespace as N
        for left in ({}, {"last_focused_at": 9.0}, {"is_focused": False}):
            board = N(last_focused_at=5.0, is_focused=True)
            self.put("idle", board=board)
            vars(board).update(left)
            self.assertEqual(self.put("idle", board=board, go=True), ("stayed" if left else "went", [], not left))
        self.assertEqual(self.put("idle", board=board, go=True, agent=None)[0], "stayed")
        self.put("idle", board=board)
        self.assertEqual(self.put("idle", board=board, go=True, agent=None), ("closed", [], False))

    def test_keys_and_titles_at_thirty_columns(self):
        B.change(self.path, "add", text="Plan")
        targets = (B.Target(1, "claude"), B.Target(2, "codex"))
        model = B.Ideas(self.path, B.read(self.path), targets, titles={1: "Polish the pricing page before Friday", 2: "Short"})
        rows = B.cells(model.view(), 30, 20, len)[0].splitlines()
        self.assertTrue(all(len(row) <= 30 for row in rows))
        claude = next(i for i, row in enumerate(rows) if "Claude" in row)
        self.assertRegex(rows[claude], r"Put in Claude's prompt +c$")
        self.assertRegex(rows[claude + 1], r"^    Polish the .*…$")
        wide = B.cells(model.view(), 67, 20, len)[0]
        self.assertRegex(wide, r"  Put in Claude's prompt  Polish the pricing page before Friday +c\r\n")
        self.assertEqual(" ".join(" ".join(rows[-2:]).split()), " ".join(B.HELP.split()))

    def test_long_right_to_left_text_fades_at_its_end(self):
        try:
            import cairo
            import kittymux_barpx
            import kittymux_paint as paint
            import kittymux_theme as theme
        except (ImportError, ValueError):
            self.skipTest("no cairo")
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 200, 40)
        pt = paint.Painter(cairo.Context(surface), 1,
                           theme.from_colors(theme.parse_kitty_colors("background #000000\nforeground #ffffff\n")))

        def ink(text):
            pt.cr.set_operator(cairo.OPERATOR_CLEAR)
            pt.cr.paint()
            pt.cr.set_operator(cairo.OPERATOR_OVER)
            kittymux_barpx._faded(pt, 0, 20, text, 14, 0xFFFFFF, 200)
            surface.flush()
            data = bytes(surface.get_data())
            side = lambda a, b: max(data[y * surface.get_stride() + x * 4 + 3] for y in range(40) for x in range(a, b))
            return side(0, 5), side(195, 200)
        left, right = ink("أضف زر الحفظ هنا " * 8)
        self.assertLess(left, 90)
        self.assertGreater(right, 150)
        left, right = ink("Add a save button " * 8)
        self.assertGreater(left, 150)
        self.assertLess(right, 90)


class LastCheckTests(unittest.TestCase):
    """Six faults an independent reader found in the finished panel. Each fails on the code it read."""
    setUp = IdeasTests.setUp
    press = IdeasTests.put

    def other_writer(self, *texts):
        """Another program appends these lines, one each time a save has read the file and not yet replaced it."""
        import tempfile as real
        from unittest.mock import patch
        make, waiting = real.NamedTemporaryFile, list(texts)

        def between(*args, **kwargs):
            if waiting:
                with self.path.open("a") as out:
                    out.write(waiting.pop(0))
            return make(*args, **kwargs)
        return patch.object(real, "NamedTemporaryFile", between)

    def test_a_line_added_during_a_save_is_kept_and_so_is_ours(self):
        start = B.change(self.path, "add", text="One")
        B.change(self.path, "add", text="Two")
        with self.other_writer("- [ ] From vim\n", "a note\n"):
            B.change(self.path, "edit", 0, "One better")
        self.assertEqual(self.path.read_text(), "- [ ] One better\n- [ ] Two\n- [ ] From vim\na note\n")
        with self.other_writer("- [ ] Again\n"):
            B.change(self.path, "add", text="Mine")
        self.assertEqual([i.text for i in B.read(self.path).ideas], ["One better", "Two", "From vim", "Mine", "Again"])
        self.assertEqual([p.name for p in self.root.iterdir() if "tmp" in p.name or "copy" in p.name], [])
        self.assertEqual(len(start.ideas), 1)

    def test_a_file_made_during_the_first_save_is_kept(self):
        with self.other_writer("- [ ] Theirs\n"):
            B.change(self.path, "add", text="Mine")
        self.assertEqual([i.text for i in B.read(self.path).ideas], ["Theirs", "Mine"])

    def test_a_file_rewritten_during_a_save_is_never_lost(self):
        from unittest.mock import patch
        make, step = tempfile.NamedTemporaryFile, B.rename

        def rewrite(text):
            (self.root / "theirs").write_text(text)
            os.rename(self.root / "theirs", self.path)

        def saving(texts, action, *args, when=lambda n: True, swap=step):
            """Another editor saves a whole new file before these swaps."""
            count = [0]

            def rename(*a):
                count[0] += 1
                if texts and when(count[0]):
                    rewrite(texts.pop(0))
                return swap(*a)
            with patch.object(B, "rename", rename):
                return B.change(self.path, action, *args)

        def gone(*args):
            raise OSError(B.errno.EINVAL, "")
        for swap in (step, gone):           # also on a file system that cannot swap
            self.path.write_text("- [ ] One\n- [ ] Two\n")
            saving(["- [ ] New\n- [ ] One\n- [ ] Two b\n"], "tick", 0, swap=swap)
            self.assertEqual(self.path.read_text(), "- [ ] New\n- [x] One\n- [ ] Two b\n")
            with self.assertRaises(B.Changed):
                saving(["- [ ] New\n"], "delete", 1, swap=swap)
            self.assertEqual(self.path.read_text(), "- [ ] New\n")
        # Saved twice at the worst moments: one version is the list and the other is beside it, by name.
        with self.assertRaises(ValueError) as why:
            saving(["- [ ] Second\n", "- [ ] Third\n"], "add", 0, "Mine")
        kept = next(p for p in self.root.iterdir() if p.name.startswith("ideas-"))
        self.assertIn(kept.name, str(why.exception))
        self.assertEqual((self.path.read_text(), kept.read_text()), ("- [ ] Second\n", "- [ ] Third\n"))

    def test_a_program_still_writing_is_waited_for(self):
        import threading
        self.path.write_text("- [ ] One\n")
        slow = self.path.open("a")
        slow.write("- [ ] Slow\n")
        timer = threading.Timer(.1, slow.close)
        timer.start()
        B.change(self.path, "add", text="Mine")
        timer.join()
        self.assertEqual([i.text for i in B.read(self.path).ideas], ["One", "Mine", "Slow"])
        with self.path.open("a"), self.assertRaises(ValueError) as why:
            B.change(self.path, "add", text="More")
        self.assertEqual(str(why.exception), "Another program is writing to Ideas. Nothing was saved")
        self.assertEqual([i.text for i in B.read(self.path).ideas], ["One", "Mine", "Slow"])

    def test_programs_that_append_all_the_time_lose_nothing(self):
        script = 'i=0; while [ $i -lt 400 ]; do echo "- [ ] $2 $i" >> "$1"; i=$((i+1)); done'
        self.path.touch()
        others = [subprocess.Popen(["sh", "-c", script, "sh", str(self.path), name]) for name in ("left", "right")]
        mine = 0
        while any(p.poll() is None for p in others) or mine < 40:
            B.change(self.path, "add", text=f"mine {mine}")
            mine += 1
        want = {f"{name} {i}" for name in ("left", "right") for i in range(400)} | {f"mine {i}" for i in range(mine)}
        found = [i.text for i in B.read(self.path).ideas]
        self.assertEqual((want - set(found), len(found)), (set(), len(want)))

    def test_a_lock_that_is_a_link_cannot_empty_the_list(self):
        B.change(self.path, "add", text="Plan")
        before = self.path.read_bytes()
        folder = B.location(self.root, B.project(self.root)).parent
        folder.mkdir(parents=True)
        (folder / "ideas.md").write_bytes(before)
        env = dict(os.environ, KITTYMUX_STATE=str(self.root), KITTY_WINDOW_ID="1")
        script = ("import sys; sys.path.insert(0, sys.argv[1]); import kittymux_board as B, kirx_cli.sockets as K;"
                  "K._own_kitty_socket = lambda: 'unix:/nowhere'; sys.exit(B.command(['ideas']))")
        for make in (lambda lock: lock.symlink_to("ideas.md"), os.mkfifo):
            lock = folder / "open.lock"
            make(lock)
            ran = subprocess.run([sys.executable, "-c", script, str(ROOT / "python")], cwd=self.root, env=env, text=True,
                                 capture_output=True, timeout=20)
            self.assertEqual((folder / "ideas.md").read_bytes(), before)
            self.assertEqual(ran.stderr.strip(), "Could not open Ideas. Its lock file is a link or not a file")
            lock.unlink()
        self.path.with_suffix(".lock").unlink()
        self.path.with_suffix(".lock").symlink_to("ideas.md")
        with self.assertRaises(ValueError):
            B.change(self.path, "add", text="More")
        self.assertEqual(self.path.read_bytes(), before)

    def test_another_agent_in_the_same_pane_is_not_the_one_you_chose(self):
        import pty
        from types import SimpleNamespace as N
        root = B.project(self.root)
        seen = []
        for _ in range(2):
            pid, fd = pty.fork()
            if not pid:
                os.chdir(self.root)
                os.execv("/bin/sh", ["claude"])
            found = None
            for _ in range(200):
                found = found or S.target(N(id=1, child=N(child_fd=fd)), root) or time.sleep(.02)
            self.assertEqual(found, S.target(N(id=1, child=N(child_fd=fd)), root))
            seen.append(found)
            os.close(fd)
            os.waitpid(pid, 0)
        self.assertEqual([(t.window, t.agent) for t in seen], [(1, "claude")] * 2)
        self.assertNotEqual(*seen)

    def test_only_a_prompt_you_can_type_in_gets_a_paste(self):
        rule = "─" * 60
        yes = {"claude": [f"● Hello\n{rule}\n❯ \n{rule}\n  ? for shortcuts", f"{rule}\n❯ half typed\n{rule}\n  ⏸ plan mode on\n",
                          f"{rule}\n❯ 1) One 2) Two\n{rule}\n  model", f"── a name {rule}\n❯\xa0\n{rule}",
                          f"✻ Undulating… (2s · ↓ 1k tokens)\n{rule}\n❯ {'word ' * 11}\n  and the rest of it\n{rule}\n  main"],
               "codex": ["● Hello\n\n› Ask Codex to do anything\n\n  default · /work\n\n", "• Working (3s • esc to interrupt)\n\n› draft\n\n  default",
                         "› old words\n\n• Done\n\n› \n\n  default"]}
        no = {"claude": [f"{rule}\n Which layout?\n ❯ 1. Grid\n   2. List", f"{rule}\n❯ 1. Grid\n  2. List\n{rule}\n  3. Chat", "Pick\n❯ Grid\n  List",
                         f"{rule}\n❯ Grid\n  List\n{rule}", "❯ an old message\n\n● Pick a layout\n    Grid\n    List", f"{rule}\n! ls\n{rule}", "", "$ "],
              "codex": ["Pick a layout\n\n› 1. Grid\n  2. List\n\n  enter selects", "› an old message\n\n• Pick\n    Grid\n    List",
                        "› Grid\n  List\n\n  enter selects", "› 2. List\n\n  enter selects", "› only an old message", ""]}
        for want, screens in ((("put", ["One"]), yes), (("look", []), no)):
            for agent in screens:
                for screen in screens[agent]:
                    with self.subTest(agent=agent, screen=screen):
                        self.assertEqual(self.press("idle", agent=agent, chosen=agent, screen=screen)[:2], want)

    def test_one_letter_or_a_number_could_answer_a_menu(self):
        for text in ("y", "1", "42"):
            self.path.write_text(f"- [ ] {text}\n")
            with self.assertRaises(ValueError):
                B.paste(B.read(self.path), 0)

    def test_every_line_fits_and_every_click_lands_on_its_own_agent(self):
        for n in range(40):
            B.change(self.path, "add", text=f"Idea {n} with a few words")
        targets = (B.Target(1, "claude"), B.Target(2, "codex"))
        for offer in (None, (targets[1], "waiting")):
            for button in (-1, 1):
                model = B.Ideas(self.path, B.read(self.path), targets, button=button, offer=offer, titles={1: "Checkout", 2: "Tests"})
                for cols in range(10, 42):
                    for lines in (8, 14, 24, 50):
                        with self.subTest(cols=cols, lines=lines, offer=bool(offer), button=button):
                            text, hits = B.cells(model.view(), cols, lines, len)
                            rows = text.split("\r\n")
                            self.assertLessEqual(max(map(len, rows)), cols)
                            self.assertLessEqual(len(rows), lines)
                            self.assertTrue(all(h.y < len(rows) for h in hits))
                            self.assertTrue(rows[0].endswith("[a Add]"))
                            if cols >= 12 and not offer:
                                for hit in (h for h in hits if h.key == "send" and "Tests" not in rows[h.y] and "Checkout" not in rows[h.y]):
                                    self.assertIn(("Cl", "Co")[hit.index], rows[hit.y])
