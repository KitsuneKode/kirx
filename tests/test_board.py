"""Board storage, targeting, and safeguards with synthetic screens."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_board as B
import kittymux_board_pane as P
import kittymux_board_send as S
import kittymux_theme as th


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
            return P.roster(tabs, 42, 2)[0]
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
            return P.roster(path, 8, 5)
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

    def test_a_line_being_typed_is_kept_when_the_panel_ends(self):
        def ends(key, draft, meanwhile=None, last=""):
            self.path.unlink(missing_ok=True)
            model = B.Ideas(self.path, B.change(self.path, "add", text="Plan"))
            model.act(key, None)
            model.draft = draft
            if meanwhile:
                B.change(self.path, *meanwhile)
            if last:
                model.act(last, None)
            model.keep()
            return [i.text for i in B.read(self.path).ideas]
        self.assertEqual(ends("a", "Half a thought"), ["Plan", "Half a thought"])
        self.assertEqual(ends("e", "Plan better"), ["Plan better"])
        self.assertEqual(ends("e", "Mine", ("edit", 0, "Theirs")), ["Theirs", "Mine"])
        self.assertEqual(ends("e", "Plan", ("delete", 0)), [], "nothing was typed: a deleted idea stays deleted")
        self.assertEqual(ends("a", "  "), ["Plan"])
        self.assertEqual(ends("a", "Half a thought", last="escape"), ["Plan"])
        self.assertEqual(ends("a", "Once", last="enter"), ["Plan", "Once"])

    def typing(self, text, key="a"):
        model = B.Ideas(self.path, B.change(self.path, "add", text="Plan"))
        model.act(key, None)
        model.draft = text
        return model

    def test_a_line_whose_save_trips_at_the_end_is_there_once(self):
        """The list is in place already when the tidying after it fails."""
        from unittest.mock import patch
        for where in ("settle", "read"):
            for p in self.root.iterdir():
                p.unlink()
            model, real = self.typing("Half a thought"), getattr(B, where)
            def trips(*args):
                if where == "settle" or "Half" in self.path.read_text():
                    raise OSError(5, "")
                return real(*args)
            with patch.object(B, where, trips):
                model.keep()
            self.assertEqual([i.text for i in B.read(self.path).ideas], ["Plan", "Half a thought"])

    def test_a_line_that_cannot_be_saved_is_beside_the_list_and_said_so(self):
        from unittest.mock import patch
        model = self.typing("Half a thought")
        self.path.chmod(0o400)
        model.keep()
        self.assertEqual([i.text for i in B.read(self.path).ideas], ["Plan"])
        name, = B.recovered(self.path)                       # what Ideas names when it opens next
        self.assertEqual(((self.root / name).read_text(), (self.root / name).stat().st_mode & 0o777), ("Half a thought\n", 0o600))
        self.path.chmod(0o600)
        (self.root / name).unlink()
        model = self.typing("Half \ud800 a thought")          # what no list takes is kept as it can be written
        model.keep()
        self.assertIn(" a thought", (self.root / B.recovered(self.path)[0]).read_text())
        self.assertNotIn("a thought", self.path.read_text())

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
            with patch.object(B, "swap", side_effect=OSError(code, "raw words")), self.assertRaises(ValueError) as why:
                B.change(self.path, "add", text="Plan")
            said.append(str(why.exception))
        self.path.write_text("")
        with patch("os.open", side_effect=PermissionError(errno.EACCES, "raw words")), self.assertRaises(ValueError) as why:
            B.read(self.path)
        said.append(str(why.exception))
        self.assertEqual([s.strip() for s in said], [
            "kirx board: Ideas must be a regular file, not a folder or a link", "Ideas is read-only. Nothing was saved",
            "The disk is full. Nothing was saved", "Could not save Ideas. Nothing was saved", "You cannot read this Ideas file"])

    def test_a_painter_that_gives_up_leaves_the_text(self):
        try:
            import kittymux_paint as dp
        except (ImportError, ValueError):
            self.skipTest("no painter here")
        view, size = B.Ideas(self.path, B.change(self.path, "add", text="Plan")).view(), types.SimpleNamespace(width=600, height=600, cell_height=20)
        pal = th.from_colors({"background": 0x0D1116, "foreground": 0xDCE0E5})
        png, hits = B.picture(view, size, pal)
        self.assertTrue(png.startswith(b"\x89PNG") and hits)
        with patch.object(dp.Painter, "text", side_effect=dp.Error("no")):
            self.assertIsNone(B.picture(view, size, pal))
        self.assertIsNone(B.picture(view, types.SimpleNamespace(width=90, height=600, cell_height=20), pal), "too narrow for one")

    def test_the_row_says_what_a_press_did_and_offers_to_go_there(self):
        claude, codex = B.Target(4, "claude", "40.1"), B.Target(5, "codex", "50.1")
        B.change(self.path, "add", text="Plan")
        model = B.Ideas(self.path, B.change(self.path, "add", text="More"), (claude, codex))
        for word, label in dict(put="In Claude's prompt", waiting="Claude is asking you", limited="Claude is at its limit",
                                look="Claude shows no prompt").items():
            with self.subTest(word):
                asked = []

                def send(dest, *what):
                    asked.append((dest, bool(what)))
                    model.answer(dest, word if what else "went")
                model.act("c", send)
                rows = model.view().buttons
                self.assertEqual([r[:2] for r in rows], [(label, "g"), ("Put in Codex's prompt", "x")])
                self.assertEqual(rows[0].detail, "Go there")
                self.assertLessEqual(len(label), len(B.PUT.format("Claude")))
                # The same press again pastes nothing more, and never goes there. After a refusal it asks again.
                model.act("c", send)
                model.act("enter", send)        # no button is selected
                model.button = 0
                model.act("enter", send)
                self.assertEqual(asked, [(claude, True)] * (1 if word == "put" else 3))
                self.assertEqual(model.view().buttons[0].label, label)
                model.act("g", send)
                self.assertEqual((asked[-1], model.offer), ((claude, False), None))
                # A click on the row goes there too, and any other key gives the row back.
                model.act("c", send)
                model.act("send", send, 0)
                self.assertEqual(asked[-1], (claude, False))
                model.act("c", send)
                model.act("up", send)
                self.assertEqual(model.view().buttons[0].label, "Put in Claude's prompt")
                before = len(asked)
                model.act("g", send)
                self.assertEqual(len(asked), before)

    def put(self, state, *, seen=True, bracketed=True, covered=False, agent="claude", chosen="claude", screen=None, text="One", go=False):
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
        boss = N(window_id_map={1: w}, set_active_window=Mock())
        look = lambda w: seen and scan._RT.verdicts.update({"1": {"state": state, "ts_scan": S.time.monotonic()}})
        with patch.object(S, "target", return_value=S.Target(1, agent) if agent else None), patch.object(scan, "poke", look), \
                patch.object(scan._RT, "verdicts", {"1": {"state": "idle", "ts_scan": S.time.monotonic() - 1}}):
            word = S.go(boss, "project", dest) if go else S.put(boss, "project", dest, text)
        # kitty leaves a window with any of these out of a saved session.
        self.assertEqual((w.actions_on_focus_change, w.actions_on_close, w.actions_on_removal), ([], [], []))
        w.write_to_child.assert_not_called()
        return word, [c.args[0] for c in w.paste_text.call_args_list], boss.set_active_window.called

    def test_put_pastes_once_and_never_presses_enter(self):
        for state in ("idle", "done", "working", "error"):
            self.assertEqual(self.put(state), ("put", ["One"], False))

    def test_put_holds_back_when_it_should(self):
        for state in ("waiting", "limited"):
            self.assertEqual(self.put(state), (state, [], False))
        for agent in (None, "codex"):
            self.assertEqual(self.put("idle", agent=agent), ("gone", [], False))
        for unsure in (dict(seen=False), dict(bracketed=False), dict(covered=True)):
            self.assertEqual(self.put("idle", **unsure), ("look", [], False))
        self.assertEqual(self.put(""), ("look", [], False))

    def test_a_press_moves_no_row(self):
        for n in range(30):
            B.change(self.path, "add", text=f"Idea {n}")
        dest = B.Target(1, "claude")
        model = B.Ideas(self.path, B.read(self.path), (dest, B.Target(2, "codex")), titles={1: "Checkout", 2: "Tests"})
        places = lambda cols: [h[:4] for h in B.cells(model.view(), cols, 24, len)[1] if h.key == "send"]
        for cols in range(12, 80):
            model.act("up", None)
            before = places(cols)
            for word in B.ROWS:
                model.answer(dest, word)
                self.assertEqual(places(cols), before, (cols, word))

    def test_going_there_needs_the_same_agent(self):
        self.assertEqual(self.put("idle", go=True), ("went", [], True))
        for agent in (None, "codex"):
            self.assertEqual(self.put("idle", go=True, agent=agent), ("gone", [], False))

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


class LastCheckTests(unittest.TestCase):
    """Faults independent readers found in the finished panel. Each test fails on the code they read."""
    setUp = IdeasTests.setUp
    press = IdeasTests.put

    def other_writer(self, *texts):
        """Another program appends these lines, one each time a save has read the file and not yet replaced it."""
        from unittest.mock import patch
        make, waiting = tempfile.mkstemp, list(texts)

        def between(*args, **kwargs):
            if waiting:
                text = waiting.pop(0)
                if isinstance(text, Exception):
                    raise text
                with self.path.open("a") as out:
                    out.write(text)
            return make(*args, **kwargs)
        return patch.object(tempfile, "mkstemp", between)

    def texts(self, path=None):
        return [i.text for i in B.read(path or self.path).ideas]

    def beside(self):
        return [p for p in self.root.iterdir() if p.name.startswith("ideas-")]

    def test_a_line_added_during_a_save_is_kept_and_so_is_ours(self):
        B.change(self.path, "add", text="One")
        B.change(self.path, "add", text="Two")
        with self.other_writer("- [ ] From vim\n", "a note\n"):
            B.change(self.path, "edit", 0, "One better")
        self.assertEqual(self.path.read_text(), "- [ ] One better\n- [ ] Two\n- [ ] From vim\na note\n")
        with self.other_writer("- [ ] Again\n"):
            B.change(self.path, "add", text="Mine")
        self.assertEqual((self.texts(), self.beside()), (["One better", "Two", "From vim", "Again", "Mine"], []))
        self.path.unlink()
        with self.other_writer("- [ ] Theirs\n"):
            B.change(self.path, "add", text="Mine")
        self.assertEqual((self.texts(), self.beside()), (["Theirs", "Mine"], []))

    def test_a_save_that_fails_changes_nothing(self):
        import errno
        B.change(self.path, "add", text="One")
        for last, said in ((OSError(errno.ENOSPC, ""), "The disk is full. Nothing was saved"),
                           ("- [ ] Third\n", "Another program is writing to Ideas. Nothing was saved")):
            start = self.path.read_text()
            with self.other_writer("- [ ] First\n", "- [ ] Second\n", last), self.assertRaises(ValueError) as why:
                B.change(self.path, "add", text="Mine")
            self.assertEqual(str(why.exception), said)
            theirs = "- [ ] First\n- [ ] Second\n" + (last if isinstance(last, str) else "")
            self.assertEqual((self.path.read_text(), self.beside()), (start + theirs, []))

    def test_a_save_that_is_killed_leaves_the_other_text_beside_the_list(self):
        B.change(self.path, "add", text="One")
        script = ("import os, sys; sys.path.insert(0, sys.argv[1]); import kittymux_board as B; from pathlib import Path\n"
                  "path, swap = Path(sys.argv[2]), B.swap\n"
                  "def killed(a, b):\n"
                  "    path.open('a').write('- [ ] Theirs\\n'); swap(a, b); os.kill(os.getpid(), 9)\n"
                  "B.swap = killed; B.change(path, 'add', text='Mine')")
        ran = subprocess.run([sys.executable, "-c", script, str(ROOT / "python"), str(self.path)])
        self.assertEqual(ran.returncode, -9)
        left, = self.beside()
        self.assertEqual((self.texts(), self.texts(left)), (["One", "Mine"], ["One", "Theirs"]))
        B.change(self.path, "add", text="Later")
        self.assertEqual((B.recovered(self.path), self.texts(left)), ([left.name], ["One", "Theirs"]))

    def test_a_file_rewritten_during_a_save_is_never_lost(self):
        from unittest.mock import patch
        swap = B.swap

        def saving(texts, action, *args):
            """Another editor puts a whole new file there before each swap."""
            def between(a, b):
                if texts:
                    (self.root / "theirs").write_text(texts.pop(0))
                    os.rename(self.root / "theirs", self.path)
                swap(a, b)
            with patch.object(B, "swap", between):
                return B.change(self.path, action, *args)
        real = B.ctypes.CDLL
        for library in (real, lambda *a, **k: object()):            # also where no such step exists
            with patch.object(B.ctypes, "CDLL", library):
                self.path.write_text("- [ ] One\n- [ ] Two\n")
                saving(["- [ ] New\n- [ ] One\n- [ ] Two b\n"], "tick", 0)
                self.assertEqual(self.path.read_text(), "- [ ] New\n- [x] One\n- [ ] Two b\n")
                with self.assertRaises(B.Changed):
                    saving(["- [ ] New\n"], "delete", 1)
                self.assertEqual((self.path.read_text(), self.beside()), ("- [ ] New\n", []))
        # Saved twice at the worst moments: one version is the list and the other is beside it, by name.
        with self.assertRaises(ValueError) as why:
            saving(["- [ ] Second\n", "- [ ] Third\n"], "add", 0, "Mine")
        kept, = self.beside()
        self.assertIn(kept.name, str(why.exception))
        self.assertEqual((self.path.read_text(), kept.read_text()), ("- [ ] Second\n", "- [ ] Third\n"))

    def test_without_an_atomic_exchange_nothing_is_overwritten(self):
        import errno
        from unittest.mock import patch
        rename, link = os.rename, os.link
        for theirs in ("- [ ] Theirs\n", None):
            self.path.write_text("- [ ] One\n")

            def between(a, b):
                rename(a, b)
                if a == self.path:                  # the list is away for a moment
                    if theirs is None:
                        raise KeyboardInterrupt     # killed there
                    self.path.write_text(theirs)
            with patch.object(B.ctypes, "CDLL", lambda *a, **k: object()), patch.object(os, "rename", between), \
                    self.assertRaises((ValueError, KeyboardInterrupt)) as why:
                B.change(self.path, "add", text="Mine")
            hold = B.recovered(self.path)[-1]
            self.assertEqual((self.root / hold).read_text(), "- [ ] One\n")
            if theirs:
                self.assertEqual(self.path.read_text(), theirs)
                self.assertIn(hold, str(why.exception))
            for p in self.beside():
                p.unlink()
        self.path.write_text("- [ ] One\n")
        with patch.object(B.ctypes, "CDLL", lambda *a, **k: object()), patch.object(os, "link", side_effect=OSError(errno.EPERM, "")), self.assertRaises(ValueError):
            B.change(self.path, "add", text="Mine")         # a disk without hard links
        self.assertEqual((self.path.read_text(), self.beside()), ("- [ ] One\n", []))

    def test_what_cannot_be_checked_is_kept_the_newest_five(self):
        import errno
        from unittest.mock import patch
        self.path.write_text("- [ ] One\n")
        cut = self.root / "ideas-recovered-0000.md"
        cut.write_text("- [ ] From a save that was cut short\n")
        with patch.object(B.fcntl, "fcntl", side_effect=OSError(errno.EINVAL, "")):
            for n in range(8):
                B.change(self.path, "add", text=f"Idea {n}")
        kept = sorted(p for p in self.beside() if p != cut)
        self.assertEqual([self.texts(p)[-1] for p in kept], [f"Idea {n}" for n in range(2, 7)])
        self.assertEqual(B.recovered(self.path), [cut.name])        # only that one is worth a word when Ideas opens

    def test_what_a_press_did_is_about_the_ideas_it_sent(self):
        B.change(self.path, "add", text="One")
        claude = B.Target(1, "claude")
        model = B.Ideas(self.path, B.change(self.path, "add", text="Two"), (claude,))
        sent = []

        def send(dest, *what):
            sent.append(what)
            model.answer(dest, "put")
        model.act("c", send)
        B.change(self.path, "add", text="Three")        # the same selection
        model.reload()
        self.assertEqual(model.offer, (claude, "put"))
        B.change(self.path, "tick", 1)
        model.reload()
        self.assertEqual((model.offer, model.note), (None, ""))
        model.act("c", send)
        self.assertEqual(len(sent), 2)

    def test_a_program_still_writing_is_waited_for(self):
        import threading
        self.path.write_text("- [ ] One\n")
        slow = self.path.open("a")
        slow.write("- [ ] Slow\n")
        timer = threading.Timer(.03, slow.close)
        timer.start()
        B.change(self.path, "add", text="Mine")
        timer.join()
        self.assertEqual(self.texts(), ["One", "Slow", "Mine"])
        with self.path.open("a"), self.assertRaises(ValueError) as why:
            B.change(self.path, "add", text="More")
        self.assertEqual(str(why.exception), "Another program is writing to Ideas. Nothing was saved")
        self.assertEqual((self.texts(), self.beside()), (["One", "Slow", "Mine"], []))

    def test_programs_that_append_all_the_time_lose_nothing(self):
        script = 'i=0; while [ $i -lt 400 ]; do echo "- [ ] $2 $i" >> "$1"; i=$((i+1)); done'
        self.path.touch()
        others = [subprocess.Popen(["sh", "-c", script, "sh", str(self.path), name]) for name in ("left", "right")]
        want = {f"{name} {i}" for name in ("left", "right") for i in range(400)}
        n = 0
        while any(p.poll() is None for p in others) or n < 20:
            try:
                B.change(self.path, "add", text=f"mine {n}")
                want.add(f"mine {n}")
            except ValueError:          # it says so, and then nothing of ours is there
                pass
            n += 1
        found = self.texts()
        self.assertEqual(len(found), len(set(found)))
        for left in self.beside():
            found += self.texts(left)
        self.assertEqual(want - set(found), set())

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
            self.assertIsNone(S.target(N(id=1, child=N(child_fd=fd), _kirx_closed=True), root))      # a closed pane that undo still keeps
            seen.append(found)
            os.close(fd)
            os.waitpid(pid, 0)
        self.assertEqual([(t.window, t.agent) for t in seen], [(1, "claude")] * 2)
        self.assertNotEqual(*seen)

    def test_one_letter_or_a_number_could_answer_a_menu(self):
        for text in ("y", "1", "42"):
            self.path.write_text(f"- [ ] {text}\n")
            with self.assertRaises(ValueError):
                B.paste(B.read(self.path), 0)

    def test_every_line_fits_and_every_click_lands_on_its_own_agent(self):
        for n in range(40):
            B.change(self.path, "add", text=f"Idea {n} with a few words")
        targets = (B.Target(1, "claude"), B.Target(2, "codex"))
        for offer in (None, (targets[1], "put")):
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
                            if cols >= 12:
                                for hit in (h for h in hits if h.key == "send" and "Tests" not in rows[h.y] and "Checkout" not in rows[h.y] and "Go there" not in rows[h.y]):
                                    self.assertIn(("Cl", "Co")[hit.index], rows[hit.y])
