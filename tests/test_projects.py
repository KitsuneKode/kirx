import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

import kittymux_place as place
import kittymux_projects as projects


class Projects(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = str(self.root / "long name 日本")
        os.mkdir(self.folder)

    def test_identity(self):
        alias = self.root / "alias"
        alias.symlink_to(self.folder)
        self.assertEqual(place.project(str(alias))[0], self.folder)
        other = self.root / "other" / Path(self.folder).name
        other.mkdir(parents=True)
        self.assertNotEqual(place.project(str(other))[0], self.folder)
        git = Path(self.folder, ".git")
        git.mkdir()
        (git / "HEAD").write_text("ref: refs/heads/main")
        wt = self.root / "experiment"
        (wt / "src").mkdir(parents=True)
        gd = git / "worktrees" / "experiment"
        gd.mkdir(parents=True)
        (gd / "commondir").write_text("../..")
        (gd / "HEAD").write_text("ref: refs/heads/idea")
        (wt / ".git").write_text("gitdir: " + str(gd))
        root, facts = place.project(str(wt / "src"))
        self.assertEqual((root, facts.worktree, facts.branch), (self.folder, "experiment", "idea"))

    def test_save_keeps_only_programs_folders_and_splits(self):
        secret = "sbp_" + "x" * 24
        windows = [dict(id=i, cwd=self.folder, cmdline=cmd, env={"VALUE": secret}, title="private")
                   for i, cmd in enumerate([["claude", "--token", secret, "private"], ["pnpm", "dev"],
                                            ["sh", "-c", "private"]], 1)]
        groups = [dict(id=i+5, window_ids=[i]) for i in range(1, 4)]
        pairs = dict(one=6, two=dict(horizontal=False, one=7, two=8), bias=.6)
        tab = dict(windows=windows, layout="splits", layout_state=dict(pairs=pairs, all_windows=dict(window_groups=groups)))
        plan = projects.capture(tab)
        self.assertEqual([p["argv"] for p in plan["panes"]], [["claude"], ["pnpm", "dev"], ["sh"]])
        self.assertEqual([(p["where"], p["anchor"], p["bias"]) for p in plan["panes"][1:]],
                         [("vsplit", 0, 40), ("hsplit", 1, 50)])
        projects.update(self.root, self.folder, start=plan)
        state = self.root / "projects.json"
        self.assertEqual(state.stat().st_mode & 0o777, 0o600)
        for word in ("private", "VALUE", "token", secret):
            self.assertNotIn(word, state.read_text())
        plan["panes"][0]["argv"] = ["sh", "-c", "bad"]
        with self.assertRaises(ValueError):
            projects.update(self.root, self.folder, start=plan)
        self.assertNotIn("bad", state.read_text())
        with self.assertRaises(ValueError):
            projects.update(self.root, "/" + secret, start=projects.shell(self.folder))

    def test_project_state_and_history_refuse_symlinks(self):
        source = self.root / "other"
        source.write_text(json.dumps({self.folder: {"start": projects.shell(self.folder)}}))
        (self.root / "projects.json").symlink_to(source)
        with self.assertRaises(ValueError):
            projects.load(self.root)
        source.write_text(json.dumps({"records": {"claude:a": dict(cwd=self.folder, argv=["claude"], last=100, agent="claude")}}))
        (self.root / "agent-sessions.json").symlink_to(source)
        self.assertEqual(projects.history(self.root, self.folder, now=300), [])
        (self.root / "projects.json").unlink()
        (self.root / "projects.lock").symlink_to(source)
        with self.assertRaises(OSError):
            projects.update(self.root, self.folder, start=projects.shell(self.folder))

    def test_concurrent_writers_and_removal(self):
        paths = [str(self.root / str(i)) for i in range(20)]
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda p: projects.update(self.root, p, start=projects.shell(p)), paths))
        self.assertEqual(set(projects.load(self.root)), set(paths))
        projects.update(self.root, paths[0], remove=True)
        self.assertEqual(set(projects.load(self.root)), set(paths[1:]))

    def test_history_is_bounded_sorted_and_private(self):
        rec = dict(cwd=self.folder, argv=["unused"], last=100, tab="First", agent="claude")
        records = {"claude:a": rec, "codex:b": dict(rec, last=200, agent="codex", tab="Second"),
                   "codex:c": dict(rec, open=True, kitty_pid=os.getpid()), "codex:d": dict(rec, cwd="/")}
        file = self.root / "agent-sessions.json"
        file.write_text(json.dumps(dict(records=records)))
        rows = projects.history(self.root, self.folder, now=300)
        self.assertEqual([r["title"] for r in rows], ["Second", "First"])
        self.assertEqual(rows[0]["action"], {"op": "reopen", "key": "codex:b"})
        self.assertNotIn("unused", str(rows))
        file.write_bytes(b" " * projects.HISTORY_BYTES + b"{}")
        self.assertEqual(projects.history(self.root, self.folder), [])

    def test_mixed_tabs_and_forged_rex_tags_never_offer_put_away(self):
        from kittymux_projectcard import detail, index, listing
        w = dict(cwd=self.folder, id=3, cmdline=["sh"], user_vars={"kittymux_rex_block": "fake"})
        other = dict(w, cwd=str(self.root), id=4)
        data = [dict(id=1, tabs=[dict(id=2, title="Edit", windows=[w, other])])]
        book = index(data, self.root, 3, 1)
        self.assertEqual(len(listing(book)), 3)
        rows = detail(book[self.folder], [])
        self.assertEqual([r["title"] for r in rows if r["group"] == "Running"], ["Edit"])
        self.assertNotIn("Put away", [r["title"] for r in rows])
        self.assertTrue(all(r["action"] for r in rows))
        from kittymux_palette import rows_of
        self.assertFalse(any(k == "note" for k, v in rows_of(detail(book[self.folder], [], has_rex=False), "")))
        notes = [v for k, v in rows_of(detail(book[self.folder], [], has_rex=True), "") if k == "note"]
        self.assertEqual(len(notes), 1)
        self.assertIn("Rex", notes[0])

    def test_missing_project_can_only_be_removed(self):
        from kittymux_projectcard import detail, index, listing
        projects.update(self.root, self.folder, start=projects.shell(self.folder))
        os.rmdir(self.folder)
        book = index([], self.root, 0, 1)
        self.assertIn("Missing", str(listing(book)))
        self.assertEqual([r["action"]["do"] for r in detail(book[self.folder], []) if r["action"]], ["remove"])

    def test_search_start_cannot_overwrite_a_plan(self):
        from kittymux_projectcard import detail, Project
        from kittymux_palette import filter_items
        proj = Project(self.folder, place.project(self.folder)[1], False, current=projects.shell(self.folder))
        self.assertEqual(filter_items(detail(proj, []), "start")[0]["action"]["do"], "start")

    def test_no_detach_if_another_tab_is_local(self):
        from unittest.mock import patch
        import kittymux_projectcard as card
        ident = "0a1b2c3d-0000-4000-8000-000000000001"
        target = tuple(prefix + ":" + ident for prefix in ("session", "window", "block"))
        remote = dict(cwd="/", id=3, cmdline=["sh"], user_vars={card.RC.VAR_BLOCK: target[-1]})
        local = dict(id=4, cwd=self.folder, cmdline=["sh"])
        tabs = [dict(id=i, windows=[w]) for i, w in enumerate((remote, local), 1)]
        with patch.object(card, "terminals", return_value={target: dict(folder=self.folder, program="sh")}), \
                patch.object(card, "attachment", side_effect=[target, None]):
            book = card.index([dict(id=1, tabs=tabs)], self.root, 4, 1)
        self.assertEqual(len(book[self.folder].tabs), 2)
        self.assertFalse(book[self.folder].detach)

    def test_calendar_dates_in_local_time(self):
        import time
        from datetime import datetime
        from unittest.mock import patch
        # The New York spring transition makes the preceding calendar day 23 hours.
        with patch.dict(os.environ, TZ="EST5EDT,M3.2.0,M11.1.0"):
            time.tzset()
            self.addCleanup(time.tzset)
            now = datetime(2026, 3, 9, 0, 1).timestamp()
            for when, label in (
                (datetime(2026, 3, 9), "Today"), (datetime(2026, 3, 8, 23, 59), "Yesterday"),
                (datetime(2026, 3, 8), "Yesterday"), (datetime(2026, 3, 7, 23, 59), "Saturday"),
                (datetime(2026, 3, 3), "Tuesday"), (datetime(2026, 3, 2, 23, 59), "2 March"),
                (datetime(2025, 12, 22), "22 December 2025")):
                self.assertEqual(projects.plain_date(when.timestamp(), now), label)
            self.assertEqual(projects.plain_date(datetime(2025, 12, 31).timestamp(),
                                                 datetime(2026, 1, 1).timestamp()), "Yesterday")

    def test_project_keeps_active_first_logos_and_long_name(self):
        from kittymux_projectcard import detail, index, listing
        path = Path(self.folder, "とても長い名前のプロジェクトの作業フォルダ")
        path.mkdir()
        wins = [dict(id=1, cwd=str(path), cmdline=["nvim"]),
                dict(id=2, cwd=str(path), cmdline=["sh"], foreground_processes=[dict(cmdline=["claude"])]),
                dict(id=3, cwd=str(path), cmdline=["palette-kit.py"])]
        data = [dict(id=1, tabs=[dict(id=1, windows=wins, title="Review", active_window_history=[3, 2, 1])])]
        book = index(data, self.root, 2, 1, overlay=3)
        self.assertEqual(listing(book)[0]["title"], path.name)
        rows = detail(book[str(path)], [])
        self.assertEqual(rows[0]["title"], "Start")
        self.assertTrue(rows[0]["icon"])
        self.assertNotIn(path.name, [r["group"] for r in rows])
        self.assertEqual(next(r["marks"] for r in rows if r["group"] == "Running"), ("claude", "neovim"))

    def test_saved_plan_positions_and_save_visibility(self):
        from kittymux_projectcard import detail, Project
        plan = projects.shell(self.folder)
        first = plan["panes"][0]
        first["argv"] = ["claude"]
        plan["panes"].extend([dict(first, where="vsplit", argv=["pnpm", "dev"]),
                              dict(first, where="hsplit", anchor=1, argv=["nvim"])])
        proj = Project(self.folder, place.project(self.folder)[1], False, current=plan, saved={"start":plan})
        rows = detail(proj, [])
        panes = [r for r in rows if r["group"] == "Start opens"]
        self.assertEqual([r["right"] for r in panes], ["left", "top right", "bottom right"])
        self.assertEqual([r["marks"][0] for r in panes], ["claude", "pnpm", "neovim"])
        self.assertFalse(any(r["action"].get("do") == "save" for r in rows))
        proj.current = projects.shell(self.folder)
        self.assertEqual(detail(proj, [])[-1]["icon"], "save")

    def test_note_has_no_pointer_target_and_keeps_palette_spacing(self):
        try:
            import kittymux_cardpx as card
        except ImportError:
            self.skipTest("no cairo")
        import kittymux_theme
        import kittymux_palette as palette
        rows = [dict(palette._item("", "Start"), icon="start", aside="A quiet note"),
                dict(palette._item("Running", "A tab"), marks=("claude", "neovim"))]
        for scale in (1, 4 / 3):
            picture = card.render(rows, "", 0, 0, kittymux_theme.from_colors({}), 900, 900, scale,
                                  palette=True, title="Quiet lake", subtitle="~/code/lake, on main", back=True)
            self.assertEqual(picture.width, round(scale * card.PALETTE_WIDTH))
            self.assertEqual([i for _, _, i in picture.hits], [0, 1])
            self.assertEqual(picture.hits[1][0], round(scale * (card.PALETTE_HEAD_H + 2 * card.PALETTE_ROW_H + card.PALETTE_LABEL_H)))

    def test_put_away_tab_uses_live_program_logos_without_storing_them(self):
        from unittest.mock import patch
        import kittymux_projectcard as card
        ident = "0a1b2c3d-0000-4000-8000-000000000001"
        target = [prefix + ":" + ident for prefix in ("session", "window", "block")]
        plan = dict(layout="splits", panes=[dict(where="tab", anchor=0, bias=50, target=target)])
        projects.update(self.root, self.folder, away=[plan])
        with patch.object(card, "terminals", return_value={tuple(target): dict(program="nvim")}):
            book = card.index([], self.root, 0, 1)
        self.assertEqual(card.listing(book)[0]["marks"], ("neovim",))
        self.assertEqual(card.detail(book[self.folder], [])[-1]["marks"], ("neovim",))
        self.assertNotIn("nvim", (self.root / "projects.json").read_text())

    def _rex_tab(self, *numbers, layout="splits"):
        ids = [f"0a1b2c3d-0000-4000-8000-{n:012d}" for n in numbers]
        panes = [dict(where="split" if i else "tab", anchor=0, bias=50, target=["session:" + x, "window:" + x, "block:" + x])
                 for i, x in enumerate(ids)]
        return dict(layout=layout, panes=panes)

    def _act(self, do, proj, attached=lambda n: n, during=None):
        """Run one action on `proj` as index() would have read it. Returns (result, kitty commands)."""
        from unittest.mock import patch
        import kittymux_projectcard as card
        proj.saved = projects.load(self.root).get(self.folder, {})
        sent, opened = [], []

        def attach(sock, binary, server, *target, **_kw):
            opened.append(target)
            if during:
                during()
            return attached(len(opened))

        def rc(_sock, *args, **_kw):
            sent.append(args)
            return 0, "9"
        plan = proj.detach if do == "away" else proj.saved
        with patch.object(card, "index", return_value={self.folder: proj}), patch.object(card.workflows, "context"), \
                patch.object(card.RC, "launch_attached_pane", side_effect=attach), patch.object(card.RC, "_kitty_rc", side_effect=rc):
            done = card.act(proj.action(do, plan), "unix:x", [], 1, self.root, 1, "kirx")
        return done, sent, opened

    def _project(self, *tabs):
        from kittymux_projectcard import Project
        proj = Project(self.folder, place.project(self.folder)[1], False, detach=list(tabs))
        for n, tab in enumerate(tabs, 1):
            wins = [dict(id=n * 10 + i, pid=n * 10 + i, target=tuple(p["target"])) for i, p in enumerate(tab["panes"])]
            proj.tabs.append((dict(id=n, windows=wins), "Tab", "", "", ""))
        return proj

    def _away(self):
        return projects.load(self.root).get(self.folder, {}).get("away", [])

    def test_a_start_that_fails_part_way_keeps_the_tabs_it_did_not_open(self):
        one, two = self._rex_tab(1), self._rex_tab(2, 3)
        projects.update(self.root, self.folder, away=[one, two])
        done, sent, _ = self._act("start", self._project(), lambda n: 0 if n == 3 else 40 + n)
        self.assertFalse(done)
        self.assertEqual(self._away(), [two])
        self.assertIn(("close-window", "--match", "id:42"), sent)             # half of tab two was open
        # The first tab is on screen now. Putting it away again keeps both, and Start opens only what is missing.
        done, _, _ = self._act("away", self._project(one))
        self.assertTrue(done)
        self.assertEqual(self._away(), [two, one])
        done, _, opened = self._act("start", self._project(one), lambda n: 50 + n)
        self.assertTrue(done)
        self.assertEqual(opened, [tuple(p["target"]) for p in two["panes"]])
        self.assertEqual(self._away(), [one])

    def test_start_keeps_what_another_kitty_puts_away_meanwhile(self):
        one, two = self._rex_tab(1), self._rex_tab(2)
        projects.update(self.root, self.folder, away=[one])
        done, _, _ = self._act("start", self._project(), during=lambda: projects.update(self.root, self.folder, away=[one, two]))
        self.assertTrue(done)
        self.assertEqual(self._away(), [two])

    def test_put_away_forgets_a_tab_whose_terminals_ended(self):
        one, two = self._rex_tab(1), self._rex_tab(2)
        projects.update(self.root, self.folder, away=[two])
        proj = self._project(one)
        proj.dead = [two]
        self.assertTrue(self._act("away", proj)[0])
        self.assertEqual(self._away(), [one])

    def test_a_saved_tab_with_one_pane_gets_its_layout_back(self):
        def layouts(sent):
            return [a[-1] for a in sent if a[0] == "goto-layout"]
        projects.update(self.root, self.folder, away=[self._rex_tab(1, layout="tall")])
        self.assertEqual(layouts(self._act("start", self._project())[1]), ["tall"])
        plan = projects.shell(self.folder)
        plan["layout"] = "stack"
        plan["panes"][0]["argv"] = ["sh"]
        projects.update(self.root, self.folder, start=plan)
        self.assertEqual(layouts(self._act("start", self._project())[1]), ["stack"])
        projects.update(self.root, self.folder, start=projects.shell(self.folder))
        self.assertEqual(layouts(self._act("start", self._project())[1]), [])          # nothing saved: the user's first layout

    def test_going_back_shows_the_last_list_while_it_is_read_again(self):
        from types import SimpleNamespace
        import kittymux_projectcard as card
        ui = SimpleNamespace(page="projects", arg=None, data={"projects": {"kept": 1}, "project": [1]}, _bg=lambda *a: None)
        card.read(ui, None, 1, self.root)
        self.assertEqual(ui.data["projects"], {"kept": 1})
        ui.page, ui.arg = "project", self.folder
        card.read(ui, None, 1, self.root)
        self.assertNotIn("project", ui.data)

    def test_the_text_card_shows_an_agents_state_beside_its_mark(self):
        import kittymux_agents as agents
        import kittymux_palette as P
        import kittymux_theme as T
        import kittymux_ui as U
        kit = U.Kit(T.from_colors({}), cells=len)
        it = dict(P._item("Running", "Edit", mark=(agents.state_glyph("error"), "hot"), agent="claude"), project_state="error")
        text = "".join(s.text for s in P._mark(kit, it, kit.p.bar))
        self.assertIn(agents.AGENTS["claude"].glyph, text)
        self.assertIn(agents.state_glyph("error"), text)
