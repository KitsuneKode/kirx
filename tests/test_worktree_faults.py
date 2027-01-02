"""Faults found in the worktree commands before they landed. Each test failed on the code it was found in."""
import hashlib
import itertools
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_worktrees import Case
from kirx_cli import projects
import kittymux_trash as trash
import kittymux_worktrees as trees


class Faults(Case):
    """What the checks before landing found. Each of these failed on the code it was found in."""
    guard = False

    def cut_short(self, name="lake"):
        fake = self.write("bin/cp", "#!/bin/sh\necho 'cp: error writing: No space left on device' >&2; exit 1\n", self.t)
        fake.chmod(0o755)
        self.do("files", "deps")
        with patch.dict(os.environ, PATH=f"{fake.parent}:{os.environ['PATH']}"):
            self.refused("No space left on device. lake is unfinished.*put-away lake", "new", name, "codex")
        return self.root / ".worktrees" / name

    def test_an_unfinished_one_is_never_checked_out_again(self):
        tree = self.cut_short()
        self.write("a.txt", "staged", tree)
        self.git(tree, "add", "a.txt")
        staged = self.git(tree, "rev-parse", ":a.txt")
        self.write("a.txt", "then edited", tree)
        os.rename(tree, Path(self.t, "elsewhere"))
        self.command("finish", "lake")
        self.git(self.repo, "gc", "-q", "--prune=now")
        self.assertEqual(self.missing([staged]), [])
        os.rename(Path(self.t, "elsewhere"), tree)
        self.assertIn("lake\tunfinished", self.do("list"))
        self.round_trip(tree)
        self.assertEqual((self.git(tree, "show", ":a.txt"), (tree / "a.txt").read_text()), ("staged", "then edited"))

    def test_copying_never_replaces_a_file(self):
        part = hashlib.sha256(b".env").hexdigest()[:16]
        self.do("files", ".env")
        mine = self.write(part, "somebody's", Path(self.t, "outside"))
        self.write(f".kirx-copying/{part}", "tracked")
        self.git(self.repo, "add", ".kirx-copying")
        self.git(self.repo, "commit", "-qm", "folder")
        tree = self.make("folder")
        self.assertEqual(self.git(tree, "status", "--porcelain"), "")
        shutil.rmtree(self.root / ".kirx-copying")
        (self.root / ".kirx-copying").symlink_to(mine.parent)
        self.git(self.repo, "add", ".kirx-copying")
        self.git(self.repo, "commit", "-qm", "link")
        tree = self.make("link")
        self.assertEqual((mine.read_text(), (tree / ".env").read_text()), ("somebody's", "sample"))

    def test_looking_runs_nothing_from_the_repository(self):
        ran = Path(self.t, "ran")
        tree = self.make()
        self.git(self.repo, "remote", "add", "origin", self.repo)
        hooks = Path(self.t, "hooks")
        for name in ("post-checkout", "reference-transaction", "post-index-change", "fsmonitor", "filter"):
            self.write(name, f'#!/bin/sh\necho {name} >>"{ran}"\ncat\n', hooks).chmod(0o755)
        for key, value in {"core.hooksPath": hooks, "core.fsmonitor": hooks / "fsmonitor", "filter.x.clean": hooks / "filter", "filter.x.smudge": hooks / "filter",
                           "filter.x.process": hooks / "filter", "log.showSignature": "true", "gpg.program": hooks / "filter"}.items():
            self.git(self.repo, "config", key, str(value))
        self.write("info/attributes", "* filter=x\n", self.root / ".git")
        self.git(tree, "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "checkout", "-q", "--detach")
        self.write("a.txt", "zz\n", tree)
        ran.unlink(missing_ok=True)
        for args in (["list"], ["put-away", "lake", "--yes"], ["restore", "lake"]):
            self.command(*args)
            self.assertFalse(ran.exists(), (args, ran.exists() and ran.read_text()))
        self.assertTrue(tree.exists())

    def test_another_folder_in_its_old_place_is_left_alone(self):
        tree, moved = self.make(), Path(self.t, "moved")
        self.git(self.repo, "worktree", "move", str(tree), str(moved))
        self.write("mine", "somebody's", tree)
        self.command("put-away", "lake", "--yes")
        self.assertEqual((tree / "mine").read_text(), "somebody's")
        self.assertFalse(moved.exists())
        self.assertEqual(self.back(), moved)
        os.rename(moved, tree.parent / "kept")
        shutil.copytree(tree.parent / "kept", moved, symlinks=True)     # The same links, another folder.
        self.refused("is not the folder git's record of lake belongs to", "put-away", "lake", "--yes")

    def test_links_are_not_followed(self):
        outside = Path(self.t, "outside")
        outside.mkdir()
        exclude = self.root / ".git/info/exclude"
        os.rename(exclude, outside / "exclude")
        exclude.symlink_to(outside / "exclude")
        text = (outside / "exclude").read_text()
        self.refused("exclude is a link", "new", "lake", "codex")
        self.assertEqual((outside / "exclude").read_text(), text)
        os.replace(outside / "exclude", exclude)
        tree = self.make()
        for link in (self.files, self.files.parent / "info", self.files.parent):
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(outside)
            self.refused("goes through a link to .*outside", "put-away", "lake", "--yes")
            link.unlink()
            shutil.rmtree(self.home)
        self.assertTrue(tree.exists())
        self.assertTidy()
        there = self.away()
        os.rename(tree.parent, Path(self.t, "was"))
        tree.parent.symlink_to(outside)
        self.refused("goes through a link to .*outside", "restore", "lake")
        self.refused("goes through a link to .*outside", "new", "other", "codex")
        self.assertEqual((list(outside.iterdir()), there.exists()), ([], True))
        tree.parent.unlink()
        self.assertEqual(self.back(), tree)

    def test_a_private_commit_outlives_the_restore(self):
        tree = self.make()
        self.git(tree, "checkout", "-q", "--detach")
        self.git(tree, "update-ref", "refs/worktree/keep", self.commit(tree, "only"))
        self.git(tree, "checkout", "-q", "-")
        self.round_trip(tree)
        self.git(tree, "cat-file", "-e", "refs/worktree/keep:only")

    def test_a_copied_git_file_takes_over_nothing(self):
        tree, other = self.make(), self.make("other")
        (tree / "deps/backup").mkdir(parents=True)
        shutil.copy(other / ".git", tree / "deps/backup/.git")
        listed = self.git(self.repo, "worktree", "list")
        self.command("put-away", "lake", "--yes")
        self.command("restore", "lake")
        self.assertEqual(self.git(self.repo, "worktree", "list"), listed)
        self.assertEqual(self.git(other, "status", "--porcelain"), "")

    def pane(self, cwd, *argv, pid=3, **more):
        return dict(dict(id=pid - 1, pid=pid, cwd=str(cwd), user_vars={}, foreground_processes=[dict(pid=pid, cmdline=list(argv), cwd=str(cwd))]), **more)

    def test_yes_never_stops_a_program(self):
        tree = self.make()
        token = next(a for a in self.command("new", "other", "codex")[2][0] if a.startswith("--var=")).split("=")[2]
        idle = {"2": dict(state="idle", ts_scan=time.monotonic())}
        for name, win in (("lake", self.pane(tree / "sub", "codex")), ("lake", self.pane(tree, "node", "server.js")), ("lake", self.pane(tree, "bash", "build.sh")),
                          ("other", self.pane("/", "codex", user_vars=dict(kirx_worktree=token))),
                          ("other", dict(self.pane("/", "x", user_vars=dict(kirx_worktree=token)), foreground_processes=[]))):
            with self.subTest(win=win):
                for more in (dict(answer="yes"), dict(tty=False)):
                    code, out, ran, asked = self.command("put-away", name, "--yes", windows=[win], seen=idle, **more)
                    self.assertEqual((code, ran, asked), (1, [], []), out)
                    self.assertRegex(out, "in pane 2 is running there. Close it yourself")
                code, out, ran, asked = self.command("put-away", name, windows=[win], seen=idle, answer="no")
                self.assertEqual((code, ran, len(asked)), (1, [], 1), out)
        self.assertTrue(tree.exists() and (tree.parent / "other").exists())

    def test_a_program_undo_still_keeps_is_asked_about_and_ends_the_way_undo_ends_it(self):
        tree = self.make()
        kept = self.pane(tree, "codex", closed="tab")
        for more, why in ((dict(answer="yes"), "Codex in a tab you just closed is running there. Wait until"), (dict(closed=None), "cannot ask kitty")):
            code, out, ran, asked = self.command("put-away", "lake", "--yes", **{"closed": [kept], **more})
            self.assertEqual((code, ran, asked, self.ended), (1, [], [], []), out)
            self.assertRegex(out, why)
        code, out, ran, asked = self.command("put-away", "lake", closed=[kept], answer="no")
        self.assertEqual((code, self.ended, tree.exists()), (1, [], True), out)
        self.assertRegex(asked[0], "Stop it now. Undo cannot bring it back")
        code, out, ran, asked = self.command("put-away", "lake", windows=[self.pane(tree, "make", pid=7)], closed=[kept], answer="yes")
        self.assertEqual((code, len(asked), self.ended, [a[-1] for a in ran]), (0, 1, [(2, 3)], ["id:6 and pid:7", "id:2 and pid:3"]), out)
        self.assertRegex(asked[0], "make in pane 6, Codex in a tab you just closed are running there. Stop it and close the pane")
        self.assertFalse(tree.exists())

    def test_a_program_kept_without_a_window_is_asked_about_and_ended(self):
        """It has no pane, so kitty does not know it, and it would have gone on in the Trash."""
        import kittymux_procs as procs
        tree = self.make()
        shutil.copy(shutil.which("sleep"), Path(self.t, "codex"))
        child = subprocess.Popen([Path(self.t, "codex"), "300"], cwd=tree, start_new_session=True)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        view = dict(id="0a1b2c3d-0000-4000-8000-000000000001", pid=child.pid, start=procs.read(child.pid).start)
        unseen = lambda: [view] if child.poll() is None else []
        code, out, _, asked = self.command("put-away", "lake", "--yes", unseen=unseen)
        self.assertEqual((code, asked), (1, []), out)
        self.assertRegex(out, "Codex without a window is running there. End it with kirx left")
        code, out, _, asked = self.command("put-away", "lake", unseen=unseen, answer="no")
        self.assertEqual((code, len(asked), child.poll(), tree.exists()), (1, 1, None, True), out)
        self.assertRegex(asked[0], "End it now. It will be lost")
        now = projects.kept.now(view)
        with patch.object(projects.kept, "now", side_effect=itertools.chain([now] * 3, itertools.repeat(now + "x"))):       # another program is in front by the time it would end
            code, out, *_ = self.command("put-away", "lake", unseen=unseen, answer="yes")
        self.assertEqual((code, child.poll()), (1, None), out)
        self.assertRegex(out, "Codex without a window may still run")
        self.assertEqual(self.back(), tree)
        code, out, ran, asked = self.command("put-away", "lake", unseen=unseen, answer="yes")
        self.assertEqual((code, len(asked), ran, tree.exists()), (0, 1, [], False), out)
        self.assertIsNotNone(child.wait(5))

    def test_a_job_behind_a_kept_shell_is_named_before_it_ends(self):
        """`vim`, then Ctrl+Z: the shell in front is at its prompt, and nobody was told that the editor ends."""
        import pty
        import kittymux_procs as procs
        tree = self.make()
        pid, fd = pty.fork()
        if not pid:
            os.chdir(tree)
            os.execvpe("bash", ["bash", "--norc", "--noprofile", "-i"], {**os.environ, "PS1": "$ ", "HISTFILE": ""})

        def alive():
            try:
                return os.waitpid(pid, os.WNOHANG) == (0, 0)
            except ChildProcessError:
                return False
        self.addCleanup(lambda: (alive() and os.killpg(pid, 9), os.close(fd)))
        view = dict(id="0a1b2c3d-0000-4000-8000-000000000001", pid=pid, start=procs.read(pid).start)
        jobs = lambda: projects.kept.said(projects.kept.now(view))[1]

        def until(good):
            end = time.monotonic() + 5
            while not good():
                self.assertLess(time.monotonic(), end, jobs())
                time.sleep(.02)
        os.read(fd, 1000)
        os.write(fd, b"sleep 300\n")
        until(lambda: projects.kept.command(view) == ["sleep", "300"])
        os.write(fd, b"\x1a")
        until(lambda: jobs() == ["sleep"])
        unseen = lambda: [view] if alive() else []
        code, out, _, asked = self.command("put-away", "lake", unseen=unseen, answer="no")
        self.assertEqual((code, len(asked), alive(), tree.exists()), (1, 1, True, True), out)
        self.assertRegex(asked[0], "sleep without a window is running there")
        finish, ended = projects.kept.finish, []
        with patch.object(projects.kept, "finish", side_effect=lambda v, seen="": ended.append(seen) or finish(v, seen)):
            code, out, _, asked = self.command("put-away", "lake", unseen=unseen, answer="yes")
        self.assertEqual((code, len(asked), alive(), tree.exists()), (0, 1, False, False), out)
        self.assertEqual(projects.kept.said(ended[0]), ("bash", ["sleep"]))

    def test_a_yes_is_for_what_runs_there_at_that_moment(self):
        tree, real = self.make(), trees.put_away
        codex, shell, late = self.pane(tree, "codex"), self.pane(tree, "-zsh", pid=7), []

        def during(*args):
            made = real(*args)
            codex["cwd"] = made.said["trash"]        # kitty reads it from the running process, which went along.
            late[0](codex["foreground_processes"], made.said["trash"])
            return made

        def another(procs, there):
            procs[0].update(pid=99, cwd=there)
        for change, answer, questions, closed in ((lambda *_: None, "yes", 1, ["id:2 and pid:3"]), (another, "yes", 2, ["id:2 and pid:3"]),
                                                  (another, iter(["yes", "no"]), 2, []), (lambda procs, _: procs[0].update(cmdline=["bash"]), "yes", 1, [])):
            codex["cwd"] = str(tree)
            codex["foreground_processes"][0].update(pid=3, cwd=str(tree), cmdline=["codex"])
            late[:] = [change]
            with patch.object(trees, "put_away", side_effect=during):
                code, out, ran, asked = self.command("put-away", "lake", windows=[codex, shell], answer=answer)
            self.assertEqual((len(asked), [a[-1] for a in ran]), (questions, closed), out)
            self.assertRegex(asked[0], "Codex in pane 2")
            self.assertEqual(self.back(), tree)
        late[:] = [lambda procs, there: procs[0].update(cmdline=["codex"], cwd=there)]
        codex["cwd"] = str(tree)
        codex["foreground_processes"][0].update(pid=3, cwd=str(tree), cmdline=["bash"])
        with patch.object(trees, "put_away", side_effect=during):
            code, out, ran, asked = self.command("put-away", "lake", "--yes", windows=[codex])
        self.assertEqual((code, ran, asked), (1, [], []), out)
        self.assertRegex(out, "in the Trash.*\n.*Codex in pane 2 is running there. Close it yourself")

    def test_a_yes_for_a_script_is_not_one_for_the_agent_it_becomes(self):
        tree, real = self.make(), trees._keep
        pane = self.pane(tree, "bash", "start.sh")

        def keep(tree):
            pane["foreground_processes"][0]["cmdline"] = ["codex"]       # exec keeps the pid.
            return real(tree)
        with patch.object(trees, "_keep", side_effect=keep):
            code, out, ran, asked = self.command("put-away", "lake", windows=[pane], answer=iter(["y", "no"]))
        self.assertEqual((ran, len(asked)), ([], 2), out)
        self.assertRegex(asked[0], "start.sh in pane 2.*Type y or yes")
        self.assertRegex(asked[1], "Codex in pane 2")

    def test_a_yes_covers_every_program_of_the_pane_by_name(self):
        tree, real = self.make(), trees._keep
        pane = self.pane(tree, "sleep", "300")
        pane["foreground_processes"].append(dict(pid=4, cmdline=["sh", "start.sh"], cwd=str(tree)))
        _, out, ran, asked = self.command("put-away", "lake", windows=[pane], answer="yes")
        self.assertEqual(([a[-1] for a in ran], len(asked)), (["id:2 and pid:3"], 1), out)
        self.assertRegex(asked[0], "sleep in pane 2, .*start.sh in pane 2 are running there")
        self.back()

        def keep(*args):
            pane["foreground_processes"][1]["cmdline"] = ["codex"]       # The first one stays the same.
            return real(*args)
        with patch.object(trees, "_keep", side_effect=keep):
            _, out, ran, asked = self.command("put-away", "lake", windows=[pane], answer=iter(["y", "no"]))
        self.assertEqual((ran, len(asked)), ([], 2), out)
        self.assertRegex(asked[1], "Codex in pane 2")

    def test_a_pane_that_changed_while_others_closed_stays_open(self):
        tree = self.make()
        first, second = self.pane(tree, "codex"), self.pane(tree, "make", pid=7)
        for cmdline, code in ((["claude"], 1), (["zsh"], 0)):
            second["foreground_processes"][0]["cmdline"] = ["make"]
            got, out, ran, asked = self.command("put-away", "lake", windows=[first, second], answer="yes",
                                                closing=lambda: second["foreground_processes"][0].update(cmdline=cmdline))
            self.assertEqual((got, [a[-1] for a in ran], len(asked)), (code, ["id:2 and pid:3"], 1), out)
            if code:
                self.assertRegex(out, "Claude.* in pane 6 .*close it yourself")
            self.back()

    def test_a_commit_made_after_the_yes_is_kept_too(self):
        tree, lost = self.make(), []

        def last_words(*_):        # The program goes on until its pane is closed.
            there = self.files / "lake"
            lost.append(self.commit(there, "late"))
            self.git(there, "reset", "-q", "--hard", "HEAD~1")
            return True
        self.command("put-away", "lake", windows=[self.pane(tree, "codex")], answer="yes", ended=last_words)
        self.assertEqual(len(lost), 1)
        self.year()
        self.assertEqual(self.missing(lost), [])
        self.back()
        code, out, *_ = self.command("put-away", "lake", windows=[self.pane(tree, "codex")], answer="yes", ended=lambda *_: False)
        self.assertEqual(code, 1)
        self.assertRegex(out, "has not stopped")

    def test_waiting_for_a_program_to_end(self):
        child = subprocess.Popen(["sleep", "300"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        fd = os.pidfd_open(child.pid)
        self.addCleanup(os.close, fd)
        self.assertFalse(projects._ended([fd], .05))
        child.kill()
        self.assertTrue(projects._ended([fd], 10))

    def test_an_agent_is_seen_after_a_file_manager_restored_the_folder(self):
        tree = self.make()
        there = self.away()
        os.rename(there, tree)
        Path(trash.note(str(there))).unlink()
        code, out, ran, asked = self.command("put-away", "lake", windows=[self.pane(tree, "codex")], answer="no")
        self.assertEqual((code, ran, len(asked)), (1, [], 1), out)
        self.assertIn("Put away lake:", out)
        self.assertTrue(tree.exists())

    def test_a_path_means_what_git_says_it_is(self):
        desk, moved = Path(self.t, "desk"), Path(self.t, "moved")
        self.git(self.repo, "worktree", "add", "-qb", "one", str(desk))
        self.away(desk)
        self.back(desk)
        self.git(self.repo, "worktree", "move", str(desk), str(moved))
        self.git(self.repo, "worktree", "add", "-qb", "two", str(desk))
        self.away(desk)
        self.assertEqual((desk.exists(), moved.exists()), (False, True))
        self.assertEqual(self.back(desk), desk)
        self.assertEqual(self.git(desk, "branch", "--show-current"), "two")
        (self.admin(moved) / "gitdir").write_text(f"{desk}/.git\n")
        self.refused("More than one worktree is called", "put-away", desk)

    def test_the_old_home_of_a_live_checkout_means_nothing(self):
        desk, moved = Path(self.t, "desk"), Path(self.t, "moved")
        self.git(self.repo, "worktree", "add", "-qb", "one", str(desk))
        for by_hand in (False, True):
            there = self.away(desk)
            if by_hand:
                os.rename(there, desk)      # kirX's own note still says it is in the Trash.
                self.git(self.repo, "worktree", "unlock", str(desk))
            else:
                self.back(desk)
            self.git(self.repo, "worktree", "move", str(desk), str(moved))
            desk.mkdir()
            self.refused("kirX made no worktree called", "put-away", desk)
            self.assertTrue(desk.exists() and moved.exists())
            desk.rmdir()
            self.git(self.repo, "worktree", "move", str(moved), str(desk))

    def test_a_path_through_a_link_is_read_as_the_file_system_does(self):
        desk, other = Path(self.t, "desk"), Path(self.t, "other", "desk")
        for n, folder in enumerate((desk, other)):
            self.git(self.repo, "worktree", "add", "-qb", f"b{n}", str(folder))
        Path(self.t, "other", "src").mkdir()
        Path(self.t, "src").symlink_to(Path(self.t, "other", "src"))
        name = f"{self.t}/src/../desk"
        self.do("put-away", name, "--yes")
        self.assertEqual((desk.exists(), other.exists()), (True, False))
        self.do("restore", name)
        self.assertTrue(other.exists())

    def test_private_refs_with_the_names_of_gits_own_files(self):
        tree = self.make()
        self.git(tree, "checkout", "-q", "--detach")
        for name in ("index", "kirx.json", "modules/x", "HEAD"):
            self.git(tree, "update-ref", "refs/worktree/" + name, self.commit(tree, name.replace("/", "-")))
            self.git(tree, "reset", "-q", "--hard", "HEAD~1")
        self.git(tree, "checkout", "-q", "-")
        self.git(self.repo, "reflog", "expire", "--expire=now", "--all")
        (self.admin(tree) / "logs/HEAD").write_text("")
        ids = self.git(tree, "for-each-ref", "--format=%(objectname)", "refs/worktree").split()
        self.round_trip(tree)
        self.assertEqual((len(ids), self.missing(ids)), (4, []))

    def test_a_lock_git_left_behind_is_named_first(self):
        tree = self.make()
        self.git(tree, "checkout", "-q", "--detach")
        lock = Path(self.repo, ".git/refs/kirx/put-away/lake", self.commit(tree, "mine") + ".lock")
        lock.parent.mkdir(parents=True)
        lock.touch()
        out = self.refused("could not keep this worktree's commits .fatal:.*Nothing was moved", "put-away", "lake")
        self.assertIn(str(lock), out)
        lock.unlink()
        self.round_trip(tree)

    def test_a_linked_note_folder_is_left_alone(self):
        tree, outside = self.make(), Path(self.t, "outside")
        self.away()
        for text in ("", f"[Trash Info]\nPath={tree}\n"):
            mine, info = self.write("lake.trashinfo", text, outside), self.files.parent / "info"
            os.rename(info, Path(self.t, "info"))
            info.symlink_to(outside)
            self.assertEqual(self.back(), tree)
            self.assertEqual(mine.read_text(), text)
            info.unlink()
            os.rename(Path(self.t, "info"), info)
            (info / "lake.trashinfo").unlink()
            self.away()

        def swap(text):                 # Between reading the note and removing it.
            os.rename(info, Path(self.t, "info"))
            info.symlink_to(outside)
            return os.fsencode(text)
        with patch.object(trash, "unquote_to_bytes", side_effect=swap):
            self.assertEqual(self.back(), tree)
        self.assertTrue(mine.exists() and not Path(self.t, "info", "lake.trashinfo").exists())

    def test_a_project_that_moved(self):
        for relative in ("false", "true"):
            with self.subTest(relative=relative):
                self.git(self.repo, "config", "worktree.useRelativePaths", relative)
                name = "lake" + relative
                before = self.view(self.make(name))
                there, new = self.away(name), Path(self.t, "moved" + relative)
                os.rename(self.repo, new)
                if (there / ".git").read_text().startswith("gitdir: /"):       # Also for a git that does not know relative links yet.
                    said = self.refused(f"If you moved the project, run git worktree repair {there} in {new}", "restore", name, cwd=new)
                    self.git(re.search(r" in (\S+?)\. If", said)[1], "worktree", "repair", str(there))
                tree = self.back(name, cwd=new)
                self.assertEqual(tree, new / ".worktrees" / name)
                after = self.view(tree)
                self.assertEqual({**after[0], b".git": 0}, {**before[0], b".git": 0})
                self.assertEqual(after[1], before[1])
                self.assertTidy()
                os.rename(new, self.repo)


    def test_a_link_written_for_the_trash_is_written_again_for_home(self):
        tree = self.make()
        before, there, new = self.view(tree), self.away(), Path(self.t, "moved")
        os.rename(self.repo, new)
        # What `git worktree repair` writes with worktree.useRelativePaths, also for a git that does not know it yet.
        admin = new / ".git/worktrees/lake"
        (there / ".git").write_text(f"gitdir: {os.path.relpath(admin, there)}\n")
        (admin / "gitdir").write_text(f"{os.path.relpath(there / '.git', admin)}\n")
        mode = (there / ".git").stat().st_mode
        real = os.replace
        with patch.object(trees.os, "replace", side_effect=KeyboardInterrupt):       # Stopped after the move.
            self.command("restore", "lake", cwd=new)
        self.assertIn("lake\tin the Trash", self.do("list", cwd=new))
        with patch.object(trees.os, "replace", side_effect=lambda a, b: None if str(b).endswith("lake/.git") else real(a, b)):
            self.refused("Git cannot use", "restore", "lake", cwd=new)
        self.assertIn("lake\tin the Trash", self.do("list", cwd=new))
        for left in (new / ".worktrees/lake").glob("kirx-*"):
            left.unlink()
        tree = self.back(cwd=new)
        self.assertEqual((self.view(tree)[1], (tree / ".git").stat().st_mode), (before[1], mode))
        self.assertEqual((tree / ".git").read_text(), "gitdir: ../../.git/worktrees/lake\n")
        self.assertEqual(list(admin.glob("locked")), [])

    def test_the_old_way_of_making_one(self):
        """An existing branch, a command of your own or a separate Git directory: bin/mux-agent-new makes those itself, without kirX's notes."""
        fake = self.write("bin/kitty", "#!/bin/sh\necho 7\n", self.t)
        fake.chmod(0o755)
        self.write("bin/codex", "", self.t).chmod(0o755)
        env = {**os.environ, "PATH": f"{fake.parent}:{os.environ['PATH']}", "MUX_ERR_PAUSE": "0", "KITTY_LISTEN_ON": f"unix:{self.t}/none",
               "KITTYMUX_SOCKET_DIRS": self.t, "XDG_RUNTIME_DIR": self.t, "KITTYMUX_STATE": self.state}
        script = Path(__file__).resolve().parents[1] / "bin/mux-agent-new"

        def new(cwd, *args):
            return subprocess.run(["bash", str(script), *args], cwd=cwd, env=env, capture_output=True, text=True)
        far = Path(self.t, "far")
        self.git(self.t, "init", "-qb", "main", "--separate-git-dir", str(Path(self.t, "far.git")), str(far))
        self.commit(far, "x")
        ran = new(far, "--agent", "codex", "--branch", "lake")
        self.assertTrue((far / ".worktrees/lake/x").exists(), ran.stderr)
        new(self.repo, "--cmd", "true", "--branch", "mine", "--no-launch")
        tree = self.root / ".worktrees/mine"
        self.away(tree)
        ran = new(self.repo, "--cmd", "true", "--branch", "mine", "--no-launch")
        command = re.search(r"kirx worktree restore (\S+)\)", ran.stderr + ran.stdout)[1]
        self.assertEqual(self.back(command), tree)
        self.assertRegex(new(self.repo, "--help").stdout, "full path")
