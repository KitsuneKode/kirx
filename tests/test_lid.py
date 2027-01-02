"""The lid check: when closing the lid would put this computer to sleep, who stops then, and that a computer without a lid never
hears about it. logind is a stand-in `busctl` on a private PATH; no test asks the real one or touches a real hold."""
import json
import os
from types import SimpleNamespace as NS
import unittest
from unittest import mock

from tests.test_awake import A, Fake, H, PX, RC, S, W, block, host

import kittymux_lid as L


def answers(docked=False, lid="suspend", when_docked="ignore", on_mains="", blocked="sleep:idle"):
    return "".join(json.dumps({"type": "s", "data": x}) + "\n" for x in (docked, lid, when_docked, on_mains, blocked))


class Laptop(Fake):
    def setUp(self):
        super().setUp()
        os.environ["KITTYMUX_INPUT"] = str(self.dir / "input")
        del os.environ["KITTYMUX_AWAKE"]
        self.switch("1")
        self.logind(answers())

    def forget(self):
        super().forget()
        if L._RT.proc is not None:
            L._RT.proc.kill()
            L._RT.proc.wait()
            L._RT.proc.stdout.close()
        vars(L._RT).update(lid=None, proc=None, asked=0.0, plugged=None, answer="")

    def switch(self, bits):
        for name, sw in (("input0", bits), ("input9", "140"), ("event3", "1")):       # 140: a headphone socket
            d = self.dir / "input" / name / "capabilities"
            d.mkdir(parents=True, exist_ok=True)
            (d / "sw").write_text(sw + "\n")

    def logind(self, text, code=0):
        (self.dir / "answer").write_text(text)
        p = self.dir / "bin/busctl"
        p.write_text(f'#!/bin/sh\necho "busctl $*" >> "$FAKE_LOG"\ncat "{self.dir}/answer"\nexit {code}\n')
        p.chmod(0o755)

    def asks(self):
        return [x for x in (self.log.read_text().splitlines() if self.log.exists() else []) if x.startswith("busctl")]

    def said(self, boss, now):
        """The lines once logind has answered."""
        for _ in range(2):
            if L._RT.proc is not None:
                self.until(lambda: L._RT.proc.poll() is not None)
            self.scan(boss, now)
        if L._RT.proc is not None:
            self.until(lambda: L._RT.proc.poll() is not None)
        self.scan(boss, now + 0.5)
        return [x.text for x in A.lines()]


class Line(Laptop):
    def test_it_is_there_only_when_this_laptop_would_sleep(self):
        for name, text, want in (
                ("on mains", answers(), True), ("hibernate", answers(lid="hibernate"), True), ("turned off", answers(lid="ignore"), False),
                ("lock only", answers(lid="lock"), False), ("outside display", answers(docked=True), False),
                ("sleeps when docked too", answers(docked=True, when_docked="suspend"), True), ("mains rule", answers(on_mains="ignore"), False),
                ("the desktop took it over", answers(blocked="handle-lid-switch:idle"), False), ("nonsense", "hello\n", False), ("no answer", "", False)):
            with self.subTest(name):
                self.forget()
                self.logind(text)
                self.assertEqual(self.said(self.boss(2), 100.0), ["2 stop if the lid closes"] if want else [])

    def test_the_mains_rule_does_not_count_on_battery(self):
        self.power("0")
        self.logind(answers(on_mains="ignore"))
        self.assertEqual(self.said(self.boss(1), 100.0), ["1 stops if the lid closes"])

    def test_a_desktop_never_hears_of_it(self):
        for name, change in (("no lid switch", lambda: self.switch("0")), ("a board that claims a lid", lambda: (self.dir / "power/BAT0/type").write_text("UPS\n"))):
            with self.subTest(name):
                self.forget()
                change()
                self.assertEqual(self.said(self.boss(2), 100.0), [])
                self.assertEqual(self.asks(), [])
                import kittymux_palette
                self.assertNotIn("Lid check", [x["title"] for x in kittymux_palette.actions()])
                self.assertEqual(L.ask_now(True), L.NO_LID)
                self.switch("1")

    def test_it_goes_with_the_last_agent_and_nobody_is_asked_while_none_works(self):
        boss = self.boss(1)
        self.assertEqual(self.said(boss, 100.0), ["1 stops if the lid closes"])
        self.assertTrue(self.scan(boss, 101.0, "waiting"))
        self.assertEqual(A.lines(), ())
        for now in range(110, 200, 10):
            self.scan(boss, now, "idle")
        self.assertEqual(len(self.asks()), 1)
        self.assertEqual(H._RT.proc, None, "a warning holds nothing")

    def test_a_display_that_is_unplugged_is_noticed_and_the_plug_at_once(self):
        boss = self.boss(1)
        self.logind(answers(docked=True))
        self.assertEqual(self.said(boss, 100.0), [])
        self.logind(answers())
        self.assertEqual(self.said(boss, 101.0), [])
        self.assertEqual(self.said(boss, 100.0 + L.EVERY_S), ["1 stops if the lid closes"])
        self.power("0")
        self.said(boss, 121.0)
        self.assertEqual(len(self.asks()), 3)

    def test_a_logind_that_hangs_is_given_up(self):
        p = self.dir / "bin/busctl"
        p.write_text("#!/bin/sh\nexec sleep 60\n")
        boss = self.boss(1)
        self.scan(boss, 100.0)
        proc = L._RT.proc
        self.scan(boss, 106.0)
        self.until(lambda: proc.poll() is not None)
        self.scan(boss, 107.0)
        self.assertEqual((L._RT.answer, A.lines()), (L.UNKNOWN, ()))

    def test_it_stands_beside_the_awake_line_and_a_click_opens_the_check(self):
        os.environ["KITTYMUX_AWAKE"] = "1"
        boss = self.boss(2)
        self.said(boss, 100.0)
        self.scan(boss, 106.0)
        self.until(lambda: self.scan(boss, 106.5) or len(A.lines()) == 2)
        self.assertEqual([(x.icon, x.text, x.action) for x in A.lines()],
                         [("cup", "Awake until 2 finish", A.LET_GO), ("laptop", "2 stop if the lid closes", A.LID)])
        boss.active_window, boss.run_kitten_with_metadata = object(), mock.Mock()
        A.press(boss, A.LID)
        self.assertEqual(boss.run_kitten_with_metadata.call_args.kwargs, {"args": ("lid",), "window": boss.active_window})


class StayOn(Laptop):
    def ask(self, boss, *who):
        A.press(boss, A.LID_ON, who or sorted(A._RT.at_work))

    def holding(self, boss, now, scan=None):
        """Until the lid is held; the lines then."""
        scan = scan or (lambda: self.scan(boss, now))
        self.until(lambda: scan() or H.held(now) and H._RT.what == H.LID and "On with the lid closed" in [x.text for x in A.lines()])

    def test_asked_for_it_holds_the_lid_for_these_agents_only(self):
        boss = self.boss(1)
        self.said(boss, 100.0)
        self.ask(boss)
        self.holding(boss, 101.0)
        self.assertEqual([x.text for x in A.lines()], ["On with the lid closed"])
        self.assertIn("--what=idle:handle-lid-switch", self.asked()[0])
        self.scan(boss, 102.0 + A.LINGER_S, "done")
        self.assertEqual((H._RT.proc, A.lines(), A._RT.enrolled), (None, (), {}))
        self.said(boss, 120.0)
        self.scan(boss, 130.0)
        self.assertEqual(len(self.asked()), 1, "the next run was not asked about")

    def test_another_program_never_inherits_the_lid(self):
        """It starts while the first one's moment of grace still runs: in another pane, or in the same one after it or over it."""
        works, done = {"state": "working", "agent": "claude"}, {"state": "done", "agent": "claude"}

        def next_one(boss, first, ends):
            if ends:
                first.kill()
                first.wait()
            boss.all_windows[0]._kirx_agent = self.agent().pid
        for name, later, ends in (("another pane", {"1": done, "2": works}, None), ("the same pane", {"1": works}, True), ("over the one that stopped", {"1": works}, False)):
            for switch in ("0", "1"):
                with self.subTest(name, switch=switch):
                    self.forget()
                    os.environ["KITTYMUX_AWAKE"] = switch
                    boss, first = self.boss(2), self.agent()
                    boss.all_windows[0]._kirx_agent = first.pid
                    tick = lambda v, now: A.tick(boss, v, now)          # noqa: E731
                    tick({"1": works}, 100.0)
                    self.ask(boss)
                    self.holding(boss, 101.0, lambda: tick({"1": works}, 101.0))
                    tick({"1": done}, 102.0)
                    self.assertEqual(H._RT.what, H.LID, "its moment between two turns")
                    if ends is not None:
                        next_one(boss, first, ends)
                        tick(later, 102.5)
                        self.assertEqual(A._RT.enrolled, {}, "no moment for what runs after it")
                    for now in (105.0, 110.0, 112.0, 120.0):
                        tick(later, now)
                    self.assertEqual(A._RT.enrolled, {})
                    self.assertEqual(H._RT.what, H.IDLE if switch == "1" else "")
                    if switch == "1":              # the ordinary hold goes on for the new one, without the lid
                        self.until(lambda: tick(later, 121.0) or [x.text for x in A.lines()][:1] == ["Awake until 1 finishes"])

    def test_the_next_program_in_a_rex_terminal_never_inherits_it_either(self):
        first, second, boss = self.agent(), self.agent(), self.boss(0)
        told = [block("a", "working", pid=first.pid)]
        with mock.patch.object(A, "rex_hosts", lambda _now: (host("local", *told),)):
            tick = lambda now: A.tick(boss, {}, now)          # noqa: E731
            tick(100.0)
            self.ask(boss)
            self.holding(boss, 101.0, lambda: tick(101.0))
            told[:] = [block("a", "done", pid=first.pid)]
            tick(102.0)
            self.assertEqual(H._RT.what, H.LID)
            told[:] = [NS(**vars(told[0]) | {"records": (("done", "claude", first.pid), ("working", "codex", second.pid))})]
            tick(105.0)
            self.assertEqual((A._RT.enrolled, H._RT.what), ({}, ""))
            for now in range(106, 200, 5):
                tick(now)
        self.assertEqual(len(self.asked()), 1)

    def test_between_two_turns_the_lid_stays_held(self):
        boss = self.boss(1)
        self.said(boss, 100.0)
        self.ask(boss)
        self.holding(boss, 101.0)
        proc = H._RT.proc
        for now, state in ((102, "done"), (110, "done"), (111, "working"), (112, "idle"), (120, "working")):
            self.scan(boss, now, state)
            self.assertIs(H._RT.proc, proc, (now, state))

    def test_only_agents_the_check_listed_and_that_still_work(self):
        boss = self.boss(2)
        self.said(boss, 100.0)
        first = W.pane_run(boss.all_windows[0])
        self.ask(boss, first, "1.1")
        self.assertEqual(list(A._RT.enrolled), [first])
        self.ask(boss, "1.1")
        self.scan(boss, 101.0)
        self.assertEqual((A._RT.enrolled, self.asked()), ({}, []))

    def test_an_agent_of_another_kitty_or_of_rex_is_held_as_well(self):
        """What the check lists is what the hold can protect: they read the same list."""
        pid = self.agent().pid
        boss, at_work = self.boss(0), W.Agent("w7.3", "working", "Task", "web", "claude", "", 7, 3, W.run_of(self.agent().pid))
        for name, patch in (("another kitty", mock.patch.object(W, "others", lambda *_: (at_work,))),
                            ("rex", mock.patch.object(A, "rex_hosts", lambda _now: (host("local", block("a", "working", pid=pid)),)))):
            with self.subTest(name), patch:
                self.forget()
                A.tick(boss, {}, 100.0)
                got = L.merge([L.look(boss, 100.0)], [], ([], True), L.SLEEPS, True)
                self.assertEqual(len(got["stop"]), 1)
                offer = next(x["action"] for x in L.items(got, str(self.dir)) if x["action"].get("do") == "lid-on")
                A.press(boss, offer["do"], offer["for"])
                self.holding(boss, 101.0, lambda: A.tick(boss, {}, 101.0))

    def test_rex_that_stops_answering_gets_a_moment_and_no_more(self):
        """While the agent lives. When it has ended there is nothing to wait for."""
        for ends in (False, True):
            with self.subTest(ends=ends):
                self.forget()
                agent, boss = self.agent(), self.boss(0)
                with mock.patch.object(A, "rex_hosts", lambda _now: (host("local", block("a", "working", pid=agent.pid)),)):
                    A.tick(boss, {}, 100.0)
                    self.ask(boss)
                    self.holding(boss, 101.0, lambda: A.tick(boss, {}, 101.0))
                if ends:
                    agent.kill()
                    agent.wait()
                with mock.patch.object(A, "rex_hosts", lambda _now: ()):
                    A.tick(boss, {}, 100.5 + A.LINGER_S)
                    self.assertEqual(H._RT.what, "" if ends else H.LID)
                    A.tick(boss, {}, 101.0 + A.LINGER_S)
                    self.assertEqual(H._RT.what, "")

    def test_not_on_battery_and_a_click_ends_it(self):
        boss = self.boss(1)
        self.power("0")
        self.scan(boss, 99.0)
        self.ask(boss)
        self.assertEqual(self.said(boss, 100.0), ["On battery, may sleep", "1 stops if the lid closes"])
        self.assertEqual(self.asked(), [])
        self.power("1")
        self.holding(boss, 110.0)
        with mock.patch.object(S, "refresh_bar"):
            A.press(boss, A.LET_GO)
        self.assertEqual((H._RT.proc, A._RT.enrolled), (None, {}))
        self.assertEqual(self.said(boss, 130.0), ["1 stops if the lid closes"])


def row(ident, state="working", machine="", pid=7, w=1, title="Task", folder="web", run="77.7"):
    return W.Agent(ident, state, title, folder, "claude", machine, pid, w, run)


def terminal(ident, program="", *states, elsewhere=False, title="Rex"):
    """What kittymux_rex.inventory says of one terminal: an agent that reports there, and another program in its foreground."""
    return block(ident, *states, title=title), [program] if program else [], elsewhere


class Check(Laptop):
    def look(self, *agents, **more):
        return {"ours": False, "plugged": True, "agents": [a._asdict() for a in agents], "programs": [], "lost": []} | more

    def merge(self, *looks, others=(), rex=((), True), lid=L.SLEEPS, plugged=True):
        return L.merge(list(looks), others, rex, lid, plugged)

    def rows(self, d):
        return [(x["group"], x["title"], x["detail"]) for x in L.items(d, str(self.dir)) if x["group"] != "This computer"]

    def test_who_stops_and_who_carries_on(self):
        mine = self.look(row("a", title="One"), row("b", "waiting", title="Two"), row("c", machine="studio", title="Three"), row("d", "idle"), row("block:r", pid=0, title="Rex", folder="api"),
                         row("e", "waiting", "studio", pid=0, title="There", folder="api"), programs=["vite", "vite"], lost=["attic"])
        other = self.look(row("a", "waiting"), row("f", title="Four", pid=8), programs=["postgres"])
        d = self.merge(mine, other, others=[row("f", pid=8)], rex=([terminal("r", "", "working")], True))
        self.assertEqual(L.headline(d), "3 agents stop if you close the lid. 1 computer did not answer")
        self.assertEqual(self.rows(d), [
            ("Stop", "One", "web"), ("Stop", "Rex", "api"), ("Stop", "Four", "web"), ("Stop", "3 other programs", "vite, postgres"),
            ("On another computer", "Three", "web · studio"), ("On another computer", "There", "api · studio"), ("Cannot tell", "attic", "No link")])

    def test_programs_in_rex_count_whatever_the_agents_say(self):
        rex = [terminal("a", "make", "done"), terminal("b", "zsh", "done"), terminal("c", "", "done"), terminal("d", "vite", elsewhere=True), terminal("f", ""), terminal("g", "cargo", "waiting")]
        d = self.merge(self.look(row("block:g", "waiting")), rex=(rex, True))
        self.assertEqual((d["programs"], L.headline(d)), (["make", "cargo"], "2 programs stop if you close the lid"))
        self.assertEqual(self.merge(self.look(row("block:d", "working")), rex=(rex, True))["stop"], [], "its terminal runs on another computer")

    def test_an_agent_in_rex_that_says_nothing_is_not_all_clear(self):
        silent = ([terminal("e", "claude")], True)
        d = self.merge(self.look(), rex=silent)
        self.assertEqual((L.headline(d), self.rows(d)), ("Cannot tell what stops if you close the lid", [("Cannot tell", "claude in Rex", "No answer")]))
        self.assertEqual(self.merge(self.look(row("block:e", "idle")), rex=silent)["unknown"], [], "the kitty that shows it can tell")

    def test_unknown_is_never_all_clear(self):
        """A kitty or Rex that does not answer is said, in the title as well."""
        one = self.look(row("a"))
        for name, d, title, rows in (
                ("a kitty is silent", self.merge(None), "Cannot tell what stops if you close the lid", ["A kitty window"]),
                ("one of two", self.merge(one, None), "At least 1 agent stops if you close the lid", ["A kitty window"]),
                ("rex is silent", self.merge(self.look(), rex=([], False)), "Cannot tell what stops if you close the lid", ["Rex on this computer"]),
                ("all answered", self.merge(self.look()), "Nothing here stops if you close the lid", []),
                ("another computer is lost", self.merge(self.look(lost=["studio"])), "Nothing here stops if you close the lid. 1 computer did not answer", ["studio"]),
                ("two are", self.merge(self.look(row("a"), lost=["attic", "studio"]), None), "At least 1 agent stops if you close the lid. 2 computers did not answer", ["A kitty window", "attic", "studio"]),
                ("lost, and the lid stays on", self.merge(self.look(lost=["studio"]), lid=L.STAYS), "Closing the lid stops nothing. 1 computer did not answer", ["studio"]),
                ("the lid stays on", self.merge(None, lid=L.STAYS), "Closing the lid stops nothing", ["A kitty window"])):
            with self.subTest(name):
                self.assertEqual(L.headline(d), title)
                self.assertEqual([t for g, t, _d in self.rows(d) if g == "Cannot tell"], rows)

    def test_the_title_is_the_whole_answer(self):
        one = self.look(row("a"))
        for lid, got, programs, want in (
                (L.SLEEPS, one, [], "1 agent stops if you close the lid"), (L.SLEEPS, self.look(), ["vite"], "1 program stops if you close the lid"),
                (L.STAYS, one, ["vite"], "Closing the lid stops nothing"),
                (L.NO_LID, one, [], "1 agent stops if this computer sleeps"), (L.UNKNOWN, one, [], "1 agent stops if this computer sleeps")):
            self.assertEqual(L.headline(self.merge(got | {"programs": programs}, lid=lid)), want)

    def test_staying_on_is_offered_only_where_it_helps(self):
        offered = lambda d: [(x["title"], x["action"].get("do"), x["action"].get("for")) for x in L.items(d, str(self.dir)) if x["group"] == "This computer"][1:]  # noqa: E731
        one, none = self.look(row("a"), row("b", "waiting")), self.look()
        self.assertEqual(offered(self.merge(one)), [("Stay on with the lid closed", "lid-on", ["77.7"])])
        self.assertEqual(offered(self.merge(self.look(row("a", run="")))), [], "nobody can tell which process it is")
        some = self.merge(self.look(row("a"), row("c", run="")))
        self.assertEqual(offered(some), [("Stay on with the lid closed", "lid-on", ["77.7"])])
        self.assertIn("Until 1 of these 2 agents finish", L.items(some, str(self.dir))[-1]["help"])
        self.assertEqual(offered(self.merge(one, plugged=False)), [("Stay on with the lid closed", None, None)])
        self.assertEqual(offered(self.merge(one, self.look(ours=True), lid=L.UNKNOWN)), [("Sleep again when the lid closes", "let-go", None)])
        for lid, got in ((L.STAYS, one), (L.NO_LID, one), (L.UNKNOWN, one), (L.SLEEPS, none)):
            self.assertEqual(offered(self.merge(got, lid=lid)), [])

    def test_what_this_kitty_runs(self):
        panes = {1: (["/usr/bin/zsh"], {}), 2: (["node", "/x/vite"], {}), 3: (["nvim", "secret.txt"], {}), 4: (["claude"], {}),
                 5: (["kirx"], {RC.VAR_SERVER: "ssh://studio", RC.VAR_BLOCK: "block:w5"}), 6: (["-bash"], {}),
                 7: (["kirx"], {RC.VAR_SERVER: "unix:///run/x", RC.VAR_BLOCK: "block:unread"}), 8: (["make"], {})}
        boss = NS(all_windows=[NS(id=i, user_vars=uv, child=cmd, tabref=lambda: NS(title="A tab")) for i, (cmd, uv) in panes.items()])
        hosts = (host("local", block("a", "working"), block("b")), host("h1", block("w5", "working"), block("c", "waiting"), endpoint="ssh://studio"), host("h2", block("z", "working"), offline=True))
        works = {"agent": "claude", "state": "working"}
        with mock.patch("kittymux_cards.foreground", side_effect=lambda cmd: (cmd, "/")), mock.patch("kittymux_modal.modal_kind_of", return_value=None), \
                mock.patch("kittymux_panecwd.cwd", return_value="/code/web"), mock.patch.object(A, "rex_hosts", return_value=hosts), \
                mock.patch.dict(S._RT.verdicts, {"4": works, "5": works, "8": {"agent": "claude", "state": "done"}}, clear=True):
            got = L.look(boss, 1.0)
        self.assertEqual((got["programs"], got["lost"]), (["node", "nvim", "a Rex terminal", "make"], ["h2"]))
        self.assertEqual({a["id"]: (a["title"], a["folder"], a["machine"], a["state"]) for a in got["agents"]}, {
            f"w{os.getpid()}.8": ("A tab", "web", "", "done"), f"w{os.getpid()}.4": ("A tab", "web", "", "working"), "block:w5": ("A tab", "api", "h1", "working"),
            "block:a": ("Task", "api", "", "working"), "block:c": ("Task", "api", "h1", "waiting")})
        self.assertNotIn("secret", json.dumps(got))
        self.assertEqual(self.merge(got)["programs"], ["node", "nvim", "make"])
        self.assertEqual(self.merge(got, rex=([], False))["programs"], ["node", "nvim", "a Rex terminal", "make"])

    def test_a_question_nobody_waits_for_any_more_is_still_read_and_ended(self):
        p = self.dir / "bin/busctl"
        p.write_text("#!/bin/sh\nexec sleep 60\n")
        boss = self.boss(1)
        self.scan(boss, 100.0)
        proc = L._RT.proc
        self.scan(boss, 101.0, "done")
        self.scan(boss, 120.0, "done")
        self.until(lambda: proc.poll() is not None)
        self.scan(boss, 121.0, "done")
        self.assertIsNone(L._RT.proc)


class Rex(unittest.TestCase):
    """What the command line asks of this computer's Rex server, with a stand-in client."""

    def client(self, **broken):
        view = {"windows": [{"window_id": "window:1", "layers": [{"blocks": [
            {"block_id": f"block:{n}", "creator_name": "com.superlogical.terminal", "host_id": where} for n, where in (("a", "me"), ("b", "me"), ("c", "far"))]}]}]}
        runs = {"block:a": "make", "block:b": "claude", "block:c": "vite"}

        def ask(*args):
            ident = args[5]
            if broken.get("block") == ident:
                return None
            if args[-1] == "process":
                gone = {"exit_code": 0} if broken.get("ended") == ident else None
                return {"last_exit": gone, "foreground": {"pid": 40 + ord(ident[-1]), "name": runs[ident], "cwd": "/code/web"}}
            reports = {"block:a": ("done", 7), "block:b": ("working", 40 + ord("b"))}.get(ident)       # in the first one claude has ended, and make runs
            return {"records": [{"state": reports[0], "app": "claude", "owner": {"pid": reports[1], "name": "node"}}] if reports else []}
        return NS(can_read=lambda: broken.get("read", True), status=lambda: broken.get("status", {"host_id": "me"}), json=ask, view=lambda _sid: broken.get("view", view),
                  sessions=lambda: broken.get("sessions", {"sessions": [{"session_id": "session:1", "label": "calm-otter"}]}))

    def test_every_terminal_and_where_it_runs(self):
        import kittymux_rex as R
        rows, whole = R.inventory(self.client())
        self.assertTrue(whole)
        self.assertEqual([(b.id, argv, b.records, elsewhere, b.folder) for b, argv, elsewhere in rows],
                         [("block:a", ["make"], (("done", "claude", 7),), False, "web"), ("block:b", [], (("working", "claude", 40 + ord("b")),), False, "web"), ("block:c", ["vite"], (), True, "web")])
        self.assertEqual(R.inventory(self.client(ended="block:a"))[0][0][1], [])

    def test_no_rex_is_an_answer_and_a_silent_one_is_not(self):
        import kittymux_rex as R
        self.assertEqual(R.inventory(None), ([], True))
        self.assertEqual(R.inventory(self.client(read=False)), ([], True))
        for broken in ({"status": None}, {"sessions": None}, {"view": None}, {"block": "block:a"}):
            with self.subTest(broken):
                self.assertFalse(R.inventory(self.client(**broken))[1])
        self.assertEqual(R.inventory(self.client(), seconds=0), ([], False))


if __name__ == "__main__":
    unittest.main()
