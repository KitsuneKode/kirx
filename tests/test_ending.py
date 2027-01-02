"""What ends with a closed pane and what is spared, with real processes of our own (kittymux_procs, kittymux_ending, kittymux_left)."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_ending as E  # noqa: E402
import kittymux_left as L  # noqa: E402
import kittymux_procs as P  # noqa: E402


def proc(pid, ppid, pgrp, sid=100, fg=300, state="S", name="prog"):
    return (pid, 1000 + pid, ppid, pgrp, sid, fg, state, name)


@unittest.skipUnless(E.LINUX, "needs /proc")
class Bounded(unittest.TestCase):
    """What is read before a close, on kitty's own thread: never all of a big pane."""

    def test_numbers_are_read_up_to_a_limit(self):
        with tempfile.TemporaryDirectory() as folder:
            name = os.path.join(folder, "cgroup.procs")
            Path(name).write_text("".join(f"{n}\n" for n in range(1_000_000, 1_020_000)))
            self.assertEqual(P.in_scope(folder, 3), [1_000_000, 1_000_001, 1_000_002])
            self.assertEqual(len(P.in_scope(folder)), 20_000)
            for n in range(20):
                os.mkdir(os.path.join(folder, str(n)))
                Path(folder, str(n), "cgroup.procs").write_text("7\n")
            with patch.object(P, "_numbers", return_value=[]) as read:
                P.in_scope(folder, 5)
                self.assertEqual(read.call_count, 5)

    def test_a_family_stops_at_its_limit(self):
        def threads(pid, most=0):
            for n in range(1000):
                opened.append(pid)
                yield [pid * 1000 + n]
        opened = []
        with patch.object(P, "children", threads), patch.object(P, "read", lambda pid: opened.append(pid) or P.Proc(*proc(pid, 1, 100))):
            self.assertIn(5, P.family([5], 300))
        self.assertLessEqual(len(opened), 301)

    def test_a_program_that_ends_while_it_is_looked_at_keeps_its_pane(self):
        me = P.read(os.getpid())
        with patch.object(P, "family", return_value={me.pid: me}):                # the root went between the two reads
            snap = P.snapshot(os.getppid(), 1)
        self.assertIn(os.getppid(), [p[0] for p in snap["procs"]])
        P.Pane(snap)


def pane(procs, fg=300, deaf=(), quiet=()):
    return P.Pane({"root": 100, "start": 1100, "fg": fg, "scope": "", "procs": procs, "deaf": list(deaf), "quiet": list(quiet)})


SHELL = proc(100, 1, 100, name="zsh")


class Sorting(unittest.TestCase):
    """Which processes belong to the pane: from a table, no processes."""

    def ends(self, procs, **kw):
        return sorted(pid for pid, yes in pane([SHELL, *procs], **kw).ends.items() if yes)

    def test_the_shell_its_foreground_job_and_the_jobs_children_end(self):
        self.assertEqual(self.ends([proc(300, 100, 300), proc(301, 300, 300), proc(302, 300, 302)]), [100, 300, 301, 302])

    def test_a_shell_in_a_shell_is_not_a_background_job(self):
        self.assertEqual(self.ends([proc(200, 100, 200, name="bash"), proc(300, 200, 300, name="vim")]), [100, 200, 300])

    def test_a_background_job_of_the_shell_is_spared_with_its_children(self):
        self.assertEqual(self.ends([proc(300, 100, 300), proc(400, 100, 400), proc(401, 400, 400)]), [100, 300])
        self.assertEqual(self.ends([proc(401, 1, 400)], fg=100), [100], "its starter is gone")

    def test_a_suspended_job_ends(self):
        self.assertEqual(self.ends([proc(400, 100, 400, state="T"), proc(401, 400, 400)], fg=100), [100, 400, 401])

    def test_another_session_is_spared_with_all_below_it(self):
        self.assertEqual(self.ends([proc(300, 100, 300), proc(400, 300, 400, sid=400), proc(401, 400, 400, sid=400)]), [100, 300])

    def test_nohup_is_spared_and_a_program_that_ignores_the_hangup_is_not(self):
        job = [proc(300, 100, 300), proc(301, 300, 300)]
        self.assertEqual(self.ends(job, deaf=(300, 301), quiet=(300, 301)), [100])                    # nohup make, in the foreground
        self.assertEqual(self.ends(job, deaf=(300, 301), quiet=(301,)), [100, 300, 301])              # a program that will not go, and its child on a pipe
        self.assertEqual(self.ends([proc(300, 1, 300)], deaf=(300,), quiet=(300,)), [100])

    def test_nohup_under_a_shell_that_ignores_the_hangup_looks_like_its_job(self):
        self.assertEqual(self.ends([proc(300, 100, 300)], deaf=(100, 300), quiet=(300,)), [100, 300], "setsid is what is spared there")
        self.assertEqual(self.ends([proc(300, 100, 300, sid=300)], deaf=(100, 300), quiet=(300,)), [100])

    @unittest.skipUnless(E.LINUX, "needs /proc")
    def test_a_number_used_again_is_somebody_else(self):
        me = P.read(os.getpid())
        old = pane([SHELL, tuple(me._replace(start=me.start - 1, ppid=100, pgrp=300, sid=100))])
        self.assertFalse(old._same(me.pid))
        self.assertTrue(pane([SHELL, tuple(me)])._same(me.pid))


class Live(unittest.TestCase):
    """A pane as kitty makes one: a session of its own on a terminal. Only processes started here are ended."""

    def setUp(self):
        if not E.LINUX:
            self.skipTest("needs /proc")
        self.started, self.roots = [], []
        self.dir = self.enterContext(tempfile.TemporaryDirectory())
        self.addCleanup(self.clean)

    def clean(self):
        for pid, start in self.started:
            if P.alive(pid, start):
                os.kill(pid, signal.SIGKILL)
        for pid in self.roots:                     # ours until this wait, so the number is nobody else's
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)

    def open(self, script, sleeping=()):
        """(pane's snapshot, {word printed: pid}). The script says `say NAME PID`. `sleeping`: the names that are `sleep` by then."""
        out = os.path.join(self.dir, f"out{len(self.started)}")
        pid, fd = os.forkpty()
        if pid == 0:
            os.execvp("bash", ["bash", "--norc", "-c", f'say() {{ echo "$1 $2" >> {out}; }}\n{script}\necho ready >> {out}\nwait'])
        self.roots.append(pid)
        self.fd = fd
        end = time.monotonic() + 10
        while not (os.path.exists(out) and "ready" in Path(out).read_text().split("\n")):
            self.assertLess(time.monotonic(), end, "the pane never started")
            time.sleep(.01)
        time.sleep(.1)
        words = dict(line.split() for line in Path(out).read_text().splitlines() if " " in line)
        while any((p := P.read(int(words[n]))) is None or p.name != "sleep" for n in sleeping):      # nohup turns the hangup off on its way there
            self.assertLess(time.monotonic(), end, "the programs never started")
            time.sleep(.01)
        names = dict(line.split() for line in Path(out).read_text().splitlines() if " " in line)
        names = {k: int(v) for k, v in names.items()}
        for q in [pid, *names.values()]:
            if (p := P.read(q)) is not None:
                self.started.append((q, p.start))
        return P.snapshot(pid, os.getpid()), names

    def close(self, *panes):
        """kitty's part, a hangup; then ours. Seconds it took."""
        since = time.monotonic()
        for snap, fd in panes:
            os.close(fd)
            try:
                os.killpg(snap["root"], signal.SIGHUP)
            except ProcessLookupError:
                pass
        self.spared, self.refused = E.end([snap for snap, _fd in panes], since)
        return time.monotonic() - since

    def gone(self, *pids):
        return [not any(P.alive(pid, start) for pid, start in self.started if pid == p) for p in pids]

    def test_a_polite_program_costs_no_second(self):
        snap, names = self.open("sleep 600 & say a $!")
        self.assertLess(self.close((snap, self.fd)), .4)
        self.assertEqual((self.gone(names["a"]), self.spared), ([True], []))

    def test_who_ignores_the_hangup_or_everything_ends_after_a_second(self):
        snap, names = self.open("""(trap '' HUP; sleep 600; :) & say hup $!
            bash -c "trap '' HUP TERM INT; while :; do sleep .05; done" & say all $!
            (trap '' HUP TERM; exec sleep 600) & say child $!""")
        took = self.close((snap, self.fd))
        self.assertEqual(self.gone(names["hup"], names["all"], names["child"]), [True] * 3)
        self.assertTrue(.9 < took < 2, took)
        self.assertEqual(self.spared, [])

    def test_term_comes_before_the_kill(self):
        mark = os.path.join(self.dir, "saved")
        snap, names = self.open(f"""bash -c "trap '' HUP; trap 'echo saved > {mark}; exit' TERM; while :; do sleep .02; done" & say a $!""")
        self.assertLess(self.close((snap, self.fd)), .95)
        self.assertTrue(os.path.exists(mark))

    def test_two_panes_share_one_second(self):
        one, a = self.open("(trap '' HUP TERM; exec sleep 600) & say a $!")
        fd = self.fd
        two, b = self.open("(trap '' HUP TERM; exec sleep 600) & say a $!")
        self.assertLess(self.close((one, fd), (two, self.fd)), 1.6)
        self.assertEqual(self.gone(a["a"], b["a"]), [True, True])

    def test_what_was_detached_survives_and_is_listed(self):
        snap, names = self.open("""setsid sleep 600 & say setsid $!
            nohup sleep 600 > /dev/null 2>&1 < /dev/null & say nohup $!
            set -m; sleep 600 & say job $!; disown; set +m""", ("setsid", "nohup", "job"))
        self.close((snap, self.fd))
        self.assertEqual(self.gone(*names.values()), [False] * 3)
        self.assertEqual({p.pid for p, _where in self.spared}, set(names.values()))

        L.add(self.dir, self.spared, self.refused)
        rows = L.load(self.dir)
        self.assertEqual([(r["pid"], r["name"]) for r in rows], [(p.pid, "sleep") for p, _w in self.spared])
        self.assertEqual(oct(os.stat(L.path(self.dir)).st_mode & 0o777), "0o600")
        L.add(self.dir, self.spared)
        self.assertEqual(len(L.load(self.dir)), 3, "listed twice")
        self.assertEqual(len(json.loads(Path(L.path(self.dir)).read_text())["left"]), 3)
        item = L.items(self.dir)[0]
        self.assertEqual((item["group"], item["title"], item["action"]["op"]), ("Left running", "End sleep for good", "left-end"))
        self.assertTrue(L.finish(self.dir, names["setsid"], P.read(names["setsid"]).start))
        self.assertEqual(self.gone(*names.values()), [True, False, False])
        self.assertEqual(len(L.load(self.dir)), 2)

    def test_the_link_to_another_machine_is_nobodys_to_end(self):
        """A pane may start the link, but every pane of that machine uses it. It is not a program somebody left behind."""
        keeper, line = os.path.join(self.dir, "kittymux_rexkeep.py"), os.path.join(self.dir, "ssh")
        for name in (keeper, line):
            Path(name).write_text("import time\ntime.sleep(600)\n")
        snap, names = self.open(f"""setsid {sys.executable} {keeper} ssh://studio 7 & say keeper $!
            setsid {sys.executable} {line} -fN -oControlPath=/run/kirx-rex/0a1b.ssh -- ssh://studio & say line $!
            setsid sleep 600 & say other $!""", ("other",))
        self.close((snap, self.fd))
        self.assertEqual(self.gone(*names.values()), [False] * 3)
        L.add(self.dir, self.spared, self.refused)
        self.assertEqual([r["pid"] for r in L.load(self.dir)], [names["other"]])

    def worker(self):
        """A program somebody left running and what it started: ((pid, start), (pid, start)). Both are in the list, the second under the first."""
        p = subprocess.Popen(["bash", "-c", "trap '' TERM; sleep 600 & echo $!; wait; sleep 600"], stdout=subprocess.PIPE, text=True)
        child = P.read(int(p.stdout.readline()))
        self.started += [(child.pid, child.start), (p.pid, P.read(p.pid).start)]
        self.addCleanup(p.wait)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.kill)
        L.add(self.dir, [(P.read(p.pid), "web"), (child, "web")])
        return p, (p.pid, P.read(p.pid).start), (child.pid, child.start)

    def test_what_a_listed_program_started_stays_in_the_list_without_it(self):
        p, parent, child = self.worker()
        self.assertEqual([r["pid"] for r in L.load(self.dir)], [p.pid])
        p.kill()
        p.wait()
        self.assertEqual([(r["pid"], r["start"], r["where"]) for r in L.load(self.dir)], [(*child, "web")])
        self.assertTrue(L.finish(self.dir, *child))
        self.assertEqual(L.load(self.dir), [])

    def test_ended_means_all_of_it_and_what_is_left_stays_listed(self):
        p, parent, child = self.worker()
        send = P.send
        with patch.object(P, "send", lambda q, sig: q.pid != child[0] and send(q, sig)):             # it is somebody else's
            self.assertFalse(L.finish(self.dir, *parent, wait=.3))
        self.assertFalse(P.alive(*parent))
        self.assertEqual([r["pid"] for r in L.load(self.dir)], [child[0]])
        self.assertTrue(L.finish(self.dir, *child))

    def test_a_number_that_changed_hands_is_never_signalled(self):
        p, parent, child = self.worker()
        after = {p.pid: P.read(p.pid)._replace(start=parent[1] + 1), child[0]: P.read(child[0])}      # somebody else has it, with children
        with patch.object(P, "family", return_value=after), patch.object(P, "send") as send:
            L.finish(self.dir, *parent, wait=.1)
        send.assert_not_called()

    def test_who_outlives_the_deadline_is_listed(self):
        snap, names = self.open("(trap '' HUP TERM; exec sleep 600) & say a $!")
        send = P.send
        with patch.object(E, "GIVE_UP_S", 1.3), patch.object(P, "send", lambda q, sig: q.pid == names["a"] or send(q, sig)):       # says yes, does nothing
            self.close((snap, self.fd))
        self.assertEqual(([p.pid for p, _w in self.spared], [p.pid for p, _w in self.refused]), ([], [names["a"]]))

    def deliver(self, *commands, panes=None):
        """Hand a closed pane over, with what the helper is replaced with at each start."""
        import io
        import contextlib
        starts, popen = [], subprocess.Popen
        job = {"panes": panes, "since": time.monotonic() - E.GRACE_S, "state": self.dir}            # their second is over

        def start(command, **how):
            starts.append(command)
            return popen(commands[len(starts) - 1] or command, **how)
        code = f"import sys; sys.path.insert(0, {str(ROOT / 'python')!r}); import kittymux_ending; kittymux_ending.main()"
        with patch.object(subprocess, "Popen", start), contextlib.redirect_stderr(io.StringIO()) as log:
            E._start([sys.executable, "-I", "-S", "-c", code], job, False)
            for _ in range(400):
                E.watch()
                if not E._jobs():
                    break
                time.sleep(.01)
        self.assertEqual(E._jobs(), [])
        return len(starts), log.getvalue()

    def test_a_helper_that_fails_is_started_once_more_and_then_what_runs_is_listed(self):
        for first in (["false"], ["/nonexistent"], ["sh", "-c", "cat > /dev/null"], ["sh", "-c", "cat > /dev/null; echo taken"]):
            with self.subTest(first=first):
                snap, names = self.open("(trap '' HUP TERM; exec sleep 600) & say a $!")
                os.close(self.fd)
                self.assertEqual(self.deliver(first, None, panes=[{**snap, "where": "web"}]), (2, ""))
                self.assertEqual(self.gone(names["a"]), [True])
        snap, names = self.open("(trap '' HUP TERM; exec sleep 600) & say a $!")
        os.close(self.fd)
        starts, said = self.deliver(["false"], ["false"], panes=[{**snap, "where": "web"}])
        self.assertEqual((starts, "failed twice" in said), (2, True))
        self.assertIn(names["a"], [r["pid"] for r in json.loads(Path(L.path(self.dir)).read_text())["left"]])

    def hand(self, command, alone):
        """`hand_over` of a list far longer than a pipe holds, to `command`. Seconds it took."""
        import shutil
        kitty = types.SimpleNamespace(kitty_exe=lambda: "kitty")
        def start(_command, **how):
            return popen(command, **how)
        popen, before = subprocess.Popen, time.monotonic()
        with patch.dict(sys.modules, {"kitty": types.SimpleNamespace(), "kitty.constants": kitty}), patch.object(subprocess, "Popen", start), \
                patch.object(E, "_own_scope"), patch.object(shutil, "which", lambda _n: sys.executable):
            E.hand_over([{"procs": [[n] * 8 for n in range(400)]}] * 20, alone)
        return time.monotonic() - before

    def test_a_long_list_never_holds_kitty_up(self):
        self.addCleanup(E._jobs().clear)
        self.assertLess(self.hand(["sleep", "2"], False), .5)               # it reads nothing at all

    def test_a_kitty_that_quits_waits_only_until_the_list_is_taken(self):
        self.addCleanup(E._jobs().clear)
        self.assertLess(self.hand(["sh", "-c", "wc -c >/dev/null; echo taken; exec sleep 5"], True), .5)
        E._jobs().clear()
        with patch.object(E, "QUIT_S", .3):
            self.assertLess(self.hand(["sleep", "5"], True), .8)

    def test_only_what_is_listed_can_be_ended(self):
        p = subprocess.Popen(["sleep", "600"])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        self.assertFalse(L.finish(self.dir, p.pid, P.read(p.pid).start))
        self.assertIsNone(p.poll())

    def test_the_helper_does_it_alone(self):
        snap, names = self.open("(trap '' HUP TERM; exec sleep 600) & say a $!\nsetsid sleep 600 & say b $!")
        job = {"panes": [{**snap, "where": "web"}], "since": time.monotonic(), "state": self.dir}
        os.close(self.fd)
        code = f"import sys; sys.path.insert(0, {str(ROOT / 'python')!r}); import kittymux_ending; kittymux_ending.main()"
        said = subprocess.run([sys.executable, "-I", "-S", "-c", code], input=json.dumps(job).encode(), check=True, timeout=10, stdout=subprocess.PIPE).stdout
        self.assertEqual(said, E.TAKEN + E.DONE)
        self.assertEqual(self.gone(names["a"], names["b"]), [True, False])
        self.assertEqual([(r["pid"], r["where"]) for r in L.load(self.dir)], [(names["b"], "web")])

    def test_a_reused_session_number_ends_nothing(self):
        snap, names = self.open("(trap '' HUP TERM; exec sleep 600) & say a $!")
        snap["start"] -= 1
        snap["procs"] = [(p[0], p[1] - 1, *p[2:]) for p in snap["procs"]]
        found = P.Pane(snap).look(True)
        self.assertEqual(found, ([], []))

    def test_a_session_number_used_again_between_two_looks_ends_nothing(self):
        """The leader was gone when it was read, and a new session had its number when all processes were walked: its children are not ours."""
        snap, names = self.open("sleep 600 & say a $!")
        old = {**snap, "start": snap["start"] - 1, "procs": [(p[0], p[1] - 1, *p[2:]) for p in snap["procs"] if p[0] == snap["root"]]}
        read, asked = P.read, []
        with patch.object(P, "read", lambda pid: asked.append(pid) if pid == snap["root"] and not asked else read(pid)):
            self.assertEqual(P.Pane(old).look(True), ([], []))
        # And gone again when it is read after the walk: what it left behind is still not ours.
        with patch.object(P, "read", lambda pid: None if pid == snap["root"] else read(pid)):
            self.assertEqual(P.Pane(old).look(True), ([], []))
        self.assertEqual(self.gone(names["a"]), [False])

    def test_what_its_leader_left_behind_is_still_ended(self):
        """One that we know holds the number of the session, so all that have it are ours, also one that began after the close."""
        snap, names = self.open("(trap '' HUP TERM; exec sleep 600) & say a $!\n(trap '' HUP TERM; exec sleep 601) & say b $!")
        snap["procs"] = [p for p in snap["procs"] if p[0] != names["b"]]
        snap["scope"] = ""
        read = P.read
        with patch.object(P, "read", lambda pid: None if pid == snap["root"] else read(pid)):
            ending, spared = P.Pane(snap).look(True)
        self.assertEqual({p.pid for p in ending + spared}, {names["a"], names["b"]})

    @unittest.skipUnless(shutil.which("unshare"), "needs unshare")
    def test_a_number_used_again_between_the_signals_is_not_killed(self):
        """In a process table of its own, where a number can be given again at will: the pane's program ends at TERM, and a stranger gets its
        number at once. Neither TERM nor KILL may reach the stranger."""
        code = f"""import os, signal, subprocess, sys, time
sys.path.insert(0, {str(ROOT / 'python')!r})
import kittymux_ending as E, kittymux_procs as P
def start(*argv):
    return subprocess.Popen(argv, start_new_session=True)
def again(pid):
    for _ in range(50):
        open('/proc/sys/kernel/ns_last_pid', 'w').write(str(pid - 1))
        if (p := start('sleep', '60')).pid == pid:
            return p
        p.kill(); p.wait()
    raise SystemExit('no such number again')
for when in (signal.SIGTERM, signal.SIGKILL):
    first = start('sh', '-c', "trap '' HUP TERM; exec sleep 60")
    time.sleep(.1)
    snap, send, other = P.snapshot(first.pid, 0), P.send, []
    def swap(p, sig):
        if sig == when and p.pid == first.pid and not other:
            first.kill(); first.wait()
            time.sleep(.03)                                  # a start is counted in ticks
            other.append(again(first.pid))
        return send(p, sig)
    P.send = swap
    E.end([snap], time.monotonic())
    P.send = send
    time.sleep(.1)
    assert other and other[0].pid == first.pid and other[0].poll() is None, (when, other)
    other[0].kill(); other[0].wait()
print('safe')"""
        got = subprocess.run(["unshare", "-Urpf", "--mount-proc", sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
        if "unshare" in got.stderr or "ns_last_pid" in got.stderr:
            self.skipTest("no process table of its own here")
        self.assertEqual(got.stdout.strip(), "safe", got.stderr[-600:])


if __name__ == "__main__":
    unittest.main()
