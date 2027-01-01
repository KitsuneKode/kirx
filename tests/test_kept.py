"""Tabs kept in Rex, without kitty and without Rex: what is kept, what runs without a window, and what may be ended."""
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "python")]
import kittymux_kept as K  # noqa: E402
import kittymux_left as left  # noqa: E402
import kittymux_pages as pages  # noqa: E402
import kittymux_palette as palette  # noqa: E402
import kittymux_procs as P  # noqa: E402
import kittymux_reopen as R  # noqa: E402

ONE, TWO, THREE = (f"0a1b2c3d-0000-4000-8000-00000000000{n}" for n in (1, 2, 3))


@unittest.skipUnless(K.LINUX, "needs /proc")
class Folder(unittest.TestCase):
    """A private runtime folder with view files like the viewer's."""
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.env = {"XDG_RUNTIME_DIR": d.name, "KITTYMUX_SOCKET_DIRS": d.name}
        (self.dir / "kirx/views").mkdir(parents=True)
        self.addCleanup(mock.patch.stopall)
        mock.patch.dict(os.environ, self.env).start()
        os.environ.pop("KITTYMUX_REX_ENDPOINT", None)

    def start(self, *argv, **more):
        p = subprocess.Popen(argv, start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, **more)
        self.addCleanup(lambda: (p.poll() is None and os.killpg(p.pid, signal.SIGKILL), p.wait()))
        return p

    def view(self, ident, pid, start=None, kitty=0, **more):
        rows = {"BLOCK": "block:" + ident, "SESSION": "session:" + THREE, "SERVER": "unix:///nowhere", "PID": pid,
                "START": P.read(pid).start if start is None else start, "VIEWER": 1, "KITTY_PID": kitty, **more}
        path = self.dir / "kirx/views" / ident
        path.write_text("".join(f"{k}={v}\n" for k, v in rows.items()))
        return path

    def hold(self, path):
        """Show it: a viewer holds a record lock for as long as it lives."""
        p = subprocess.Popen([sys.executable, "-c", "import fcntl,sys\nf=open(sys.argv[1],'r+')\nfcntl.lockf(f,fcntl.LOCK_EX)\nprint(1,flush=True)\nsys.stdin.read()", str(path)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdin.close(), p.stdout.close()))
        p.stdout.readline()
        return p


class Views(Folder):
    def test_a_lock_says_whether_a_window_shows_it_and_looking_takes_nothing(self):
        p = self.start("sleep", "60")
        path = self.view(ONE, p.pid)
        self.assertEqual([(v["id"], v["alive"], v["shown"]) for v in K.views()], [(ONE, True, False)])
        viewer = self.hold(path)
        for _ in range(2):
            self.assertEqual(([v["shown"] for v in K.views()], K.alone(), K.shown()), ([True], [], {ONE}))
        viewer.kill()
        viewer.wait()
        self.assertEqual([v["id"] for v in K.alone()], [ONE])
        p.kill()
        p.wait()
        self.assertEqual(([v["alive"] for v in K.views()], K.alone()), ([False], []))

    def test_another_process_with_the_same_number_is_not_it(self):
        self.view(ONE, self.start("sleep", "60").pid, start=1)
        self.assertEqual(K.alone(), [])

    def test_strange_files_are_not_views(self):
        where = self.dir / "kirx/views"
        (where / ONE).write_text("PID=x\n")
        (where / "..hidden").write_text("")
        (where / TWO).symlink_to("/etc/passwd")
        self.assertEqual(K.views(), [])

    def test_only_a_server_of_this_computer_that_is_there(self):
        with mock.patch.object(K.os, "access", return_value=True):
            for name in ("KITTYMUX_SOCKET_DIRS", "KITTYMUX_STATE"):           # a kitty of a test has none it was not given
                env = {"XDG_RUNTIME_DIR": str(self.dir), name: "/x", "REX_SERVER": "unix:///real"}
                self.assertEqual((K.server(env), K.lacking(env)), ("", "this kitty has a state folder of its own and no KITTYMUX_REX_ENDPOINT"))
            self.assertEqual(K.lacking({"XDG_RUNTIME_DIR": str(self.dir)}), "no Rex server runs here")
            path = self.dir / "s"
            with socket.socket(socket.AF_UNIX) as s:
                s.bind(str(path))
                for given, said in ((f"unix://{path}", ""), (str(path), ""), ("https://rex.example:7433", "REX_SERVER names another computer")):
                    self.assertEqual(K.lacking({**self.env, "KITTYMUX_REX_ENDPOINT": given}), said)
                env = {"XDG_RUNTIME_DIR": str(self.dir), "REX_SERVER": f"unix://{path}"}
                self.assertEqual(K.lacking(env), "")
                import hashlib
                note = self.dir / "kirx/unwell" / hashlib.sha1(f"unix://{path}".encode()).hexdigest()[:16]
                note.parent.mkdir()
                for why, said in (("Revision(Newer)", "Rex is newer than this kirX understands"), ("Revision(Older)", "this Rex is too old"), ("Io(TimedOut)", "Rex did not answer in time")):
                    note.write_text(why)
                    self.assertEqual(K.lacking(env), said)
                note.write_text("Io(ConnectionRefused)")      # a dead server left its socket: the first one that listens again ends the wait
                self.assertEqual(K.lacking(env), "no Rex server runs here")
                s.listen()
                self.assertEqual(K.lacking(env), "")
                note.write_text("Io(TimedOut)")
                os.utime(note, (time.time() - 61,) * 2)
                self.assertEqual(K.lacking(env), "")
        with mock.patch.object(K.os, "access", return_value=False):
            self.assertEqual(K.lacking(), "kirX's native client is not built")

    def test_the_settings_say_what_is_missing_in_one_line(self):
        row = lambda: next(r for r in pages.settings(str(self.dir), {}) if r["action"]["id"] == "rex-persist")
        with mock.patch.object(K, "lacking", return_value="no Rex server runs here"):
            self.assertEqual((row()["detail"], row()["toggle"]), ("No Rex server runs here", True))
            (self.dir / "rex-persist-off").touch()
            self.assertEqual((row()["detail"], row()["toggle"]), ("", False))

    def test_a_program_finds_the_pane_that_shows_it_now(self):
        gone = self.start("true")
        gone.wait()
        env = {**self.env, "REX_BLOCK": "block:" + ONE, "KITTY_PID": str(gone.pid), "KITTY_WINDOW_ID": "3", "KITTY_LISTEN_ON": "unix:/old", "KITTY_PUBLIC_KEY": "1:old"}
        path = self.view(ONE, self.start("sleep", "60").pid, kitty=os.getpid(), KITTY_WINDOW_ID=9, KITTY_LISTEN_ON="unix:/new")
        shell = lambda e: subprocess.run(["bash", "-c", '. lib/kept.sh; echo "${KITTY_WINDOW_ID-} ${KITTY_LISTEN_ON-} ${KITTY_PUBLIC_KEY-}"'], cwd=ROOT,
                                         env={**e, "PATH": os.environ["PATH"]}, capture_output=True, text=True).stdout.strip()
        now = dict(env)
        K.refresh(now)
        self.assertEqual(now["KITTY_WINDOW_ID"], "3")                          # nobody shows it: nothing to point at
        viewer = self.hold(path)
        path.write_text(path.read_text().replace("VIEWER=1\n", f"VIEWER={viewer.pid}\n"))
        now = dict(env)
        K.refresh(now)
        self.assertEqual((now["KITTY_WINDOW_ID"], now["KITTY_LISTEN_ON"], now["KITTY_PID"], "KITTY_PUBLIC_KEY" in now), ("9", "unix:/new", str(os.getpid()), False))
        self.assertEqual(shell(env), "9 unix:/new")
        # A kitty that was started from a kept shell hands REX_BLOCK on. Its panes are its own.
        inner = {**env, "KITTY_PID": str(os.getpid())}
        now = dict(inner)
        K.refresh(now)
        self.assertEqual((now, shell(inner)), (inner, "3 unix:/old 1:old"))


class Ending(Folder):
    def bash(self, *script):
        """A shell on a terminal of its own, at its prompt."""
        import pty
        pid, fd = pty.fork()
        if not pid:
            os.execvpe("bash", ["bash", "--norc", "--noprofile", "-i"], {**os.environ, "PS1": "$ ", "HISTFILE": ""})
        self.addCleanup(lambda: (self.kill(pid), os.close(fd)))
        for line in ("", *script):
            os.read(fd, 1000)
            os.write(fd, line.encode() + b"\n")
            time.sleep(.15)
        time.sleep(.2)
        return pid

    def kill(self, pid):
        try:
            os.killpg(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
        except (ProcessLookupError, ChildProcessError):
            pass

    def test_idle_is_a_shell_at_its_prompt_with_nothing_behind_it(self):
        for script, idle in (((), True), (("sleep 60",), False), (("sleep 60 &",), False)):
            pid = self.bash(*script)
            with self.subTest(script=script):
                self.assertEqual(K.idle({"pid": pid, "start": P.read(pid).start}), idle)
        p = self.start("sleep", "60")
        self.assertFalse(K.idle({"pid": p.pid, "start": P.read(p.pid).start}))         # an agent that waits is not a shell

    def test_only_an_idle_shell_that_nobody_wanted_for_three_days_is_ended(self):
        idle, busy, agent = self.bash(), self.bash("sleep 61 &"), self.start("sleep", "60").pid
        for ident, pid in ((ONE, idle), (TWO, busy), (THREE, agent)):
            self.view(ident, pid)
        clock = 1000.0
        self.assertEqual(K.tidy(clock), [])
        self.assertEqual(K.tidy(clock + K.ALONE_S - 1), [])
        viewer = self.hold(self.dir / "kirx/views" / ONE)                                # somebody opened it: the days start again
        self.assertEqual(K.tidy(clock + K.ALONE_S + 1), [])
        viewer.kill()
        viewer.wait()
        later = clock + K.ALONE_S + 2
        self.assertEqual(K.tidy(later), [])
        self.assertEqual([v["id"] for v in K.tidy(later + K.ALONE_S)], [ONE])
        self.assertEqual({v["id"] for v in K.alone()}, {TWO, THREE})

    def test_what_is_over_is_forgotten_unless_the_next_kitty_has_to_say_so(self):
        p = self.start("true")
        p.wait()
        here, gone = self.view(ONE, p.pid, start=1, kitty=os.getpid()), self.view(TWO, p.pid, start=1, kitty=p.pid)
        K.tidy(1.0)
        self.assertEqual((here.exists(), gone.exists()), (False, True))

    def test_still_running_lists_what_is_kept_and_can_end_it(self):
        pid = self.start("sleep", "60", cwd=self.dir).pid
        self.view(ONE, pid)
        with mock.patch.object(K, "views", wraps=K.views):
            row, = left.page(str(self.dir), lambda: [], "1")
        start = P.read(pid).start
        self.assertEqual((row["group"], row["title"], row["detail"], row["right"]), ("Kept running", "sleep", "running", palette.middle(self.dir.name, 18)))
        self.assertEqual(row["stop"], {"op": "kept-end", "pid": pid, "start": start})
        for action in (row["action"], row["stop"]):
            self.assertEqual({k: v for k, v in palette.validate_action(action, in_kitty=True).items()}, action)
        self.assertIsNone(palette.validate_action(row["stop"]))                          # not from a program in a pane
        boss = mock.Mock()
        with mock.patch.dict(sys.modules, {"kitty.fast_data_types": mock.Mock()}):
            K.act(boss, {**row["stop"], "start": start + 1})
            self.assertEqual(boss.mock_calls, [])
            K.act(boss, row["stop"])
        said, answer = boss.confirm.call_args.args
        self.assertEqual((said.title, said.line), ("End sleep?", "It is still running.\nIt will be lost."))
        answer(False)
        boss.run_background_process.assert_not_called()
        answer(True)
        self.assertEqual(boss.run_background_process.call_args.args[0][1:], ["left", "end", str(pid)])


class Closing(Folder):
    """A pane that shows a kept program: closing it ends the program, its window or kitty going away does not."""
    def setUp(self):
        super().setUp()
        import kittymux_ending
        self.E = kittymux_ending
        self.pid = self.start("sleep", "60").pid
        self.path = self.view(ONE, self.pid)
        child = types.SimpleNamespace(pid=os.getpid(), argv=["sleep", "60"], cwd="/x", current_cwd="/x", cmdline=["sleep", "60"], _kirx_kept=K.read(str(self.path)))
        self.window = types.SimpleNamespace(id=5, child=child, user_vars={})
        mock.patch.object(self.E, "_RT", types.SimpleNamespace(panes={}, since=0.0, timer=None)).start()
        mock.patch.dict(sys.modules, {"kittymux_timers": mock.Mock()}).start()
        self.hangup = mock.patch.object(P, "send").start()
        self.viewing = mock.patch.object(K, "_viewing", return_value=True).start()

    def test_a_pane_whose_viewer_became_a_shell_is_an_ordinary_one(self):
        self.assertIsNotNone(K.of(self.window))
        self.assertEqual(K.front(self.window.child), P.read(self.pid).fg)
        self.viewing.return_value = False
        self.assertIsNone(K.of(self.window))

    def test_its_window_or_kitty_goes(self):
        self.E.closing([self.window], kept_goes_on=True)
        self.assertEqual((self.hangup.mock_calls, self.E._RT.panes, self.path.exists()), ([], {}, True))

    def test_the_pane_or_its_tab_is_closed(self):
        self.E.closing([self.window])
        self.assertEqual([(c.args[0].pid, c.args[1]) for c in self.hangup.mock_calls], [(self.pid, signal.SIGHUP), (self.pid, signal.SIGCONT)])
        self.assertEqual((list(self.E._RT.panes), self.path.exists()), ([5], False))          # the next kitty does not open it again
        self.E.closing([self.window], kept_goes_on=True)                                       # kitty says both, one after the other
        self.assertEqual(self.hangup.call_count, 2)

    def test_the_question_knows_the_difference(self):
        import kittymux_ask as Q
        for whole, said in ((False, "It will be lost."), (True, "It keeps running.")):
            with mock.patch.object(Q, "resumable", return_value=False):
                self.window.child.foreground_processes = [{"pid": self.pid, "cmdline": ["sleep", "60"]}]
                self.window.at_prompt = False
                self.assertEqual(Q.words(Q.describe([self.window], whole=whole), "kitty")[1].split("\n")[-1], said)

    def test_the_layout_names_the_terminal_and_what_runs_there(self):
        note = 'kitty-unserialize-data={"id": 3}'
        line = ["launch", note, f"--var={K.VAR}=x", "--cwd=/x"]
        self.window.creation_spec = None
        got = K._as_launch_command(lambda w: list(line))(self.window)
        self.assertEqual(got, ["launch", note, f"--env={K.WAS}={ONE}:{self.pid}:{P.read(self.pid).start}", "--cwd=/x", "sleep", "60"])
        self.window.child._kirx_kept = None
        self.assertEqual(K._as_launch_command(lambda w: list(line))(self.window), line)


class Plan(Folder):
    SHELL = ["/bin/zsh"]

    def plan(self, on=True, lacking="", **call):
        with mock.patch.object(K, "enabled", return_value=on), mock.patch.object(K, "lacking", return_value=lacking):
            return K._plan(call, self.SHELL)

    def test_shells_and_agents_are_kept_and_nothing_else(self):
        was = f"{ONE}:12:34"
        for call, plan in (({}, (None, "")), ({"cmd": ["/bin/zsh"]}, (None, "")), ({"cmd": ["claude", "--resume"]}, (["claude", "--resume"], "")),
                           ({"cmd": ["/x/bin/kittymux", "sessions", "resume-prompt", "claude"]}, (["/x/bin/kittymux", "sessions", "resume-prompt", "claude"], "")),
                           ({"cmd": ["nvim"]}, None), ({"cmd": ["ssh", "host"]}, None), ({"overlay_for": 3}, None), ({"stdin": b"x"}, None), ({"hold": True}, None),
                           ({"remote_control_fd": 5}, None), ({"remote_control_passwords": {"p": []}}, None), ({"is_clone_launch": "x"}, None),
                           ({"env": {K.WAS: was}}, (None, was)), ({"env": {K.WAS: "../x"}}, (None, "")), ({"env": {K.WAS: K.NO}}, None)):
            with self.subTest(call=call):
                self.assertEqual(self.plan(**call), plan)

    def test_off_or_without_rex_it_is_an_ordinary_pane(self):
        self.assertIsNone(self.plan(on=False))
        self.assertIsNone(self.plan(lacking="no Rex server runs here"))
        with mock.patch.object(K, "server", return_value="/s"), mock.patch.object(K.os, "access", return_value=True):
            old = f"{ONE}:12:34"                              # what it stood for has ended, and the client is who says so
            self.assertEqual(self.plan(lacking="no Rex server runs here", env={K.WAS: old}), (None, old))
        # Turned off since: what still runs can be opened all the same.
        self.assertIsNotNone(self.plan(on=False, env={K.WAS: f"{ONE}:12:34"}))

    def test_a_pane_that_fails_to_be_kept_is_opened_as_kitty_would(self):
        seen = []

        def new_window(tab, use_shell=True, cmd=None, env=None):
            seen.append((use_shell, cmd, env))
            return "window"
        modules = {"kitty.fast_data_types": types.SimpleNamespace(get_options=dict), "kitty.utils": types.SimpleNamespace(resolved_shell=lambda _o: self.SHELL)}
        with mock.patch.dict(sys.modules, {"kitty": types.ModuleType("kitty"), **modules}), mock.patch.object(K, "_plan", side_effect=RuntimeError("no")), mock.patch.object(K, "_log"):
            self.assertEqual(K._new_window(new_window)(types.SimpleNamespace(args=None), cmd=["claude"], use_shell=False, env={K.WAS: "x", "A": "1"}), "window")
        self.assertEqual(seen, [(False, ["claude"], {K.WAS: "x", "A": "1"})])


LAYOUT = f"""new_os_window
layout splits
launch --env={K.WAS}={ONE}:10:1 --cwd=/one
launch --env={K.WAS}={TWO}:20:1 --cwd=/two

new_tab two
launch --env={K.WAS}={THREE}:30:1 claude

new_tab plain
launch nvim
focus
"""


class Reopen(Folder):
    def setUp(self):
        super().setUp()
        (self.dir / "sessions").mkdir()
        os.environ["KITTYMUX_REX_ENDPOINT"] = "unix:///nowhere"
        p = self.start("true")
        p.wait()
        self.kitty = p.pid                                   # a kitty that is gone
        self.saved = self.dir / f"sessions/autosave-{self.kitty}.kitty-session"
        self.saved.write_text(LAYOUT)

    def test_it_opens_the_layout_without_what_was_closed_since(self):
        pid = self.start("sleep", "60").pid
        self.view(ONE, pid, kitty=self.kitty)
        text = R.session(str(self.dir))
        self.assertIn(ONE, text)
        self.assertNotIn(TWO, text)
        self.assertNotIn(THREE, text)
        self.assertNotIn("new_tab two", text)                # a tab without a pane would open a shell nobody asked for
        self.assertIn("new_tab plain\nlaunch\nfocus", text)  # its folder and its place, not its program

    def test_what_was_opened_after_the_save_gets_a_tab(self):
        self.view(ONE, self.start("sleep", "60").pid, kitty=self.kitty)
        new = "0a1b2c3d-0000-4000-8000-000000000009"
        pid = self.start("sleep", "61", cwd=self.dir).pid
        self.view(new, pid, kitty=self.kitty)
        tail = R.session(str(self.dir)).split("new_tab")[-1]
        self.assertEqual(tail, f"\nlaunch --cwd={self.dir} --env={K.WAS}={new}:{pid}:{P.read(pid).start}\n")

    def test_what_another_server_has_is_not_opened_here(self):
        self.view(ONE, self.start("sleep", "60").pid, kitty=self.kitty, SERVER="unix:///elsewhere")
        self.assertEqual(R.session(str(self.dir)), "")

    def test_nothing_is_opened_twice(self):
        path = self.view(ONE, self.start("sleep", "60").pid, kitty=self.kitty)
        viewer = self.hold(path)
        self.assertEqual(R.session(str(self.dir)), "")
        viewer.kill()
        viewer.wait()
        self.view(ONE, self.start("sleep", "60").pid, kitty=os.getpid())         # its kitty lives: closed there, and listed as still running
        self.assertEqual(R.session(str(self.dir)), "")

    def test_after_a_reboot_the_last_layout_comes_back_if_it_was_kept(self):
        import shutil
        shutil.rmtree(self.dir / "kirx")
        self.assertEqual(R.session(str(self.dir)), LAYOUT.replace("launch nvim", "launch").replace(" claude", ""))
        self.saved.write_text("new_tab\nlaunch nvim\n")
        self.assertEqual(R.session(str(self.dir)), "")

    def test_nothing_runs_again_by_itself(self):
        note = lambda **more: "'kitty-unserialize-data=" + json.dumps({"id": 4, **more}) + "'"
        ask = "/x/bin/kittymux sessions resume-prompt --info '{\"a\": 1}'"
        busy = f"launch {note(cmd_at_shell_startup=['git', 'push'])} --env={K.WAS}={ONE}:1:1 --cwd=/a"
        self.assertEqual(R.inert(f"{busy}\nlaunch --cwd=/a make deploy\nlaunch --cwd=/a {ask}\n"),
                         f"launch {note()} --env={K.WAS}={ONE}:1:1 --cwd=/a\nlaunch --cwd=/a\nlaunch --cwd=/a {ask}\n")

    def test_a_kitty_closed_before_its_first_save_comes_back_the_same(self):
        two = [self.start("sleep", "60").pid for _ in range(2)]
        for block, pid in zip((ONE, TWO), two):
            self.view(block, pid, kitty=self.kitty)
        with mock.patch.object(R, "plain_start", return_value=True):         # and Rex is not there: the layout comes back all the same
            line = R.conf(str(self.dir), {"REX_SERVER": "unix:///nowhere", "XDG_RUNTIME_DIR": str(self.dir), "KITTY_CONFIG_DIRECTORY": str(self.dir), "KITTYMUX_REX_PERSIST": "1"})
        opened = Path(line.split()[1]).read_text()
        self.assertIn(TWO, opened)
        own = self.dir / f"sessions/autosave-{os.getpid()}.kitty-session"
        for _ in range(200):
            if own.exists():
                break
            time.sleep(.01)
        saved = own.read_text().split("\n", 1)[1]
        self.assertEqual((saved, "new_tab plain" in opened), (opened.partition("new_tab plain")[0], True))

    def test_who_starts_kitty_for_something_gets_that(self):
        for argv, plain in ((["kitty"], True), (["kitty", "-o", "a=b", "--start-as=maximized"], True), (["kitty", "nvim"], False), (["kitty", "-d", "/x"], False),
                            (["kitty", "--class=float"], False), (["kitty", "--session", "x"], False), (["kitty", "--config", "c", "htop"], False)):
            with self.subTest(argv=argv):
                self.assertEqual(R.plain_start(argv), plain)

    def test_a_startup_session_of_their_own_wins(self):
        conf, more = self.dir / "kitty.conf", self.dir / "more.conf"
        conf.write_text("include more.conf\n")
        for line, own in (("", False), ("startup_session none", False), ("startup_session ~/mine", True)):
            more.write_text(line + "\n")
            self.assertEqual(R.users_own(str(conf)), own)



if __name__ == "__main__":
    unittest.main()
