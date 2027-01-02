"""What ends with a closed pane and what is spared, with real processes of our own (kittymux_procs, kittymux_ending, kittymux_left)."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_ending as E  # noqa: E402
import kittymux_left as L  # noqa: E402
import kittymux_procs as P  # noqa: E402


def proc(pid, ppid, pgrp, sid=100, fg=300, state="S", name="prog"):
    return (pid, 1000 + pid, ppid, pgrp, sid, fg, state, name)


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
        for pid in self.roots:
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
        subprocess.run([sys.executable, "-I", "-S", "-c", code], input=json.dumps(job).encode(), check=True, timeout=10)
        self.assertEqual(self.gone(names["a"], names["b"]), [True, False])
        self.assertEqual([(r["pid"], r["where"]) for r in L.load(self.dir)], [(names["b"], "web")])

    def test_a_reused_session_number_ends_nothing(self):
        snap, names = self.open("(trap '' HUP TERM; exec sleep 600) & say a $!")
        snap["start"] -= 1
        snap["procs"] = [(p[0], p[1] - 1, *p[2:]) for p in snap["procs"]]
        found = P.Pane(snap).look(True)
        self.assertEqual(found, ([], []))


if __name__ == "__main__":
    unittest.main()
