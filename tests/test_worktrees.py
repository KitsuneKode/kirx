"""Worktrees kirX makes, puts in the Trash and brings back. Real repositories with sample content, a Trash in a synthetic home.

Everything goes through the command, as a person would use it, so the fault tests also run against an older copy of the code."""
import contextlib
import errno
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fanout import GitCase, GIT, sh
from kirx_cli import projects
import kittymux_copies as copies
import kittymux_trash as trash
import kittymux_worktrees as trees

GIT = [*GIT, "-c", "protocol.file.allow=always"]
SEEN = None        # While a list: every deletion, truncation and program the feature under test asks for.
MINE = threading.get_ident()       # Other tests leave threads behind that run programs of their own.


def _watch(event, args):
    if SEEN is None or threading.get_ident() != MINE:
        return
    if event in ("os.remove", "os.rmdir", "shutil.rmtree", "os.truncate"):
        at = f"/proc/self/fd/{args[1]}" if event == "os.remove" and args[1] != -1 else None
        SEEN.append((event, os.path.join(os.readlink(at), args[0]) if at else os.fspath(args[0])))
    elif event == "os.rename" and os.path.lexists(args[1]):
        SEEN.append(("replace", os.fspath(args[1])))
    elif event == "open" and args[2] and args[2] & os.O_TRUNC and isinstance(args[0], (str, bytes)) and os.path.isfile(args[0]):
        SEEN.append(("truncate", os.fspath(args[0])))
    elif event == "subprocess.Popen":
        SEEN.append(("run", [os.fsdecode(a) for a in args[1]]))


sys.addaudithook(_watch)
HARMLESS = {"remote", "rev-list", "rev-parse", "cat-file", "for-each-ref", "ls-files", "check-ignore", "show-ref", "check-ref-format", "symbolic-ref", "update-ref"}


def harmful(seen, state):
    """What is left after kirX's own small files: its copy list, its .trashinfo notes, its notes in git's record and its private copy folder."""
    own = re.compile(re.escape(state) + r"/|.*/\.?Trash(-\d+)?(/\d+)?/info/[^/]+\.trashinfo$"
                     r"|.*/\.git/worktrees/[^/]+/(locked|gitdir|kirx\.json|kirx-\w+|tmp\w+)$|.*/\.kirx-copying-\w+$")
    bad = []
    for what, arg in seen:
        if what == "run":
            words = [w for i, w in enumerate(arg) if not w.startswith("-") and arg[i - 1] != "-c"]
            fine = words[0] == "git" and (words[1] in HARMLESS or words[1:3] == ["worktree", "add"] and not {"-f", "--force"} & set(arg))
            if not fine and not (words[0] == "cp" and "/.kirx-copying-" in arg[-1] and "--remove-destination" not in arg):
                bad.append(arg)
        elif not own.match(os.fsdecode(arg)):
            bad.append((what, arg))
    return bad


class Case(GitCase):
    def setUp(self):
        super().setUp()
        self.root, self.home = Path(self.repo), Path(self.t, "home")
        self.files = self.home / "share/Trash/files"
        context = patch.dict(os.environ, HOME=str(self.home), XDG_DATA_HOME=str(self.home / "share"), GIT_CONFIG_GLOBAL="/dev/null")
        context.start()
        self.addCleanup(context.stop)
        (self.root / ".git/info/exclude").write_text(".env\ndeps/\ncache/\n-flag\nlocal/\nnode_modules/\n")
        for name, text in {".env": "sample", "deps/$(touch surprise)": "sample", "-flag": "", "sub/c.txt": "c\n"}.items():
            self.write(name, text)
        (self.root / ".env").chmod(0o600)
        sh(GIT + ["add", "sub"], self.repo)
        sh(GIT + ["commit", "-qm", "sub"], self.repo)

    def write(self, name, text, root=None):
        path = Path(root or self.root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def git(self, cwd, *args, data=None, ok=True, **env):
        out = subprocess.run([*GIT, *args], cwd=cwd, input=data, capture_output=True, text=True, env={**os.environ, **env})
        self.assertFalse(ok and out.returncode, out.stderr)
        return out.stdout.strip()

    def commit(self, tree, name, text="text\n"):
        self.write(name, text, tree)
        self.git(tree, "add", "-A")
        self.git(tree, "commit", "-qm", name)
        return self.git(tree, "rev-parse", "HEAD")

    # ── the command ───────────────────────────────────────────────────────────
    def refs(self, repo):
        """{(checkout, ref): (object, what it points at)} of the project and of every worktree's own refs."""
        found = {}
        for where in (Path(repo, ".git"), *Path(repo, ".git/worktrees").glob("*")):
            out = subprocess.run(["git", f"--git-dir={where}", "for-each-ref", "--format=%(refname) %(objectname) %(symref)"], cwd="/", capture_output=True, text=True).stdout
            found.update(((where.name, name), rest) for name, *rest in map(str.split, out.splitlines()))
        return found

    def command(self, *args, windows=(), closed=(), seen=None, answer="", tty=True, cwd=None, closing=lambda: None, ended=lambda *_: True, unseen=tuple):
        """Every call into the feature goes through here, and none may delete anything of a person's. Returns (code, text, programs, questions)."""
        global SEEN
        out, ran = io.StringIO(), []
        here = dict(id=9, pid=9, cwd="/", foreground_processes=[])
        data = [dict(id=1, tabs=[dict(id=1, windows=[here, *windows])])]

        self.ended = []

        def run(argv, *_):
            ran.append(argv)
            closing()
            return int(any(f"id:{w['id']} and " in str(argv[-1]) for w in closed or ())), "7"      # kitty itself does not find a closed one
        refs = self.refs(cwd or self.repo)
        if seen and hasattr(projects, "agents"):        # What the scanner last saw. Only older copies of the code ask.
            load = patch.object(projects.agents, "load_panes", return_value=seen)
            load.start()
            self.addCleanup(load.stop)
        with (patch.object(projects.kept, "alone", side_effect=lambda: list(unseen())), patch.object(projects, "STATE", self.state), patch.object(projects, "_own_kitty_socket", return_value="mock-1"), patch.object(projects, "_ls", return_value=data),
              patch.object(projects, "_ended", side_effect=ended, create=True),
              patch.object(projects, "_run", side_effect=run), patch.object(projects.undo, "panes", return_value=closed),
              patch.object(projects.undo, "end", side_effect=lambda _sock, *pane: self.ended.append(pane) or True),
              patch.object(projects, "_ask", **({"return_value": answer} if isinstance(answer, str) else {"side_effect": answer})) as ask, patch.object(projects.sys, "stdin", SimpleNamespace(isatty=lambda: tty)),
              patch.object(projects.shutil, "which", side_effect=lambda name: "/bin/" + name), patch.dict(os.environ, KITTY_WINDOW_ID="9"),
              patch.object(projects.os, "getcwd", return_value=str(cwd or self.repo)), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out)):
            SEEN = []
            try:
                code = projects.project_cmd(["worktree", *map(str, args)])
            finally:
                seen, SEEN = SEEN, None
        now = self.refs(cwd or self.repo)
        self.assertEqual({ref: now.get(ref) for ref in refs}, refs, "a ref that was there is gone or moved")
        if getattr(self, "guard", True):
            self.assertEqual(harmful(seen, self.state), [])
        return code, out.getvalue(), ran, [call.args[0] for call in ask.call_args_list]

    def do(self, *args, **more):
        code, out, *_ = self.command(*args, **more)
        self.assertEqual(code, 0, out)
        return out

    def refused(self, why, *args, code=1, **more):
        got, out, *_ = self.command(*args, **more)
        self.assertEqual(got, code, out)
        self.assertRegex(out, why)
        return out

    def make(self, name="lake", *base):
        self.do("new", name, "codex", *base)
        return self.root / ".worktrees" / name.replace("/", "-")

    def away(self, name="lake"):
        old = set(self.files.glob("*"))
        self.do("put-away", name, "--yes")
        return (set(self.files.glob("*")) - old).pop()

    def back(self, name="lake", **more):
        return Path(self.do("restore", name, **more).strip().split(" is back in ")[1])

    # ── what a person and git still have ──────────────────────────────────────
    def view(self, tree):
        """All a person can see: names, kinds, modes, contents, links, and what git says."""
        seen, top = {}, os.fsencode(str(tree))
        for root, dirs, names in os.walk(top):
            for name in dirs + names:
                path = os.path.join(root, name)
                mode = os.lstat(path).st_mode
                seen[os.path.relpath(path, top)] = (mode, os.readlink(path) if stat.S_ISLNK(mode) else Path(os.fsdecode(path)).read_bytes() if stat.S_ISREG(mode) else "")
        return seen, self.git(tree, "status", "--porcelain=v2", "--branch", "--ignored", "-uall").replace(str(tree), "TREE")

    def admin(self, tree):
        return Path(self.git(tree, "rev-parse", "--absolute-git-dir"))

    def reach(self, tree):
        """Every object this checkout's refs, index, reflog and stopped operations lead to."""
        admin = self.admin(tree)
        ids = self.git(tree, "rev-list", "--objects", "--all", "--reflog", "--indexed-objects", "HEAD").split("\n")
        for path in admin.rglob("*"):
            if path.is_file() and path.name != "index":
                ids += re.findall(r"\b[0-9a-f]{40}\b", path.read_bytes().decode("latin1"))
        rows = self.git(self.repo, "cat-file", "--batch-check", data="".join(i.split()[0] + "\n" for i in ids if i)).split("\n")
        return {row.split()[0] for row in rows if not row.endswith("missing")}

    def year(self):
        """What git does on its own in a year, at once."""
        self.git(self.repo, "reflog", "expire", "--expire=now", "--expire-unreachable=now", "--all")
        self.git(self.repo, "worktree", "prune", "--expire=now")
        self.git(self.repo, "gc", "-q", "--prune=now")

    def missing(self, ids):
        return [r for r in self.git(self.repo, "cat-file", "--batch-check", data="\n".join(ids) + "\n").split("\n") if r.endswith("missing")]

    def assertTidy(self):
        self.assertEqual([p for p in self.root.glob(".git/worktrees/*/locked") if p.read_text().startswith("Put away")], [])
        for info in self.home.rglob("*.trashinfo"):
            self.assertTrue(Path(info.parent.parent, "files", info.stem).exists(), info)

    def round_trip(self, tree, name=None):
        before, ids = self.view(tree), self.reach(tree)
        there = self.away(name or tree.name)
        self.assertFalse(tree.exists())
        self.year()
        self.assertEqual(self.missing(ids), [])
        self.assertEqual(self.back(name or tree.name), tree)
        self.assertFalse(there.exists())
        self.assertEqual(self.view(tree), before)
        self.year()         # In place again the reflog no longer helps, and git in the main checkout ignores refs/worktree here.
        self.assertEqual(self.missing(ids), [])
        self.assertTidy()


class Worktrees(Case):
    # ── nothing is lost ───────────────────────────────────────────────────────
    def test_the_watch_sees_a_deletion(self):
        global SEEN
        mine = self.write("mine", "text")
        for run in (lambda: os.unlink(mine), lambda: shutil.rmtree(self.root / "deps"), lambda: open(self.root / "a.txt", "w").close(),
                    lambda: os.replace(self.root / "-flag", self.root / ".env"), lambda: self.git(self.repo, "clean", "-n")):
            SEEN = []
            try:
                run()
            finally:
                seen, SEEN = SEEN, None
            self.assertTrue(harmful(seen, self.state), seen)
        self.git(self.repo, "tag", "safety")
        self.make()
        real = trees._keep
        for gone in (lambda: self.git(self.repo, "tag", "-d", "safety"), lambda: self.git(self.repo, "update-ref", "refs/tags/safety", "HEAD~1")):
            with patch.object(trees, "_keep", side_effect=lambda *a: (gone(), real(*a))), self.assertRaisesRegex(AssertionError, "gone or moved"):
                self.command("put-away", "lake")
            self.back()
            self.git(self.repo, "tag", "-f", "safety")

    def test_every_kind_of_work_comes_back_after_a_year(self):
        def selected(tree):        # The copy is the last one.
            (self.root / ".env").unlink()
            self.write(".env", "edited", tree)

        def reset(tree):
            self.commit(tree, "gone")
            self.git(tree, "reset", "-q", "--hard", "HEAD~1")

        def amended(tree):
            self.commit(tree, "first")
            self.git(tree, "commit", "-q", "--amend", "-m", "second")

        def detached(tree):
            self.git(tree, "checkout", "-q", "--detach")
            self.commit(tree, "only")

        def index(tree):
            self.write("staged", "staged", tree)
            self.git(tree, "add", "staged")
            self.write("staged", "then edited", tree)

        def hidden(tree):
            self.git(tree, "update-index", "--skip-worktree", "a.txt")
            self.write("a.txt", "hidden", tree)

        def odd(tree):
            (tree / "local").mkdir()
            Path(os.fsdecode(os.fsencode(tree) + b"/local/\xff\n")).write_text("odd")
            os.mkfifo(tree / "local/pipe")
            (tree / "local/out").symlink_to(self.t)
            (tree / "local").chmod(0o500)
            self.addCleanup(lambda: [p.chmod(0o700) for p in Path(self.t).rglob("local")])

        def clone(tree):
            self.git(self.t, "clone", "-q", self.repo, str(tree / "deps/inner"))
            self.commit(tree / "deps/inner", "only here")
            self.git(self.t, "clone", "-q", "--bare", self.repo, str(tree / "deps/store.git"))

        self.do("files", ".env")
        for kind in (selected, reset, amended, detached, index, hidden, odd, clone):
            with self.subTest(kind=kind.__name__):
                tree = self.make(kind.__name__)
                kind(tree)
                self.round_trip(tree)
        refs = self.git(self.repo, "for-each-ref", "refs/kirx")
        self.round_trip(self.make("plain"))
        self.assertEqual(self.git(self.repo, "for-each-ref", "refs/kirx"), refs)        # Nothing to keep, so no ref.

    def test_a_stopped_operation_goes_on_after_the_restore(self):
        def rebase(tree):
            for name in "xyz":
                self.commit(tree, name)
            self.git(tree, "rebase", "-i", "HEAD~2", GIT_SEQUENCE_EDITOR="sed -i 1s/pick/edit/")
            return lambda: self.git(tree, "rebase", "--continue") or self.assertTrue((tree / "z").exists())

        def merge(tree):
            self.git(self.repo, "checkout", "-qb", "other")
            self.commit(self.repo, "other.txt")
            self.git(self.repo, "checkout", "-q", "main")
            self.write("a.txt", "not committed\n", tree)
            self.git(tree, "merge", "-q", "--autostash", "--no-commit", "--no-ff", "-s", "ours", "other", ok=False)
            self.assertNotEqual((tree / "a.txt").read_text(), "not committed\n")
            return lambda: self.git(tree, "merge", "--abort") or self.assertEqual((tree / "a.txt").read_text(), "not committed\n")

        def mail(tree):
            patch_ = ("From 1 Mon Sep 17 00:00:00 2001\nFrom: t <t@t>\nDate: Mon, 1 Jan 2026 00:00:00 +0000\nSubject: [PATCH] only here\n\n---\n"
                      "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-zzz\n+PIPED\n-- \n2\n")
            self.git(tree, "am", data=patch_, ok=False)
            return lambda: self.assertIn("PIPED", self.git(tree, "am", "--show-current-patch=raw"))

        def bisect(tree):
            for name in "xyz":
                self.commit(tree, name)
            self.git(tree, "bisect", "start", "HEAD", "HEAD~3")
            return lambda: self.git(tree, "bisect", "good") and self.git(tree, "bisect", "reset")

        for kind in (rebase, merge, mail, bisect):
            with self.subTest(kind=kind.__name__):
                tree = self.make(kind.__name__)
                go_on = kind(tree)
                self.round_trip(tree)
                go_on()

    # ── the Trash ─────────────────────────────────────────────────────────────
    def test_the_note_is_one_a_file_manager_reads(self):
        tree = self.make("fix/ü#1")
        there = self.away("fix/ü#1")
        self.assertEqual(there, self.files / tree.name)
        note = Path(trash.note(str(there)))
        rows = note.read_text().split("\n")
        self.assertEqual(rows[:2], ["[Trash Info]", "Path=" + str(self.root) + "/.worktrees/fix-%C3%BC%231"])
        self.assertRegex(rows[2], r"^DeletionDate=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$")
        self.assertEqual(stat.S_IMODE(self.files.parent.stat().st_mode), 0o700)
        os.rename(there, tree)      # The file manager restores it: a rename, and its note goes.
        note.unlink()
        self.git(tree, "status")
        self.assertEqual(self.back("fix/ü#1"), tree)
        self.assertTidy()

    def test_taken_names_and_places_are_never_reused(self):
        self.write("lake/theirs", "theirs", self.files)
        info = self.write("info/lake.2.trashinfo", "[Trash Info]\nPath=/elsewhere\n", self.files.parent)
        tree = self.make()
        self.git(self.repo, "worktree", "lock", "--reason", "mine", str(tree))
        before = self.view(tree)
        self.assertEqual(self.away().name, "lake.3")
        self.write("note", "somebody's", tree)
        folder = self.back()
        self.assertEqual((folder.name, self.view(folder), (tree / "note").read_text()), ("lake-2", before, "somebody's"))
        self.assertEqual(sorted(p.name for p in info.parent.iterdir()), ["lake.2.trashinfo"])
        self.assertEqual((self.admin(folder) / "locked").read_text().strip(), "mine")
        self.assertEqual(self.away().name, "lake-2")
        self.assertEqual(self.back(), folder)
        self.git(self.repo, "worktree", "prune", "--expire=now")
        self.assertEqual(self.view(folder), before)

    def test_another_disk_uses_its_own_trash_or_nothing_happens(self):
        tree, top, real = self.make(), Path(self.t), trash.move
        before = self.view(tree)

        def apart(src, dst, *more):
            if str(dst).startswith(str(self.home)) or "/.Trash-" in str(dst) and not works:
                raise OSError(errno.EXDEV, os.strerror(errno.EXDEV))
            real(src, dst, *more)

        for works in (False, True):
            with patch.object(trash, "move", side_effect=apart), patch.object(trash, "holding", return_value=str(top)):
                if not works:
                    self.refused("Nothing was moved.*another disk.*file manager", "put-away", "lake")
                    self.assertEqual(self.view(tree), before)
                    self.assertTidy()
                else:
                    self.do("put-away", "lake")
                    self.assertTrue((top / f".Trash-{os.getuid()}/files/lake").exists())
        self.back()
        self.assertEqual(self.view(tree), before)

    def test_a_disk_without_a_safe_rename_is_refused(self):
        tree = self.make()
        with patch.object(trash._libc, "renameat2", return_value=-1), patch.object(trash.ctypes, "get_errno", return_value=errno.EINVAL):
            self.refused("no safe rename", "put-away", "lake")
        self.assertTrue(tree.exists())
        self.assertTidy()
        (self.root / "empty").mkdir()
        for src, dst in (("a.txt", ".env"), ("deps", "empty")):        # Something arrived after the look.
            with self.assertRaises(FileExistsError):
                trash.move(str(self.root / src), str(self.root / dst))
        self.assertEqual((self.root / ".env").read_text(), "sample")

    def test_an_emptied_trash_is_explained(self):
        tree = self.make()
        kept = self.commit(tree, "work")
        os.rename(self.away(), Path(self.t, "emptied"))
        self.refused("no longer in the Trash.*worktree unlock.*prune", "restore", "lake")
        self.year()
        self.assertEqual(self.git(self.repo, "rev-parse", "lake"), kept)
        self.refused("another name", "new", "lake", "codex")

    def test_a_note_cut_off_before_its_first_word_is_cleared(self):
        self.make()

        def cut(there, *_):
            Path(trash.note(there)).touch()
            raise KeyboardInterrupt
        with patch.object(trash, "_describe", side_effect=cut):
            self.assertEqual(self.command("put-away", "lake")[0], 1)
        self.assertEqual(self.back(), self.root / ".worktrees/lake")
        self.assertTidy()

    # ── what a rename cannot make safe ────────────────────────────────────────
    def test_mounts_are_refused_also_when_they_appear_during_the_move(self):
        tree = self.make()
        before, real, late = self.view(tree), trash.mounts(), []
        for path in (str(tree), f"{tree}/sub"):
            with patch.object(trash, "mounts", return_value={**real, path: "ext4"}):
                self.refused(f"{path} is mounted.*umount", "put-away", "lake")
        move = trash.move

        def mount(src, dst, *more):
            move(src, dst, *more)
            late[:] = [f"{dst}/sub"] if not late else [f"{tree}/sub"]
        with patch.object(trash, "move", side_effect=mount), patch.object(trash, "mounts", side_effect=lambda: {**real, **dict.fromkeys(late, "ext4")}):
            self.refused("umount", "put-away", "lake")
        self.assertEqual(self.view(tree), before)
        self.assertTidy()

    def test_mount_list_reads_escaped_names(self):
        row = b"36 35 98:0 /a /mnt/two\\040words\\134 rw,noatime shared:1 - btrfs /dev/x rw\n"
        with patch.object(Path, "read_bytes", return_value=row):
            self.assertEqual(trash.mounts(), {"/mnt/two words\\": "btrfs"})

    def test_a_folder_others_point_into_stays(self):
        lib = self.git(self.t, "init", "-qb", "main", "lib") or Path(self.t, "lib")
        self.commit(lib, "lib.txt")
        self.git(self.repo, "submodule", "add", "-q", str(lib), "mod")
        self.git(self.repo, "commit", "-qm", "module")
        module, nested, shared, closed = (self.make(name) for name in ("module", "nested", "shared", "closed"))
        self.git(module, "submodule", "update", "-q", "--init")
        self.git(self.repo, "worktree", "add", "-qb", "inner", str(nested / "deps/inner"))
        self.git(self.t, "clone", "-q", "--bare", self.repo, str(shared / "deps/store.git"))
        self.git(shared / "deps/store.git", "worktree", "add", "-q", str(Path(self.t, "far")), "main")
        (closed / "sub").chmod(0)
        for tree, why in ((module, "mod is a submodule or"), (nested, "inner is a submodule or a worktree"), (shared, "store.git has worktrees"), (closed, "cannot look inside")):
            self.refused(why, "put-away", tree.name)
            self.assertTrue(tree.exists())
        (closed / "sub").chmod(0o700)

    def test_only_worktrees_and_strangers_only_by_path(self):
        other = Path(self.t, "other")
        self.git(self.repo, "worktree", "add", "-qb", "theirs", str(other))
        self.refused("full path.*git worktree list", "put-away", "theirs")
        for path in (self.repo, self.root / "deps", self.t, other / "sub"):
            self.refused("git worktree list", "put-away", path)
        self.round_trip(other, str(other))
        self.git(self.t, "clone", "-q", "--bare", self.repo, "store.git")
        for path in ("store.git", "home"):
            Path(self.t, path).mkdir(exist_ok=True)
            self.refused("main checkout", "list", cwd=Path(self.t, path))

    # ── at the same time ──────────────────────────────────────────────────────
    def test_a_program_keeps_writing_through_the_move(self):
        tree = self.make()
        code = "import sys,time,itertools\nprint('up',flush=True)\nfor i in itertools.count():\n open(f'local.{i}','w').write(str(i));print(i,flush=True);time.sleep(.001)"
        with subprocess.Popen([sys.executable, "-c", code], cwd=tree, stdout=subprocess.PIPE, text=True) as writer:
            writer.stdout.readline()
            there = self.away()
            time.sleep(.05)
            writer.kill()
            last = int(writer.stdout.read().split()[-1])
        self.assertEqual([(there / f"local.{i}").read_text() for i in range(last + 1)], [str(i) for i in range(last + 1)])

    def test_two_at_once(self):
        tree, done = self.make(), []
        before = self.view(tree)

        def go(run):
            try:
                done.append(run(self.repo, "lake"))
            except ValueError as e:
                done.append(e)
        for run in (trees.put_away, trees.restore):
            done.clear()
            threads = [threading.Thread(target=go, args=(run,)) for _ in range(4)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            wrong = [str(d) for d in done if isinstance(d, ValueError)]
            self.assertEqual(len(wrong), 3)
            self.assertTrue(all(re.search("try again|already in|not in the Trash", w) for w in wrong), wrong)
        self.assertEqual(self.view(tree), before)
        self.assertTidy()

    def test_one_that_is_being_made_is_not_moved(self):
        self.do("files", ".env")
        real, said = copies._cp, []

        def cp(*args):
            with self.assertRaisesRegex(ValueError, "Another kirX command"):
                trees.put_away(self.repo, "lake")
            self.assertTrue(next(t for t in trees.checkouts(self.repo) if t.name == "lake").unfinished)
            said.append(1)
            if len(said) == 1:
                trees.create(self.state, self.repo, "second", "HEAD", SimpleNamespace(say=print))
            real(*args)
        with patch.object(copies, "_cp", side_effect=cp):
            self.make()
        self.assertEqual([(self.root / ".worktrees" / n / ".env").read_text() for n in ("lake", "second")], ["sample", "sample"])

    def test_git_stopped_before_its_record_was_whole(self):
        tree = self.make()
        admin = self.admin(tree)
        for name in ("HEAD", "commondir", "index", "kirx.json"):
            (admin / name).unlink()
        (admin / "locked").write_text(trees.MAKING)
        for name in [p for p in tree.iterdir() if p.name != ".git"]:
            shutil.rmtree(name) if name.is_dir() else name.unlink()
        self.assertEqual(self.away().name, "lake")
        self.assertEqual(self.back(), tree)

    def test_stopped_at_every_step(self):
        """A kill before each call that changes something, then the next command. A real SIGKILL gives the same states."""
        class Killed(BaseException):
            pass

        def stop_at(n, *args):
            left = [n]

            def wrap(real):
                def call(*args, **kw):
                    left[0] -= 1
                    if left[0] == 0:
                        raise Killed
                    return real(*args, **kw)
                return call
            with contextlib.ExitStack() as stack:
                for module, name in ((trees.fanout, "_git"), (trash, "move"), (trash, "_describe"), (trees.files, "write_json"), (os, "link"), (os, "unlink"), (os, "replace"),
                                     (copies, "_cp")):
                    stack.enter_context(patch.object(module, name, side_effect=wrap(getattr(module, name))))
                try:
                    self.command(*args)
                    return False
                except Killed:
                    return True

        tree = self.make()
        self.commit(tree, "gone")
        self.git(tree, "reset", "-q", "--hard", "HEAD~1")
        self.write("new", "untracked", tree)
        before, ids, steps = self.view(tree), self.reach(tree), 0
        for other, args in (("restore", ("put-away", "lake")), ("put-away", ("restore", "lake"))):
            n = 1
            while stop_at(n, *args):
                self.assertEqual(self.missing(ids), [], (args, n))
                self.command("restore", "lake")
                self.assertEqual(self.view(tree), before, (args, n))
                self.command(other, "lake")
                n += 1
                steps += 1
            self.command("restore", "lake")
        self.assertGreater(steps, 18)
        self.assertEqual(self.view(tree), before)
        self.assertTidy()

        self.do("files", ".env", "deps")
        n = made = 1
        while stop_at(n, "new", f"new{n}", "codex"):
            tree = self.root / f".worktrees/new{n}"
            if tree.exists():
                made += 1
                self.assertIn("unfinished", next(row for row in self.do("list").split("\n") if f"new{n}" in row))
                self.assertEqual((tree / "sub/c.txt").read_text(), "c\n")
                self.round_trip(tree)
            n += 1
        self.assertGreater(made, 5)
        self.assertIn(f"new{n}\t{self.root}/.worktrees/new{n}", self.do("list"))

    # ── making one ────────────────────────────────────────────────────────────
    def test_copies_keep_modes_times_and_links(self):
        self.write("deps/bin/run", "run").chmod(0o755)
        (self.root / "deps/link").symlink_to("bin/run")
        (self.root / "deps/bin").chmod(0o555)
        (self.root / "deps").chmod(0o555)
        self.addCleanup(lambda: [p.chmod(0o755) for p in [*Path(self.t).rglob("deps"), *Path(self.t).rglob("bin")]])
        self.do("files", ".env", "deps", "-flag")
        tree = self.make()
        for name in (".env", "-flag", "deps", "deps/$(touch surprise)", "deps/bin", "deps/bin/run", "deps/link"):
            old, new = (self.root / name).lstat(), (tree / name).lstat()
            self.assertEqual((old.st_mode, old.st_size), (new.st_mode, new.st_size), name)
            self.assertNotEqual(old.st_ino, new.st_ino)
            if stat.S_ISREG(old.st_mode):
                self.assertEqual(old.st_mtime_ns, new.st_mtime_ns)
        self.assertEqual((tree / "deps/link").readlink(), Path("bin/run"))
        self.assertEqual(list(tree.glob(".kirx*")), [])

    def test_choices_that_are_not_plain_copies(self):
        (self.root / "cache").symlink_to(self.t)
        for name in (".git", "../r/.env", self.repo, "a.txt", "deps/../.env", "cache", "cache/r/.env", "a\n", "absent", "sub"):
            self.refused("kirx worktree files|Give a relative path|Check the spelling", "files", name)
        link = self.root / "deps/escape"
        for target in ("../../.env", str(self.root / ".env"), "../../r/deps", "nowhere"):
            link.symlink_to(target)
            self.refused("deps/escape.*link", "files", "deps")
            link.unlink()
        self.do("files", "deps")
        link.symlink_to(self.t)
        self.refused("leads out", "new", "lake", "codex")
        self.assertFalse((self.root / ".worktrees/lake").exists())
        link.unlink()
        self.git(self.t, "clone", "-q", self.repo, str(self.root / "deps/inner"))
        self.refused("repository of its own", "new", "lake", "codex")

    def test_a_hook_that_turns_the_source_into_a_link(self):
        outside = Path(self.t, "outside")
        outside.mkdir(mode=0o755)
        self.do("files", "deps")
        hook = self.write("post-checkout", f'#!/bin/sh\nmkdir deps; rm -r "{self.root}/deps"; ln -s "{outside}" "{self.root}/deps"\n', self.root / ".git/hooks")
        hook.chmod(0o755)
        self.refused("is a link.*lake is unfinished", "new", "lake", "codex")
        self.assertEqual(stat.S_IMODE(outside.stat().st_mode), 0o755)
        self.assertFalse((self.root / ".worktrees/lake/deps").is_symlink())

    def test_used_wrongly_is_not_could_not(self):
        for args in ((), ("new",), ("new", "lake"), ("new", "a", "codex", "main", "x"), ("put-away",), ("put-away", "--yes"), ("restore",), ("restore", "a", "b"), ("list", "x"), ("nonsense",)):
            with patch.object(projects.trees, "main_checkout") as looked:
                self.refused("Use: kirx worktree", *args, code=2)
                looked.assert_not_called()
        for args in (["setup"], ["setup", "--save"], ["setup", "a", "b"], ["setup", "--wrong"]):
            with patch.object(projects, "_own_kitty_socket") as looked, contextlib.redirect_stderr(io.StringIO()) as out:
                self.assertEqual(projects.project_cmd(args), 2)
                self.assertIn("Use: kirx setup", out.getvalue())
                looked.assert_not_called()

    def test_a_link_in_the_branch_is_not_followed(self):
        outside = Path(self.t, "outside")
        outside.mkdir()
        self.write("cache/models/x", "model")
        self.do("files", "cache/models")
        self.git(self.repo, "checkout", "-qb", "linked")
        os.rename(self.root / "cache", Path(self.t, "cache"))
        (self.root / "cache").symlink_to(outside)
        self.git(self.repo, "add", "-f", "cache")
        self.git(self.repo, "commit", "-qm", "link")
        self.git(self.repo, "checkout", "-q", "main")
        os.rename(Path(self.t, "cache"), self.root / "cache")
        self.assertIn("Left out 'cache/models'", self.do("new", "lake", "codex", "linked"))
        self.assertEqual(list(outside.iterdir()), [])

    def test_size_space_and_missing_files_are_said_first(self):
        self.do("files", ".env", "-flag")
        disk = os.statvfs(self.repo)
        full = SimpleNamespace(f_blocks=disk.f_blocks, f_frsize=disk.f_frsize, f_bavail=0)
        with patch.object(trash, "holding", return_value="/"), patch.object(trash, "mounts", return_value={"/": "ext4"}), patch.object(copies.os, "statvfs", return_value=full):
            self.refused("only 0 B is free.*Free some space", "new", "lake", "codex")
        self.assertFalse((self.root / ".worktrees/lake").exists())
        (self.root / "-flag").unlink()
        slow = self.write("bin/cp", '#!/bin/sh\nfor to; do :; done\nprintf %05000d 0 >"$to"; sleep 1.3\n', self.t)
        slow.chmod(0o755)
        with patch.object(copies, "LARGE", 5), patch.dict(os.environ, PATH=f"{slow.parent}:{os.environ['PATH']}"):
            out = self.do("new", "lake", "codex")
        self.assertRegex(out, r"Skipping '-flag'.*\nCopying 6 B of ignored files \(.env\)\nCopying .env, 5 KB of 6 B… 1s")

    def test_names_that_cannot_be_made(self):
        self.git(self.repo, "branch", "fix")
        self.refused("refs/heads/fix.*Nothing was made.*another branch name", "new", "fix/login", "codex")
        for name, why in (("fix", "already exists.*worktree add"), ("-x", "fix/login"), ("a b", "fix/login"), ("", "fix/login")):
            self.refused(why, "new", name, "codex")
        self.refused("git branch --all", "new", "lake", "codex", "nowhere")
        for name in ("fix#12", "über", "user@x"):
            self.round_trip(self.make(name))
        self.make()
        self.refused("already has a worktree.*another name", "new", "lake", "codex")
        self.away()
        self.refused("in the Trash.*restore lake", "new", "lake", "codex")

    def test_one_line_then_the_trash(self):
        tree = self.make()
        self.assertRegex(self.do("put-away", "lake"), r"^Put away lake: \d+ KB\. No remote to push to\. It goes to the Trash with every uncommitted file\n"
                         r"lake is in the Trash\. Bring it back with: kirx worktree restore lake\n$")
        self.assertIn("lake\tin the Trash", self.do("list"))
        self.back()
        self.git(self.repo, "remote", "add", "origin", self.repo)
        self.git(self.repo, "fetch", "-q", "origin")
        self.commit(tree, "ahead")
        shell = dict(id=4, pid=5, cwd=str(tree), foreground_processes=[dict(pid=5, cmdline=["/bin/bash", "--posix"])])
        mine = dict(shell, id=6, foreground_processes=[dict(pid=os.getpid(), cmdline=["python3", "kirx"]), dict(pid=8, cmdline=["kitten", "@", "--to", "mock-1", "ls"])])
        code, out, ran, asked = self.command("put-away", "lake", "--yes", windows=[shell, mine])
        self.assertIn("1 commit not pushed", out)
        self.assertEqual((code, asked, ran), (0, [], []))       # Neither an idle shell nor this command is a reason to ask.
