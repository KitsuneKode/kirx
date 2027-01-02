"""Change notes: the ones in this repository are well formed, and tools/change_notes.py loses nothing when it moves them."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import change_notes as changes

GOOD = "### Fixed\n\n- **Find keeps its place.** Opening it twice\n  no longer scrolls.\n"
LOG = """# Changelog

## [Unreleased]

- **Loose.** An entry above every group.
- **Menus.** Sweeping draws only the newest row.

### Added

- Old entry, wrapped
  over two lines.
"""


class RealNotes(unittest.TestCase):
    def test_every_note_is_well_formed_and_the_changelog_is_not_edited_by_hand(self):
        self.assertEqual(changes.problems(), [])


class Format(unittest.TestCase):
    def test_a_good_note(self):
        self.assertEqual(changes.parse("find-place.md", GOOD), ("Fixed", "- **Find keeps its place.** Opening it twice\n  no longer scrolls."))

    def test_bad_notes_are_refused(self):
        bad = {
            "no heading": "- Entry.\n", "unknown heading": "### Sidebar\n\n- Entry.\n", "release heading": "## Fixed\n\n- Entry.\n",
            "bare kind": "Fixed\n\n- Entry.\n", "no empty line": "### Fixed\n- Entry.\n", "no newline at the end": "### Fixed\n\n- Entry.",
            "no entry": "### Fixed\n\n", "prose": "### Fixed\n\nEntry.\n", "two entries": "### Fixed\n\n- One.\n- Two.\n",
            "second group": "### Fixed\n\n- One.\n\n### Added\n\n- Two.\n", "unindented wrap": "### Fixed\n\n- One\ntwo.\n",
            "conflict markers": "### Fixed\n\n<<<<<<< HEAD\n- One.\n", "open code": "### Fixed\n\n- Run `kirx.\n",
            "open bold": "### Fixed\n\n- **Find. Works.\n", "too long": "### Fixed\n\n- " + "x" * changes.LONGEST + "\n",
        }
        for why, text in bad.items():
            with self.subTest(why), self.assertRaises(changes.Malformed):
                changes.parse("note.md", text)
        for name in ("Note.md", "my note.md", "note.txt", "a_b.md", "-a.md"):
            with self.subTest(name), self.assertRaises(changes.Malformed):
                changes.parse(name, GOOD)


class Repo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "changes").mkdir()
        (self.root / "changes/README.md").write_text("How to.\n")
        self.log = self.root / "CHANGELOG.md"
        self.log.write_text(LOG)

    def git(self, *args):
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        for who in ("AUTHOR", "COMMITTER"):
            env |= {f"GIT_{who}_NAME": "t", f"GIT_{who}_EMAIL": "t@example.invalid"}
        return subprocess.run(["git", *args], cwd=self.root, env=env, check=True, capture_output=True, text=True).stdout

    def commit(self, message="x"):
        self.git("add", "-A")
        self.git("commit", "-qm", message)

    def note(self, name, text=GOOD):
        (self.root / "changes" / name).write_text(text)

    def notes(self):
        return {p.name: p.read_text() for p in changes.note_files(self.root)}

    def run_tool(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            changes.main(args, self.root)
        return out.getvalue()


class Release(Repo):
    def test_no_notes_changes_nothing(self):
        self.assertEqual(changes.merged(self.root), LOG)
        self.assertIn("No unreleased", self.run_tool("show"))

    def test_show_and_preview_group_the_notes_and_keep_loose_entries_loose(self):
        self.note("b.md")
        self.note("a.md", "### Added\n\n- New.\n")
        want = "### Added\n\n- New.\n\n### Fixed\n\n- **Find keeps its place.** Opening it twice\n  no longer scrolls."
        self.assertEqual(self.run_tool("show"), want + "\n")
        self.assertEqual(self.run_tool("preview"), LOG.replace("### Added", want + "\n\n### Added"))
        self.assertEqual(self.log.read_text(), LOG)

    def test_release_moves_everything_and_deletes_the_notes(self):
        self.note("b.md")
        self.run_tool("release", "0.3.0", "--date", "2027-01-02")
        text = self.log.read_text()
        self.assertIn("## [Unreleased]\n\n## [0.3.0] - 2027-01-02\n\n- **Loose.**", text)
        self.assertEqual(sorted(changes.items(text)), sorted([*changes.items(LOG), changes.parse("b.md", GOOD)[1]]))
        self.assertEqual(self.notes(), {})
        self.assertTrue((self.root / "changes/README.md").exists())
        with self.assertRaises(SystemExit):                                   # nothing left to release
            self.run_tool("release", "0.3.1")
        self.note("c.md", "### Added\n\n- Later.\n")
        with self.assertRaises(SystemExit):                                   # the same version twice
            self.run_tool("release", "0.3.0")
        self.run_tool("release", "0.3.1", "--date", "2027-01-03")
        text = self.log.read_text()
        self.assertIn("## [0.3.1] - 2027-01-03\n\n### Added\n\n- Later.\n\n## [0.3.0] - 2027-01-02\n", text)

    def test_a_release_that_cannot_finish_changes_nothing(self):
        self.note("a.md")
        self.note("b.md", "### Added\n\n- Later.\n")
        notes, unlink = self.notes(), Path.unlink

        def refuse(path, *args, **kw):
            if path.name == "b.md":
                raise PermissionError(13, "no", str(path))
            unlink(path, *args, **kw)
        with mock.patch.object(Path, "unlink", refuse), self.assertRaises(OSError):
            changes.release("0.3.0", "2027-01-02", self.root)
        self.assertEqual(self.notes(), notes)
        self.assertEqual(self.log.read_text(), LOG)
        self.run_tool("release", "0.3.0")                                    # and it can be tried again

    def test_a_bad_note_stops_the_release_untouched(self):
        for name, text in (("bad.md", "Oops\n"), ("Misnamed.MD", GOOD)):
            self.note(name, text)
            for command in (("show",), ("preview",), ("release", "0.3.0")):
                with self.subTest(name, command=command), self.assertRaises(SystemExit):
                    self.run_tool(*command)
            self.assertEqual(self.log.read_text(), LOG)
            (self.root / "changes" / name).unlink()
        with self.assertRaises(SystemExit):
            self.run_tool("release", "next")

    def test_an_entry_added_by_hand_is_reported(self):
        self.log.write_text(LOG.replace("- **Loose", "- By hand.\n" * changes.OLD_ENTRIES + "- **Loose"))
        self.assertIn("convert", changes.problems(self.root)[0])
        self.log.write_text("# Changelog\n\n## [Unreleased]\n\n- By hand.\n\n## [0.3.0] - 2027-01-02\n\n- Old.\n")
        self.assertIn("convert", changes.problems(self.root)[0])              # after a release, one is too many


class Convert(Repo):
    def setUp(self):
        super().setUp()
        self.git("init", "-q", "-b", "main")
        self.commit()

    def branch(self, name, entry, start="main"):
        self.git("checkout", "-q", "-b", name, start)
        self.log.write_text(self.log.read_text().replace("- **Loose", entry + "\n\n- **Loose"))
        self.commit()

    def test_two_branches_that_clashed_merge_cleanly(self):
        self.branch("one", "- **First.** Find no longer\n  scrolls.")
        self.branch("two", "- **Second.** New.")
        with self.assertRaises(subprocess.CalledProcessError):                # the control: today they clash
            self.git("merge", "-q", "one")
        self.git("merge", "--abort")
        for name in ("one", "two"):
            self.git("checkout", "-q", name)
            self.run_tool("convert", "--base", "main")
            self.assertEqual(self.log.read_text(), LOG)
            self.commit()
        self.git("merge", "-q", "one")
        self.assertEqual(self.notes(), {"first.md": "### Fixed\n\n- **First.** Find no longer\n  scrolls.\n", "second.md": "### Added\n\n- **Second.** New.\n"})
        self.assertEqual(changes.problems(self.root), [])

    def test_a_stacked_branch_writes_its_parents_note_the_same(self):
        self.branch("one", "- **First.** New.")
        self.branch("two", "- **Second.** New.", "one")
        self.run_tool("convert", "--base", "main")
        self.commit()
        self.git("checkout", "-q", "one")
        self.run_tool("convert", "--base", "main")
        self.commit()
        self.git("merge", "-q", "two")
        self.assertEqual(sorted(self.notes()), ["first.md", "second.md"])
        self.assertEqual(self.log.read_text(), LOG)

    def test_edits_and_removals_of_old_entries_stay_and_nothing_is_lost_quietly(self):
        self.git("checkout", "-q", "-b", "edit")
        self.log.write_text("\n".join(LOG.replace("only the newest row", "the newest row, \\1").replace("- **Loose.** An entry above every group.\n", "")
                                      .split("\n")) + "\n### Agents\n\n- Brand new thing.\n")
        said = self.run_tool("convert", "--base", "main")
        self.assertIn("kept your edit", said)
        self.assertIn("still removes '- **Loose.**", said)
        self.assertIn("left out, not part of an entry: '### Agents'", said)
        self.assertEqual(self.log.read_text(), LOG.replace("only the newest row", "the newest row, \\1").replace("- **Loose.** An entry above every group.\n", ""))
        self.assertEqual(self.notes(), {"brand-new-thing.md": "### Added\n\n- Brand new thing.\n"})

    def test_a_rewritten_released_entry_stays_in_its_release(self):
        released = "\n## [0.2.0] - 2026-11-01\n\n### Added\n\n- **Search.** Look for a tab.\n"
        self.log.write_text(LOG + released)
        self.commit()
        self.branch("one", "- **First.** New.")
        corrected = released.replace("- **Search.** Look for a tab.", "- **Find anything.** Commands, folders and sessions are in one list.")
        self.log.write_text(self.log.read_text().replace(released, corrected))
        self.run_tool("convert", "--base", "main")
        self.assertEqual(self.log.read_text(), LOG + corrected)
        self.assertEqual(sorted(self.notes()), ["first.md"])

    def test_an_edit_leaves_an_entry_that_begins_the_same(self):
        short, long = "- **Menus.** Draw only the newest row.", "- **Menus.** Draw only the newest row. Escape also works."
        text = f"## [Unreleased]\n\n{short}\n{long}\n"
        self.assertEqual(changes.rewrite(text, short, "- **Menus.** New."), f"## [Unreleased]\n\n- **Menus.** New.\n{long}\n")
        self.assertEqual(changes.rewrite(text, short, None), f"## [Unreleased]\n\n{long}\n")

    def test_it_never_overwrites_a_note_and_refuses_conflict_markers(self):
        self.branch("one", "- **First.** New.")
        self.note("first.md")
        with self.assertRaises(SystemExit):
            self.run_tool("convert", "--base", "main")
        self.assertEqual(self.notes(), {"first.md": GOOD})
        self.assertIn("First", self.log.read_text())
        self.log.write_text("<<<<<<< HEAD\n" + LOG)
        with self.assertRaises(SystemExit):
            self.run_tool("convert", "--base", "main")


if __name__ == "__main__":
    unittest.main()
