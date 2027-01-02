"""Tabs kept in Rex, without kitty and without Rex: what is kept, what runs without a window, and what may be ended."""
import gc
import io
import json
import os
import re
from pathlib import Path
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

sys.path[:0] = [os.path.dirname(os.path.abspath(__file__))]
from kept_folder import K, ONE, P, ROOT, THREE, TWO, Folder  # noqa: E402
import kittymux_left as left  # noqa: E402
import kittymux_mask as mask  # noqa: E402
import kittymux_pages as pages  # noqa: E402
import kittymux_palette as palette  # noqa: E402
import kittymux_requests as requests  # noqa: E402
import kittymux_resume as resume  # noqa: E402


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

    def test_a_pipe_with_the_name_of_a_terminal_holds_nobody_up(self):
        """kitty's own thread reads this folder. Nothing but a plain small file of this user is a view, and anything else counts as in use."""
        path = self.dir / "kirx/views" / ONE
        os.mkfifo(path)
        pid = self.start("sleep", "60").pid
        view = {"id": ONE, "pid": pid, "start": P.read(pid).start, "block": "block:" + ONE}
        code = f"""import sys; sys.path[:0] = [{str(ROOT / 'python')!r}]
import kittymux_kept as K, kittymux_rexapi
print(K.views(), K._in_use({str(path)!r}), K.of_block('block:{ONE}'), K.finish({view!r}))
try: print(K.hold('block:{ONE}'))
except kittymux_rexapi.ProtocolError: print('in use')"""
        for what in ("pipe", "far too long"):
            with self.subTest(what):
                got = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=10)
                self.assertEqual(got.stdout.split("\n")[:2], ["[] True None False", "in use"], got.stderr)
            path.unlink()
            path.write_text("A=b\n" * 20000)
        self.assertTrue(P.alive(pid, view["start"]))

    def test_only_a_server_of_this_computer_that_is_there(self):
        with mock.patch.object(K, "client", return_value=""):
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
        mine = self.dir / "client"
        with mock.patch.object(K, "CLIENT", str(mine)):
            self.assertEqual(K.lacking(), "kirX's native client is not built")
            mine.write_bytes(b"\x7fELF usage: kirx rex keep [-S SERVER] [--was BLOCK:PID:START] [--shell]")       # the one before this
            mine.chmod(0o755)
            self.assertEqual(K.lacking(), "kirX's native client is older than kirX")
            mine.write_bytes(b"\x7fELF" + K.USAGE)
            self.assertEqual(K.client(), "")
        self.assertIn(K.USAGE.decode(), (ROOT / "native/rex-attach/src/keep.rs").read_text())

    def test_the_settings_say_what_is_missing_in_one_line(self):
        row = lambda: next(r for r in pages.settings(str(self.dir), {}) if r["action"]["id"] == "rex-persist")
        with mock.patch.object(K, "lacking", return_value="no Rex server runs here"):
            self.assertEqual((row()["detail"], row()["toggle"]), ("", False))
            (self.dir / "rex-persist-on").touch()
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
        native = ROOT / "native/target/release/kirx-status"                    # the hook of an agent, without a terminal of its own
        log = self.dir / "kitty"
        log.write_text('#!/bin/sh\necho "$@" >"$0.log"\n')
        log.chmod(0o755)
        if native.exists():
            subprocess.run([native, "done"], env={**env, "PATH": f"{self.dir}:{os.environ['PATH']}"}, stdin=subprocess.DEVNULL, start_new_session=True, check=True)
            self.assertIn("@ --to unix:/new set-user-vars --match id:9 ", (self.dir / "kitty.log").read_text())
        # A request the agent asks is held for the pane that shows it now: its old kitty is gone, and nobody could answer there.
        asks = self.dir / "state/asks"
        asks.mkdir(parents=True)
        (asks / f".looking-{os.getpid()}").write_text("5")
        hook = subprocess.Popen([ROOT / "bin/mux-ask", "claude"], env={**env, "KITTYMUX_STATE": str(asks.parent), "MUX_ASK_WAIT": "5", "PATH": f"{self.dir}:{os.environ['PATH']}"},
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, start_new_session=True)
        hook.stdin.write(json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}))
        hook.stdin.close()
        request = asks / f"w{os.getpid()}.9.json"
        for _ in range(80):
            if request.exists() or hook.poll() is not None:
                break
            time.sleep(.05)
        held = request.exists() and json.loads(request.read_text())
        if held:
            request.with_suffix(".answer").write_bytes(requests.seal(held, "deny"))
        self.assertIn('"deny"', hook.stdout.read())
        hook.stdout.close()
        self.assertEqual(hook.wait(5), 0)
        now = dict(env)
        K.refresh(now)
        self.assertEqual((now["KITTY_WINDOW_ID"], now["KITTY_LISTEN_ON"], now["KITTY_PID"], "KITTY_PUBLIC_KEY" in now), ("9", "unix:/new", str(os.getpid()), False))
        self.assertEqual(shell(env), "9 unix:/new")
        # A kitty that was started from a kept shell hands REX_BLOCK on. Its panes are its own.
        inner = {**env, "KITTY_PID": str(os.getpid())}
        now = dict(inner)
        K.refresh(now)
        self.assertEqual((now, shell(inner)), (inner, "3 unix:/old 1:old"))


class Requests(Folder):
    def ask(self, block, command):
        """The permission hook of the agent in this terminal, and its request once it is held."""
        env = {**self.env, "REX_BLOCK": "block:" + block, "KITTY_PID": self.gone, "KITTY_WINDOW_ID": "3", "KITTYMUX_STATE": str(self.dir / "state"), "MUX_ASK_WAIT": "8",
               "PATH": f"{self.dir}:{os.environ['PATH']}"}
        hook = subprocess.Popen([ROOT / "bin/mux-ask", "claude"], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, start_new_session=True)
        self.addCleanup(lambda: (hook.kill(), hook.wait(), hook.stdout.close()))
        hook.stdin.write(json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}))
        hook.stdin.close()
        return hook, self.held(command)

    def held(self, command):
        for _ in range(100):
            for f in (self.dir / "state/asks").glob("w*.json"):
                if (held := json.loads(f.read_text()))["what"] == "Run: " + command:
                    return held
            time.sleep(.05)
        self.fail("no request is held")

    def show(self, block, window):
        path = self.dir / "kirx/views" / block
        path.write_text(re.sub(r"(?<=KITTY_WINDOW_ID=)\d+", str(window), path.read_text()))

    def test_an_answer_reaches_only_the_request_it_was_given_to_after_panes_moved(self):
        """One agent waits for an answer; its pane is closed and it is shown in another one; then a second agent asks in the pane where it was."""
        gone = self.start("true")
        gone.wait()
        self.gone = str(gone.pid)
        (self.dir / "kitty").write_text("#!/bin/sh\n")
        (self.dir / "kitty").chmod(0o755)
        (self.dir / "state/asks").mkdir(parents=True)
        (self.dir / f"state/asks/.looking-{os.getpid()}").write_text("5")
        for block, window in ((ONE, 9), (TWO, 12)):
            self.hold(self.view(block, self.start("sleep", "60").pid, kitty=os.getpid(), KITTY_WINDOW_ID=window, VIEWER=os.getpid()))
        nine, twelve = (f"w{os.getpid()}.{n}" for n in (9, 12))
        one, first = self.ask(ONE, "ls one")
        self.assertEqual(first["key"], nine)
        self.show(ONE, 12)
        self.show(TWO, 9)
        state, asks = self.dir / "state", self.dir / "state/asks"
        self.assertIsNone(requests.pending(state, twelve))                                 # its new pane offers nothing until it asks there
        with self.assertRaises((requests.Stale, OSError)):
            requests.submit(asks, twelve, "deny", first)
        os.killpg(one.pid, signal.SIGKILL)                                                 # the agent ended with its question open
        one.wait()
        (asks / f"{nine}.answer").write_bytes(requests.seal(first, "allow"))               # answered in that very moment: nobody read it
        two, second = self.ask(TWO, "ls two")
        self.assertEqual(second["key"], nine)
        with self.assertRaises(requests.Stale):
            requests.submit(asks, nine, "deny", first)                                     # a card that still shows the first one
        time.sleep(.5)
        self.assertIsNone(two.poll(), "the answer to the first request decided the second")
        self.assertTrue(requests.submit(asks, nine, "deny", second))
        self.assertIn('"deny"', two.stdout.read())


    def test_a_question_goes_along_to_the_pane_that_shows_its_agent_now(self):
        """kitty is closed while an agent waits for an answer, and the next one shows it: there it can be answered, and where it was it cannot."""
        asks = self.dir / "state/asks"
        asks.mkdir(parents=True)
        (self.dir / "kitty").write_text(f"#!/bin/sh\necho \"$*\" >>{self.dir}/said\n")
        (self.dir / "kitty").chmod(0o755)
        for late in (False, True):                                                          # late: answered just before it closed, and the answer counts
            with self.subTest(answered_before=late):
                old = self.start("sleep", "60")
                self.gone = str(old.pid)
                (asks / f".looking-{old.pid}").write_text("5")
                block = TWO if late else ONE
                path = self.view(block, self.start("sleep", "60").pid, kitty=old.pid, KITTY_WINDOW_ID=3, KITTY_LISTEN_ON="unix:/new")
                viewer = self.hold(path)
                hook, first = self.ask(block, f"ls {late}")
                was, now = f"w{old.pid}.3", f"w{os.getpid()}.9"
                self.assertEqual(first["key"], was)
                if late:
                    os.kill(hook.pid, signal.SIGSTOP)
                    self.assertTrue(requests.submit(asks, was, "deny", first))
                viewer.kill()
                old.kill()
                old.wait()
                path.write_text(path.read_text().replace(f"KITTY_PID={old.pid}", f"KITTY_PID={os.getpid()}").replace("KITTY_WINDOW_ID=3", "KITTY_WINDOW_ID=9"))
                self.hold(path)
                (asks / f".looking-{os.getpid()}").write_text("5")
                said = self.dir / "said"
                said.write_text("")
                if late:
                    os.kill(hook.pid, signal.SIGCONT)
                else:
                    for _ in range(40):
                        if (there := requests.pending(asks.parent, now)) is not None:
                            break
                        time.sleep(.05)
                    self.assertEqual({**(there or {}), "key": was}, first)
                    mark = f"kirx-ask:{first['id']} Allow Bash?"                            # by this a pane's bell and its card know a held request
                    for _ in range(40):
                        if (told := [line for line in said.read_text().splitlines() if mark in line and "id:9" in line]):
                            break
                        time.sleep(.05)
                    self.assertTrue(told, said.read_text())
                    self.assertEqual(list(asks.glob("w*")), [asks / f"{now}.json"])
                    with self.assertRaises((requests.Stale, OSError)):
                        requests.submit(asks, was, "deny", first)
                    self.assertTrue(requests.submit(asks, now, "deny", there))
                self.assertIn('"deny"', hook.stdout.read())
                self.assertEqual(list(asks.glob("w*")), [])


    def test_a_question_is_never_held_where_its_agent_is_not_shown(self):
        """`rex attach` by hand: in another pane it goes along, and outside kitty there is no pane for it, so the agent asks itself."""
        asks = self.dir / "state/asks"
        asks.mkdir(parents=True)
        (self.dir / "kitty").write_text("#!/bin/sh\n")
        (self.dir / "kitty").chmod(0o755)
        hold = f"import os,sys; sys.path.insert(0, {str(ROOT / 'python')!r}); import kittymux_kept as K; f=K.hold('block:'+sys.argv[1]); print(1, flush=True); sys.stdin.read()"
        for block, here, knows in ((ONE, {"KITTY_PID": str(os.getpid()), "KITTY_WINDOW_ID": "9", "KITTY_LISTEN_ON": "unix:/new"}, True),
                                   (TWO, {"KITTY_PID": str(os.getpid()), "KITTY_WINDOW_ID": "9", "KITTY_LISTEN_ON": "unix:/new"}, False),     # a kitty without kirX
                                   (THREE, {}, False)):
            with self.subTest(here=here, knows=knows):
                old = self.start("sleep", "60")                                            # the kitty it was in lives, and its pane shows something else
                (asks / f".looking-{old.pid}").write_text("5")
                new = asks / f".looking-{os.getpid()}"
                new.write_text("5") if knows else new.unlink(missing_ok=True)
                # The agent, which starts its hooks in a session of their own.
                ask = json.dumps({"tool_name": "Bash", "tool_input": {"command": f"ls {block[-1]}{knows}"}})
                agent = subprocess.Popen(["sh", "-c", 'read x; printf %s "$0" | setsid "$1" claude; :', ask, ROOT / "bin/mux-ask"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=False,
                                         start_new_session=True, env={**self.env, "REX_BLOCK": "block:" + block, "KITTY_PID": str(old.pid), "KITTY_WINDOW_ID": "1", "KITTYMUX_STATE": str(self.dir / "state"),
                                                                      "MUX_ASK_WAIT": "8", "PATH": f"{self.dir}:{os.environ['PATH']}"})
                self.addCleanup(lambda p=agent: (p.kill(), p.wait(), p.stdout.close()))
                path = self.view(block, agent.pid, kitty=old.pid, KITTY_WINDOW_ID=3, KITTY_LISTEN_ON="unix:/old")
                viewer = self.hold(path)
                path.write_text(path.read_text().replace("VIEWER=1\n", f"VIEWER={viewer.pid}\n"))
                was = str(old.pid)
                agent.stdin.write(b"\n")
                agent.stdin.close()
                first = self.held(f"ls {block[-1]}{knows}")
                self.assertEqual(first["key"], f"w{was}.3")
                viewer.kill()
                viewer.wait()
                p = subprocess.Popen([sys.executable, "-c", hold, block], env={**self.env, "PATH": os.environ["PATH"], **here}, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
                self.addCleanup(lambda p=p: (p.kill(), p.wait(), p.stdin.close(), p.stdout.close()))
                self.assertEqual(p.stdout.readline(), b"1\n")
                view = K.read(str(path))
                self.assertEqual((view["viewer"], view["env"], view["kitty"]), (p.pid, here, int(here.get("KITTY_PID", was))))
                deadline = time.monotonic() + 4
                while (held := sorted(f.name for f in asks.glob("w*"))) not in ([f"w{os.getpid()}.9.json"], []):
                    self.assertLess(time.monotonic(), deadline, held)
                    time.sleep(.02)
                self.assertEqual(held, [f"w{os.getpid()}.9.json"] if knows else [])
                if knows:
                    self.assertTrue(requests.submit(asks, f"w{os.getpid()}.9", "deny", requests.pending(asks.parent, f"w{os.getpid()}.9")))
                self.assertEqual(b'"deny"' in agent.stdout.read(), knows)

    def test_what_is_shown_outside_kitty_has_no_pane_to_tell(self):
        gone, log = self.start("true"), self.dir / "kitty"
        gone.wait()
        log.write_text('#!/bin/sh\necho "$@" >>"$0.log"\n')
        log.chmod(0o755)
        self.hold(self.view(ONE, self.start("sleep", "60").pid, VIEWER=os.getpid()))
        path = self.dir / "kirx/views" / ONE
        path.write_text("".join(line for line in path.read_text().splitlines(True) if not line.startswith("KITTY_")))
        env = {**self.env, "REX_BLOCK": "block:" + ONE, "KITTY_PID": str(gone.pid), "KITTY_WINDOW_ID": "3", "KITTY_LISTEN_ON": "unix:/old", "PATH": f"{self.dir}:{os.environ['PATH']}"}
        said = subprocess.run(["bash", "-c", '. lib/kept.sh; echo "<${KITTY_WINDOW_ID-}${KITTY_LISTEN_ON-}${KITTY_PID-}>"'], cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(said.stdout, "<>\n")
        native = ROOT / "native/target/release/kirx-status"
        if native.exists():
            subprocess.run([native, "done"], env=env, stdin=subprocess.DEVNULL, start_new_session=True, check=True)
            self.assertFalse((self.dir / "kitty.log").exists())


class Asking(Folder):
    """Nobody's tabs are kept before they say so, and an answer is asked for once."""
    def offer(self, lacking=""):
        with mock.patch.object(K, "lacking", return_value=lacking):
            return [it["action"]["op"] for it in left.offer(str(self.dir))]

    def test_it_asks_until_there_is_an_answer(self):
        env = {"KITTYMUX_STATE": str(self.dir)}
        mock.patch.dict(os.environ, env).start()
        os.environ.pop("KITTYMUX_REX_PERSIST", None)
        self.assertEqual((K.enabled(), self.offer(), self.offer("no Rex server runs here")), (False, ["kept-on", "kept-off"], []))
        for op, on, file in (("kept-off", False, "rex-persist-off"), ("kept-on", True, "rex-persist-on")):
            action = palette.validate_action({"op": op}, in_kitty=True)
            self.assertIsNone(palette.validate_action({"op": op}))                # not from a program in a pane
            K.act(mock.Mock(), action)
            self.assertEqual((K.enabled(), self.offer(), [f.name for f in self.dir.glob("rex-persist*")]), (on, [], [file]))

    def test_what_somebody_chose_before_holds(self):
        for files, env, on in ((["rex-persist-on"], {}, True), (["rex-persist-off"], {}, False), (["rex-persist-on", "rex-persist-off"], {}, False),
                               ([], {"KITTYMUX_REX_PERSIST": "0"}, False), (["rex-persist-off"], {"KITTYMUX_REX_PERSIST": "1"}, True)):
            with self.subTest(files=files, env=env), tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"KITTYMUX_STATE": d, **env}):
                for f in files:
                    (Path(d) / f).touch()
                with mock.patch.object(K, "lacking", return_value=""):
                    self.assertEqual((K.enabled(), left.offer(d)), (on, []))


class Ending(Folder):
    def bash(self, *script):
        """A shell on a terminal of its own, at its prompt."""
        import pty
        pid, fd = pty.fork()
        if not pid:
            os.execvpe("bash", ["bash", "--norc", "--noprofile", "-i"], {**os.environ, "PS1": "$ ", "HISTFILE": ""})
        self.addCleanup(lambda: (self.kill(pid), os.close(fd)))
        self.fd = fd
        for line in ("", *script):
            os.read(fd, 1000)
            os.write(fd, line.encode() + b"\n")
            time.sleep(.15)
        time.sleep(.2)
        return pid

    def until(self, good):
        end = time.monotonic() + 5
        while not good():
            self.assertLess(time.monotonic(), end)
            time.sleep(.02)

    def kill(self, pid):
        try:
            os.killpg(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
        except (ProcessLookupError, ChildProcessError):
            pass

    def test_a_shell_that_waits_for_an_answer_is_not_called_idle_or_ended(self):
        """Nobody can tell it from one at its prompt (`read -e` edits the line as a prompt does), so nothing here says or does so."""
        pid = self.bash("read -e -p 'Active task ' x")
        self.view(ONE, pid, PROMPT=1)                                                    # as an older viewer wrote it
        row, = left.kept_items(K.alone())
        self.assertRegex(" ".join((row["title"], row["detail"])), r"^bash \d+s$")
        run = lambda *args: subprocess.run([ROOT / "bin/kirx", "left", *args], env={**os.environ, "KITTYMUX_STATE": str(self.dir)}, capture_output=True, text=True)
        self.assertEqual((run("end", "idle").returncode, "prompt" in run().stdout), (2, False))
        self.assertIsNone(palette.validate_action({"op": "kept-idle"}, in_kitty=True))
        self.assertTrue(P.alive(pid, K.read(str(self.dir / "kirx/views" / ONE))["start"]))

    def test_nothing_that_a_window_shows_is_ended(self):
        pid = self.bash()
        path = self.view(ONE, pid)
        view = K.read(str(path))
        self.hold(path)                                                                  # opened since the list was drawn
        self.assertFalse(K.finish(view))
        self.assertTrue(P.alive(pid, view["start"]))

    def test_a_file_that_cannot_be_read_is_taken_for_one_in_use(self):
        """Its program knows its terminal, so it is found without the file. Whether a window shows it cannot be said: it is not listed, not ended
        and its file stays."""
        rex = self.dir / "rex-server"
        rex.symlink_to(shutil.which("python3"))
        code = "import subprocess,sys\nprint(subprocess.Popen(['sleep','70'],env={'REX_BLOCK':sys.argv[1],'KIRX_KEPT':'s','XDG_RUNTIME_DIR':sys.argv[2]},start_new_session=True).pid,flush=True)\nsys.stdin.read()"
        server = subprocess.Popen([str(rex), "-c", code, "block:" + ONE, str(self.dir)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        pid = int(server.stdout.readline())
        self.addCleanup(lambda: (self.kill(pid), server.kill(), server.wait(), server.stdin.close(), server.stdout.close()))
        view, = K.alone()
        self.assertEqual((view["pid"], view["id"]), (pid, ONE))                          # no file at all: ours, and without a window
        path = self.view(ONE, pid)
        viewer = self.hold(path)
        whole = path.read_text()
        for what, spoil, mend in (("no permission", lambda: path.chmod(0), lambda: path.chmod(0o600)), ("garbled", lambda: path.write_text("PID=\n"), lambda: path.write_text(whole))):
            spoil()
            with self.subTest(what):
                self.assertIs(K.finish(view), False)
                self.assertEqual((K.alone(), K.of_block("block:" + ONE)), ([], None))
                self.assertTrue(P.alive(pid, view["start"]) and path.exists())
            mend()
        viewer.kill()
        viewer.wait()
        path.write_text("PID=\n")                                                         # and nobody has it: a person can still end what runs there
        self.assertEqual([v["pid"] for v in K.alone()], [pid])

    def test_still_running_has_the_oldest_first(self):
        for n, ident in enumerate((ONE, TWO)):
            os.utime(self.view(ident, self.start("sleep", "60").pid), (time.time() - n * 60,) * 2)
        self.assertEqual([r["action"]["block_id"] for r in left.kept_items(K.alone())], ["block:" + TWO, "block:" + ONE])

    def test_still_running_lists_what_is_kept_and_can_end_it(self):
        pid = self.start("sleep", "60", cwd=self.dir).pid
        self.view(ONE, pid)
        with mock.patch.object(K, "views", wraps=K.views):
            row, = left.page(str(self.dir), lambda: [], "1")
        start = P.read(pid).start
        self.assertEqual((row["group"], row["title"], row["right"]), ("Kept running", "sleep", palette.middle(self.dir.name, 18)))
        self.assertRegex(row["detail"], r"^\d+s$")
        self.assertEqual(row["stop"], {"op": "kept-end", "pid": pid, "start": start, "block": "block:" + ONE})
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
        self.assertEqual(boss.run_background_process.call_args.args[0][1:], ["left", "end", str(pid), "--seen", f"{pid}:{start}:sleep"])

    def test_only_what_the_question_named_is_ended(self):
        """A job began while the question was open: it asks again, with the new name."""
        pid = self.bash()
        view, boss = K.read(str(self.view(ONE, pid))), mock.Mock()
        action = {"op": "kept-end", "pid": pid, "start": view["start"], "block": "block:" + ONE}
        ask = lambda: (K.act(boss, action), boss.confirm.call_args.args)[1]              # noqa: E731
        with mock.patch.dict(sys.modules, {"kitty.fast_data_types": mock.Mock()}):
            said, answer = ask()
            self.assertEqual(said.title, "End bash?")
            os.write(self.fd, b"sleep 50\n")
            deadline = time.monotonic() + 3
            while K.command(view) != ["sleep", "50"]:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.02)
            answer(True)
            call = boss.run_background_process.call_args
            got = subprocess.run([ROOT / "bin/kirx", *call.args[0][1:]], env={**os.environ, "KITTYMUX_STATE": str(self.dir)}, capture_output=True, text=True)
            self.assertEqual((K.command(view), got.returncode), (["sleep", "50"], getattr(K, "CHANGED", 3)), got.stderr)
            call.kwargs["notify_on_death"](got.returncode << 8, None)
            said, answer = boss.confirm.call_args.args
            self.assertEqual((boss.confirm.call_count, said.title), (2, "End sleep?"))
            answer(True)
            got = subprocess.run([ROOT / "bin/kirx", *boss.run_background_process.call_args.args[0][1:]], env={**os.environ, "KITTYMUX_STATE": str(self.dir)}, capture_output=True, text=True)
            self.assertEqual((got.returncode, P.alive(pid, view["start"])), (0, False), got.stderr)

    def test_the_same_process_with_another_program_counts_as_changed(self):
        pid = self.bash()
        view = K.read(str(self.view(ONE, pid)))
        seen = K.now(view)
        os.write(self.fd, b"exec sleep 50\n")
        self.until(lambda: K.command(view) == ["sleep", "50"])
        self.assertEqual((K.finish(view, seen), K.command(view)), (None, ["sleep", "50"]))

    def test_the_question_names_the_jobs_of_a_shell(self):
        """They end with it. What was detached does not, and is not named; a job that began meanwhile asks again."""
        pid = self.bash("sleep 41 &", "(trap '' INT; sleep 42) & cat | cat", "\x1a", "setsid sleep 43 & nohup sleep 44 >/dev/null 2>&1 </dev/null &")
        view, boss = K.read(str(self.view(ONE, pid))), mock.Mock()
        action = {"op": "kept-end", "pid": pid, "start": view["start"], "block": "block:" + ONE}
        seen = K.now(view)
        self.assertEqual(K.said(seen), ("bash", ["sleep", "sleep", "cat"]))
        K.act(boss, action)
        self.assertEqual(boss.confirm.call_args.args[0].line, "It is still running.\nIn the background: sleep, sleep and 1 more.\nAll of it will be lost.")
        os.write(self.fd, b"sleep 45 &\n")
        self.until(lambda: len(K.said(K.now(view))[1]) == 4)
        self.assertIsNone(K.finish(view, seen))
        self.assertTrue(P.alive(pid, view["start"]))
        now = K.now(view)
        self.assertEqual(K.said(now)[1], ["sleep", "sleep", "cat", "sleep"])
        self.assertTrue(K.finish(view, now))

    def test_the_card_looks_at_one_file_not_at_every_process(self):
        """It is kitty's own thread that asks."""
        pid = self.start("sleep", "60").pid
        path, boss = self.view(ONE, pid), mock.Mock()
        action = {"op": "kept-end", "pid": pid, "start": P.read(pid).start, "block": "block:" + ONE}
        with mock.patch.object(K, "_strays", side_effect=AssertionError("it walked")):
            K.act(boss, action)
            self.assertEqual(boss.confirm.call_args.args[0].title, "End sleep?")
            self.hold(path)
            K.act(boss, action)                                                          # a window shows it by now
        self.assertEqual(boss.confirm.call_count, 1)
        with mock.patch.object(K, "_strays", return_value=[]) as walk:
            K.act(boss, {**action, "block": "block:" + TWO})                             # no file says anything about this one
            walk.assert_called_once()

    def test_a_folder_with_an_escape_in_its_name_is_shown_without_it(self):
        where = self.dir / "a\x1b]0;x\x07b"
        where.mkdir()
        pid = self.start("sleep", "60", cwd=where).pid
        self.view(ONE, pid)
        row, = left.kept_items(K.alone())
        self.assertTrue(all(c.isprintable() for c in row["help"] + row["right"]), row)
        from kirx_cli import left as cli
        with mock.patch.object(cli, "_in_rex", return_value=[]), mock.patch("sys.stdout", io.StringIO()) as said, mock.patch.dict(os.environ, {"KITTYMUX_STATE": str(self.dir), "NO_COLOR": "1"}), \
                mock.patch.object(cli.kittymux_left, "load", return_value=[{"pid": 1, "name": "x\x1b[2J", "where": "\x1b]0;x\x07w", "t": time.time()}]), mock.patch.object(cli, "c", lambda _code, text: text):
            cli.left_cmd([])
        self.assertIn(str(pid), said.getvalue())
        self.assertTrue(all(c.isprintable() or c == "\n" for c in said.getvalue()), said.getvalue())
        with mock.patch.object(cli.sys, "stdin", mock.Mock(isatty=lambda: True)), mock.patch("builtins.input", return_value="n") as asked:
            self.assertIsNone(cli._end(K.alone()[0], ""))
        self.assertTrue(asked.call_args.args[0].isprintable(), asked.call_args)

    def test_only_what_is_kept_says_that_delete_ends_it(self):
        self.assertEqual([pages.running(row).keys for row in ({"stop": {"op": "kept-end"}}, {"action": {}}, {})], ["Enter opens it    Delete ends it", "Enter opens it", "Enter opens it"])

    def test_all_ends_nothing_that_is_kept(self):
        pid = self.start("sleep", "60").pid
        view = K.read(str(self.view(ONE, pid)))
        run = lambda *args: subprocess.run([ROOT / "bin/kirx", "left", *args], env={**os.environ, "KITTYMUX_STATE": str(self.dir)}, capture_output=True, text=True)
        self.assertEqual((run("end", "all").returncode, P.alive(pid, view["start"]), "all" in run().stdout), (0, True, False))
        self.assertEqual((run("end", str(pid)).returncode, P.alive(pid, view["start"])), (0, False))

    def test_shells_that_rex_started_again_are_in_the_same_list(self):
        """Same folder, same name: the age tells them apart, and each can be ended."""
        viewer = self.dir / "rex-server"
        viewer.symlink_to(shutil.which("python3"))
        code = "import os,subprocess,sys,time\nfor b in sys.argv[1:]: print(subprocess.Popen(['sleep','70'],env={'REX_BLOCK':b},start_new_session=True).pid,flush=True)\nsys.stdin.read()"
        made = [f"{int((time.time() - ago) * 1000):012x}" for ago in (300, 90)]
        one, two = (f"{m[:8]}-{m[8:]}-7000-8000-000000000001" for m in made)             # Rex started both just now, and made them at different times
        rex = subprocess.Popen([str(viewer), "-c", code, "block:" + two, "block:" + one, "block:" + THREE], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=self.dir)
        pids = [int(rex.stdout.readline()) for _ in range(3)]
        self.addCleanup(lambda: ([self.kill(p) for p in pids], rex.kill(), rex.wait(), rex.stdin.close(), rex.stdout.close()))
        rows = [{"block_id": "block:" + b, "session_id": "session:" + THREE, "window_id": "window:" + THREE, "name": name, "program": "sleep", "folder": "/x",
                 "state": "running", "age": "1s"} for b, name in ((one, "kirX"), (two, "kirX"), (THREE, "mine"))]
        import kittymux_rexclient as RC
        page = lambda: left.page(str(self.dir), lambda: [1], "1")                         # noqa: E731
        with mock.patch.object(RC, "running", return_value=rows), mock.patch.object(RC, "running_server", return_value="x"):
            kept = page()
            old = self.start("true")                                                     # kitty was closed meanwhile: the file still names what ended
            old.wait()
            shown, file = self.view(one, old.pid, start=1), self.view(two, old.pid, start=1)
            self.assertEqual(page(), kept)
            viewer = self.hold(shown)                                                     # and while a window has one, that one is not in the list
            self.assertEqual(page(), [r for r in kept if r["action"]["block_id"] != "block:" + one])
            viewer.kill()
            viewer.wait()
            third = next(v for v in K.alone(theirs={"block:" + two: ("", "")}) if v["id"] == two)
            self.assertTrue(K.finish(third))
            self.assertEqual((P.alive(third["pid"], third["start"]), file.exists()), (False, False))
            rows[:] = [r for r in rows if r["block_id"] != "block:" + two]
            self.assertEqual(page(), [r for r in kept if r["action"]["block_id"] != "block:" + two])
        self.assertEqual([r["group"] for r in kept], ["Kept running"] * 2 + ["Rex"])      # somebody's own session is not ours
        self.assertEqual([(r["stop"]["pid"], r["detail"][:2]) for r in kept[:2]], [(pids[1], "5m"), (pids[0], "1m")])
        for r in kept[:2]:
            self.assertEqual((r["title"], r["right"], r["action"]["window_id"]), ("sleep", palette.middle(self.dir.name, 18), "window:" + THREE))
            self.assertEqual(palette.validate_action(r["stop"], in_kitty=True), r["stop"])
        boss = mock.Mock()
        K.act(boss, kept[0]["stop"])
        self.assertEqual(boss.confirm.call_args.args[0].title, "End sleep?")


class Closing(Folder):
    """A pane that shows a kept program: closing it ends the program, its window or kitty going away does not."""
    def setUp(self):
        super().setUp()
        import kittymux_ending
        self.E = kittymux_ending
        self.pid = self.start("sleep", "60").pid
        self.path = self.view(ONE, self.pid)
        child = type("Child", (types.SimpleNamespace,), {})(pid=os.getpid(), argv=["sleep", "60"], cwd="/x", current_cwd="/x", cmdline=["sleep", "60"], _kirx_kept=K.read(str(self.path)))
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
        self.window.child.child_fd = 5
        with mock.patch.object(os, "tcgetpgrp", return_value=77):
            self.assertEqual((K.front(self.window.child), K.root(self.window.child)), (77, self.window.child.pid))      # the shell, not what runs on in Rex

    def test_its_window_or_kitty_goes(self):
        self.E.closing([self.window], kept_goes_on=True)
        self.assertEqual((self.hangup.mock_calls, self.E._RT.panes, self.path.exists()), ([], {}, True))

    def test_the_pane_or_its_tab_is_closed(self):
        self.E.closing([self.window])
        self.assertEqual([(c.args[0].pid, c.args[1]) for c in self.hangup.mock_calls], [(self.pid, signal.SIGHUP), (self.pid, signal.SIGCONT)])
        self.assertEqual((list(self.E._RT.panes), self.path.exists()), ([5], False))          # the next kitty does not open it again
        self.E.closing([self.window], kept_goes_on=True)                                       # kitty says both, one after the other
        self.assertEqual(self.hangup.call_count, 2)

    def test_a_number_that_another_program_has_by_now_ends_nothing(self):
        self.window.child._kirx_kept = {**self.window.child._kirx_kept, "start": P.read(self.pid).start - 1}
        self.E.closing([self.window])
        self.assertEqual((self.hangup.mock_calls, self.E._RT.panes), ([], {}))                 # the helper hears nothing of it

    def test_only_the_viewer_that_has_the_file_open_shows_it(self):
        """A file that was left behind names a number that an ordinary shell has by now."""
        child = self.window.child
        child._kirx_kept, child._kirx_keeps = None, True
        self.path = self.view(ONE, self.pid, VIEWER=child.pid, KITTY_PID=os.getpid(), KITTY_WINDOW_ID=5)
        self.window.user_vars = {K.VAR: K.was(K.read(str(self.path)))}
        for what in ("nobody has it", "another window has it"):
            with self.subTest(what), mock.patch.object(K, "Kept", return_value=type(child)):
                self.assertIsNone(K.of(self.window))
                self.assertFalse(K.adopt(self.window))
                with mock.patch.object(P, "snapshot", return_value=None):
                    self.E.closing([self.window])
                self.assertEqual((self.hangup.mock_calls, self.path.exists()), ([], True))
            holder = self.hold(self.path) if what[0] == "n" else holder
        child.pid = holder.pid
        self.assertEqual(K.of(self.window)["id"], ONE)
        with mock.patch.object(K, "Kept", return_value=type(child)):
            self.assertTrue(K.adopt(self.window))

    def test_a_tab_closed_on_purpose_ends_with_kitty_and_an_open_one_goes_on(self):
        import kittymux_undo as U
        boss = types.SimpleNamespace(window_id_map={5: self.window}, os_window_map={})
        for hidden, sent in ((set(), 0), ({"5"}, 2)):
            with mock.patch.object(U, "windows", return_value=hidden), mock.patch.object(U, "leaving") as left:
                self.E.leaving(boss)
                left.assert_called_once_with(boss, 0)
            self.assertEqual((self.hangup.call_count, self.path.exists()), (sent, not hidden))

    def test_undo_may_take_it_out_of_sight(self):
        import kittymux_undo as U
        tab, other = [self.window], []
        self.window.overlay_parent = None
        self.assertTrue(U._may(types.SimpleNamespace(), types.SimpleNamespace(tabs=[tab, other]), tab, None))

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
        ours, theirs = (types.SimpleNamespace(base_dir=d) for d in (str(self.dir / "state/sessions/.pending-x"), "/home/me"))
        with mock.patch.dict(os.environ, {"KITTYMUX_STATE": str(self.dir / "state")}):
            got = K._as_launch_command(lambda w, o: list(line))(self.window, ours)
            self.assertEqual(got, ["launch", note, f"--env={K.WAS}={ONE}:{self.pid}:{P.read(self.pid).start}", "--cwd=/x", "sleep", "60"])
            # A session the user saves for themselves is for another day: no mark of this one in it.
            self.assertEqual(K._as_launch_command(lambda w, o: list(line))(self.window, theirs), ["launch", note, "--cwd=/x"])
            self.window.child._kirx_kept = None
            self.assertEqual(K._as_launch_command(lambda w, o: list(line))(self.window, theirs), line)

    def test_no_variable_of_a_pane_is_in_a_layout_we_save(self):
        secret = "x" * 24
        note = "kitty-unserialize-data=" + json.dumps({"id": 3, "cmd_at_shell_startup": [f"A_TOKEN={secret}", "make", "deploy"]})
        line = ["launch", note, f"--env=A_TOKEN={secret}", f"--env=KITTY_SI_RUN_COMMAND_AT_STARTUP=x {secret}", "--env=LANG=C", "--env=EDITOR=vi", "--cwd=/x"]
        ours = types.SimpleNamespace(base_dir=str(self.dir / "state/sessions"))
        self.window.creation_spec = None
        for kept in (self.window.child._kirx_kept, None):                                  # every pane, also one that Rex does not keep
            self.window.child._kirx_kept = kept
            with mock.patch.dict(os.environ, {"KITTYMUX_STATE": str(self.dir / "state")}), mock.patch.object(K, "front", return_value=self.pid):
                got = K._as_launch_command(lambda w, o: list(line))(self.window, ours)
            self.assertNotIn(secret, " ".join(got))
            self.assertEqual([t for t in got if t.startswith("--env=") and K.WAS not in t], [])


    def test_no_secret_of_a_kept_agent_is_in_a_layout(self):
        secret = "x" * 24
        ours = types.SimpleNamespace(base_dir=str(self.dir / "state/sessions"))
        self.window.user_vars = {"kittymux_sid": "x1"}
        note = lambda run: "kitty-unserialize-data=" + json.dumps({"id": 3, "cmd_at_shell_startup": run})
        ask = lambda *more: [K.CLI, "resume-prompt", "--info", resume.prompt_info("claude", "exact", "x1", ["claude", *more], ["claude", *more, "--resume", "x1"])]
        limit, held = ["--settings", json.dumps({"apiKey": secret})], "--settings held a secret"
        plain, asking = ["claude", "--api-key", secret, "--model", "m"], ["python3", "kittymux", "resume-prompt", "--info", "x"]
        own = ["claude", "--env=A=b", *plain[1:]]                                          # a word of the agent's that looks like one of kitty's
        for spec, runs, end, why in ((own, own, ["claude", "--env=A=b", "--model", "m"], ""), (plain, plain, ["claude", "--model", "m"], ""), ([], plain, ["claude", "--model", "m"], ""), (["claude", *limit], ["claude", *limit], None, held),
                                     (ask(*plain[1:]), asking, ask("--model", "m"), ""), (ask(*limit), asking, None, held), (ask(), asking, ask(), "")):
            self.window.creation_spec = types.SimpleNamespace(cmd=spec) if spec else None
            with self.subTest(spec=spec, runs=runs), mock.patch.dict(os.environ, {"KITTYMUX_STATE": str(self.dir / "state")}), \
                    mock.patch.object(K, "agent", return_value=runs), mock.patch.object(K, "front", return_value=self.pid), mock.patch.object(P, "command", return_value=runs):
                got = K._as_launch_command(lambda w, o: ["launch", note(runs), "--cwd=/x", *spec])(self.window, ours)
                self.assertFalse(secret in " ".join(got) or mask.HIDDEN in " ".join(got), got)
                if why:
                    self.assertEqual(got[-4:-1], [K.CLI, "resume-prompt", "--note"])
                    self.assertTrue(why in got[-1] and "x1" in got[-1], got)
                else:
                    self.assertEqual(got[got.index("--cwd=/x") + 1:], end)


    def test_no_secret_is_in_the_layout_of_a_pane_that_is_only_opening(self):
        """No file says yet what it shows, or its program still waits for its command. Then it is what it was asked to run, and what it showed before."""
        secret = "x" * 24
        ours = types.SimpleNamespace(base_dir=str(self.dir / "state/sessions"))
        note = lambda run: "kitty-unserialize-data=" + json.dumps({"id": 3, "cmd_at_shell_startup": run})
        ask = lambda *more: [K.CLI, "resume-prompt", "--info", resume.prompt_info("claude", "exact", "x1", ["claude", *more], ["claude", *more, "--resume", "x1"])]
        run, child, view = ["claude", "--api-key", secret, "--model", "m"], self.window.child, self.window.child._kirx_kept
        child._kirx_keeps, child._kirx_was, old = True, f"{TWO}:12:345", f"--env={K.WAS}={TWO}:12:345"
        for what, known, viewing, now in (("no file yet", None, True, []), ("its program waits", view, True, [K.CLIENT, K.CLI, "rex", "shell", "/x"]), ("Rex did not come", None, False, run)):
            child._kirx_kept, self.viewing.return_value = known, viewing
            for spec, end in ((run, ["claude", "--model", "m"]), (ask(*run[1:]), ask("--model", "m")), (None, [])):
                self.window.creation_spec = types.SimpleNamespace(cmd=spec)
                with self.subTest(what, spec=spec), mock.patch.dict(os.environ, {"KITTYMUX_STATE": str(self.dir / "state")}), \
                        mock.patch.object(P, "command", return_value=now), mock.patch.object(K, "front", return_value=-1 if viewing else self.pid):
                    got = K._as_launch_command(lambda w, o: ["launch", note(run), "--cwd=/x", *(spec or ())])(self.window, ours)
                    self.assertNotIn(secret, " ".join(got))
                    self.assertEqual(got[got.index("--cwd=/x") + 1:], end)
                    self.assertEqual([t for t in got if K.WAS in t], [old] if known is None and viewing else [f"--env={K.WAS}={K.was(view)}"] if known else [])


class Saving(unittest.TestCase):
    def test_other_terminals_in_the_same_windows_are_saved_at_once(self):
        """Rex started again: the layout names terminals that are gone, and after a crash now the next kitty would lose the splits."""
        import kittymux_scan as KS
        vars(KS._RT).pop("autosave", None)
        self.addCleanup(vars(KS._RT).pop, "autosave", None)
        did, fake = [], types.SimpleNamespace(get_boss=lambda: types.SimpleNamespace(listening_on="unix:/mine"))
        with mock.patch.object(K, "here") as here, mock.patch.object(KS, "_autosave_enabled", return_value=True), mock.patch.object(KS, "track_child") as child, \
                mock.patch.object(KS.subprocess, "Popen") as run, mock.patch.dict(sys.modules, {"kitty": types.ModuleType("kitty"), "kitty.fast_data_types": fake}):
            for now, ids in ((0., {"1": ONE}), (3., {"1": ONE}), (4., {"1": TWO}), (5., {"1": THREE}), (6., {"1": THREE}),      # two restarts, one after the other
                             (7., {"1": THREE, "2": ONE}), (9., {"1": THREE, "2": ONE}), (15., {"1": THREE, "2": ONE}),             # a new tab: the usual pace
                             (16., {"2": ONE}), (17., {"2": ONE})):                                                                  # at once too: an ordinary shell took the pane over
                here.return_value = ids
                did.append(KS._maybe_autosave(now, {"1", "2"} if "2" in ids else {"1"}))
        self.assertEqual(did, ["baseline", "started", "started", "started", "idle", "idle", "idle", "started", "started", "idle"])
        self.assertEqual([c.args for c in child.call_args_list], [(run.return_value,)] * 5)
        for call in run.call_args_list:
            self.assertEqual((call.args[0][1:], call.kwargs["env"]["KITTYMUX_TARGET"]), (["sessions", "autosave"], "unix:/mine"))


@unittest.skipUnless(shutil.which("kitty"), "needs kitty")
class Opening(Folder):
    def test_a_pane_that_is_only_opening_says_what_it_will_run(self):
        """The sidebar asks in the first milliseconds, and named the tab "shell" for good when it heard nothing."""
        viewer = self.dir / os.path.basename(K.CLIENT)
        shutil.copy(shutil.which("sleep"), viewer)
        pid = self.start(str(viewer), "60").pid
        code = f"""import sys; sys.path.insert(0, {str(ROOT / 'python')!r})
import kittymux_kept as K
c = K.Kept().__new__(K.Kept()); c.pid, c.cwd, c.argv, c.child_fd, c._kirx_keeps = {pid}, '/', ['/bin/bash', '--posix'], 0, True
print(c.foreground_processes)"""
        got = subprocess.run(["kitty", "+runpy", code], capture_output=True, text=True, timeout=20)
        self.assertEqual(got.stdout.strip(), str([{"pid": pid, "cmdline": ["/bin/bash", "--posix"], "cwd": "/"}]), got.stderr[-500:])


class Plan(Folder):
    SHELL = ["/bin/zsh"]

    def plan(self, on=True, lacking="", **call):
        with mock.patch.object(K, "enabled", return_value=on), mock.patch.object(K, "lacking", return_value=lacking):
            return K._plan(call, self.SHELL)

    ASK = [K.CLI, "resume-prompt", "--info", json.dumps({"agent": "claude", "mode": "exact", "sid": "x1", "orig": ["claude"], "resume": ["claude", "--resume", "x1"]})]

    def test_shells_and_agents_are_kept_and_nothing_else(self):
        was = f"{ONE}:12:34"
        for call, plan in (({}, (None, "", False)), ({"cmd": ["/bin/zsh"]}, (None, "", False)), ({"cmd": ["claude", "--resume"]}, (["claude", "--resume"], "", False)),
                           ({"cmd": self.ASK}, (self.ASK, "", False)), ({"cmd": ["nvim"]}, None), ({"cmd": ["nvim", "claude"]}, None), ({"cmd": ["tail", "-f", "/x/codex"]}, None),
                           ({"cmd": ["node", "/x/bin/claude", "-c"]}, (["node", "/x/bin/claude", "-c"], "", False)), ({"cmd": ["ssh", "host"]}, None), ({"overlay_for": 3}, None),
                           ({"cmd": ["sh", "-c", "echo resume-prompt"]}, None), ({"cmd": ["/x/evil", "resume-prompt", "--info", self.ASK[3]]}, None),
                           ({"cmd": [*self.ASK[:3], "{}"]}, None), ({"stdin": b"x"}, None), ({"hold": True}, None),
                           ({"remote_control_fd": 5}, None), ({"remote_control_passwords": {"p": []}}, None), ({"is_clone_launch": "x"}, None),
                           ({"env": {K.WAS: was}}, (None, was, False)), ({"env": {K.WAS: "../x"}}, (None, "", False)), ({"env": {K.WAS: K.NO}}, None)):
            with self.subTest(call=call):
                self.assertEqual(self.plan(**call), plan)

    def test_off_or_without_rex_it_is_an_ordinary_pane(self):
        old = f"{ONE}:12:34"
        self.assertIsNone(self.plan(on=False))
        self.assertIsNone(self.plan(on=False, env={K.WAS: old}))                 # off wins over a layout that says otherwise
        self.assertEqual(self.plan(on=False, env={K.SHOW: old}), (None, old, True))      # somebody picked it from the list
        self.assertIsNone(self.plan(lacking="no Rex server runs here"))
        with mock.patch.object(K, "server", return_value="/s"), mock.patch.object(K, "client", return_value=""):
            self.assertEqual(self.plan(lacking="no Rex server runs here", env={K.WAS: old}), (None, old, False))      # what it stood for has ended, and the client says so

    def test_a_pane_that_fails_to_be_kept_is_opened_as_kitty_would(self):
        seen = []

        def new_window(tab, use_shell=True, cmd=None, env=None):
            seen.append((use_shell, cmd, env))
            return "window"
        modules = {"kitty.fast_data_types": types.SimpleNamespace(get_options=dict), "kitty.utils": types.SimpleNamespace(resolved_shell=lambda _o: self.SHELL)}
        with mock.patch.dict(sys.modules, {"kitty": types.ModuleType("kitty"), **modules}), mock.patch.object(K, "_plan", side_effect=RuntimeError("no")), mock.patch.object(K, "_log"):
            self.assertEqual(K._new_window(new_window)(types.SimpleNamespace(args=None), cmd=["claude"], use_shell=False, env={K.WAS: "x", "A": "1"}), "window")
        self.assertEqual(seen, [(False, ["claude"], {K.WAS: "x", "A": "1"})])


if __name__ == "__main__":
    unittest.main()
