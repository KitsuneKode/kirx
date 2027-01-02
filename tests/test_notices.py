"""Desktop notices: when one may go, who may have one, and that only an accepted one is called sent."""
import importlib.machinery
import importlib.util
import json
import os
import signal
import socket
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_inbox as inbox
import kittymux_notices as notices
import kittymux_psp as psp
import kittymux_quiet as quiet
import kittymux_scan as scan
import kittymux_state as state

BUSY = "• Working (3s • esc to interrupt)"
UNKNOWN = "MCP server asks for input\n  Region: eu-west\n  [Accept] [Decline]\n"


class Words(unittest.TestCase):
    def test_a_cancellation_or_a_child_is_inbox_only(self):
        for msg in ("Task finished: cancelled", "Subagent finished", "Sub-agent done", "Turn completed (interrupted by user)", "The subagent task has finished"):
            self.assertEqual(inbox.classify_text(msg)[0], "info", msg)
            self.assertEqual(inbox.classify_text("Claude Code", msg)[0], "info", msg)

    def test_a_completion_that_mentions_one_is_a_completion(self):
        for msg in ("Turn complete: fixed the interrupted upload retry", "Task finished. Cancelled orders are now hidden.",
                    "Agent turn complete. Added a sub-agent runner", "Done: aborted uploads resume", "Subagent support is done"):
            self.assertEqual(inbox.classify_text("Codex", msg)[0], "done", msg)
            self.assertEqual(inbox.classify_text(msg)[0], "done", msg)


class Resolver(unittest.TestCase):
    def test_explicit_idle_after_work_is_not_a_completion(self):
        entry = {}
        self.assertEqual(state.resolve(entry, "codex", "working", 100, False), "working")
        entry.update(status="idle", ts_status=103)
        self.assertEqual(state.resolve(entry, "codex", "", 110, False), "idle")

    def test_cancel_while_the_last_spinner_is_still_visible(self):
        entry = {}
        self.assertEqual(state.resolve(entry, "codex", "working", 100, False), "working")
        entry.update(status="idle", ts_status=101)
        state.resolve(entry, "codex", "working", 101.2, False)
        self.assertEqual(state.resolve(entry, "codex", "", 104, False), "idle")
        self.assertEqual(state.resolve(entry, "codex", "working", 110, False), "working")
        self.assertEqual(state.resolve(entry, "codex", "", 115, False), "done")

    def test_child_cannot_finish_a_running_root(self):
        records = [{"id": "", "state": "working"}, {"id": "task/1", "state": "done"}]
        w = Mock(id=123)
        w.program_status.as_list.return_value = records
        self.assertEqual(psp.read_native(w, 10)["state"], "working")


class Helper:
    """The other end of the channel, in place of the process."""
    def __init__(self):
        self.ends = []

    def popen(self, argv, stdin, **_):
        self.ends.append(socket.fromfd(stdin.fileno(), socket.AF_UNIX, socket.SOCK_SEQPACKET))
        return Mock(poll=Mock(return_value=None))

    def read(self):
        out = []
        while True:
            try:
                packet = self.ends[-1].recv(65536, socket.MSG_DONTWAIT)
            except BlockingIOError:
                return out
            if not packet:
                return out + ["eof"]
            out.append(json.loads(packet))

    def say(self, **what):
        self.ends[-1].send(json.dumps(what).encode())


class Base(unittest.TestCase):
    def setUp(self):
        self.helper = Helper()
        self.now = 1000.0
        self.rt = vars(scan._RT)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = tmp.name
        self.windows, self.panes = [], {}
        kitty = types.SimpleNamespace(get_boss=lambda: types.SimpleNamespace(listening_on="unix:/nonexistent"))
        for p in (patch.dict(os.environ, {"KITTYMUX_STATE": tmp.name, "KITTYMUX_NOTIFY": "1", "KITTYMUX_BELL": "0", "KITTYMUX_JOURNAL": "0"}),
                  patch.dict(sys.modules, {"kitty.fast_data_types": kitty}), patch.dict(self.rt, book={}, verdicts={}, notified={}),
                  patch.object(notices.subprocess, "Popen", self.helper.popen), patch.object(scan, "agent_of", lambda w: w.agent),
                  patch.object(scan, "_panes", lambda: self.panes), patch.object(scan, "_screen_text", lambda w: w.text),
                  patch.object(scan, "_checkpoint"), patch.object(scan, "_journal_note"), patch.object(scan.time, "monotonic", lambda: self.now)):
            p.start()
            self.addCleanup(p.stop)
        for key in ("notices", "notify_log", "decisions", "pending_inbox", "unread", "unread_here", "children", "attention"):
            self.rt.pop(key, None)

    def pane(self, wid=1, agent="claude", text=BUSY):
        w = types.SimpleNamespace(id=wid, agent=agent, text=text, is_focused=False, title="build", user_vars={})
        self.windows.append(w)
        return w

    def scan(self, *windows, step=1.0, times=1):
        for _ in range(times):
            self.now += step
            for w in windows or self.windows:
                scan.scan_window(w, self.now)
            for wid, st, agent, outcome in notices.poll(scan._RT, {str(w.id) for w in self.windows}):
                scan._record("notify", wid, agent, state=st, outcome=outcome)

    def hook(self, w, status, msg=""):
        self.panes[str(w.id)] = {"status": status, "ts_status": self.now, "msg": msg}

    def up(self):
        """The panes whose notice was asked for and not taken back."""
        self.seen = getattr(self, "seen", {})
        for p in self.helper.read() if self.helper.ends else []:
            if p == "eof":
                self.seen.clear()
            elif "show" in p:
                self.seen[p["show"][2]] = p["show"][12]
            else:
                self.seen.pop(p["clear"], None)
        return self.seen

    def outcomes(self):
        return [d.get("outcome", "") for d in self.rt.get("decisions") or () if d.get("kind") == "notify"]


class Clearing(Base):
    def ask(self, w):
        scan._announce(w, "permission", w.agent, "agent", "Claude needs your permission to use Deploy")

    def test_a_request_on_a_screen_nobody_can_read_stays(self):
        # claude: the busy line goes, kirX does not know the prompt, and the quiet screen used to read as "done".
        # qwen: no screen rules; its title stops changing (idle), then changes again (busy).
        for agent in ("claude", "qwen"):
            with self.subTest(agent=agent):
                w = self.pane(wid=len(self.windows) + 1, agent=agent)
                self.panes[str(w.id)] = {"ts_title": self.now}
                self.scan(w, times=3)
                self.ask(w)
                w.text = UNKNOWN
                self.scan(w, times=20)
                self.panes[str(w.id)] = {"ts_title": self.now}
                self.scan(w, times=3)
                self.assertEqual(self.up().get(str(w.id)), "waiting")
                self.assertNotIn("done", [e["kind"] for e in inbox.load(self.state) if e["w"] == str(w.id)])

    def test_quiet_request_never_becomes_a_finished_turn(self):
        for wid, mode in enumerate(("mute", "snooze", "visible"), 1):
            with self.subTest(mode=mode):
                w = self.pane(wid)
                self.scan(w, times=3)
                if mode == "mute":
                    quiet.set_muted(self.state, os.getpid(), wid, True)
                elif mode == "snooze":
                    quiet.set_snooze(self.state, os.getpid(), wid, 300)
                self.ask(w)
                w.text = UNKNOWN
                self.scan(w, times=12)
                self.assertEqual([e["kind"] for e in inbox.load(self.state) if e["w"] == str(wid)], ["permission"])
                self.assertNotEqual(self.rt["verdicts"][str(wid)]["state"], "done")
                self.assertEqual(str(wid) in self.up(), mode == "visible")

    def test_deferred_private_request_never_sends_its_title_or_words(self):
        w = self.pane()
        w.title = "unpublished project"
        with patch.dict(os.environ, KITTYMUX_NOTIFY_PRIVATE="1"), patch.object(inbox, "add", return_value=None):
            self.ask(w)
        scan._drain_inbox()
        notice = self.helper.read()[0]["show"]
        self.assertNotIn("unpublished", str(notice))
        self.assertNotIn("Deploy", str(notice))

    def test_idle_never_clears_a_request_or_a_limit(self):
        for kind, name in (("permission", "waiting"), ("limit", "limited")):
            w = self.pane(wid=len(self.windows) + 1)
            self.scan(w)
            scan._announce(w, kind, "claude", "agent", "x")
            w.text = ""
            self.hook(w, "idle")
            self.scan(w, times=10)
            self.assertEqual(self.up().get(str(w.id)), name)

    def test_progress_an_answer_focus_and_exit_clear_only_that_pane(self):
        def works_again(w):
            w.text = UNKNOWN
            self.scan(times=8)
            w.text = BUSY

        def hook(status):
            def change(w):
                w.text = ""
                self.scan(times=8)
                self.hook(w, status)
            return change

        def focus(w):
            w.is_focused = True

        def leave(w):
            w.agent = None

        for name, change in (("works again", works_again), ("its hook says working", hook("working")), ("its Stop hook", hook("done")),
                             ("focus", focus), ("exit", leave)):
            with self.subTest(name):
                self.rt.pop("notify_log", None)
                first, other = (self.pane(wid=len(self.windows) + i) for i in (1, 2))
                self.scan(first, other)
                self.ask(first)
                self.ask(other)
                self.assertEqual({"waiting"}, {self.up()[str(w.id)] for w in (first, other)})
                change(first)
                self.scan(first, other, step=.5)
                self.assertNotEqual(self.up().get(str(first.id)), "waiting")
                self.assertEqual(self.up()[str(other.id)], "waiting")
                other.is_focused = True
                self.scan()

    def test_a_newer_working_report_counts_while_the_screen_kept_saying_busy(self):
        w = self.pane()
        self.hook(w, "working")
        self.scan(times=3)
        self.ask(w)
        self.scan(times=3)
        self.assertEqual(self.up(), {"1": "waiting"})        # neither the busy line nor the older report is an answer
        self.hook(w, "working")
        self.scan()
        self.assertEqual((self.up(), self.rt["verdicts"]["1"]["state"]), ({}, "working"))

    def test_an_old_done_hook_does_not_clear_a_newer_request(self):
        w = self.pane(agent="qwen")
        self.scan()
        self.hook(w, "working")
        self.scan()
        self.ask(w)
        self.panes["1"] = {"status": "done", "ts_status": self.now - 5, "msg": ""}
        self.scan(times=3)
        self.assertEqual(self.up(), {"1": "waiting"})

    def test_a_finish_after_answered_work_is_still_announced(self):
        w = self.pane()
        self.scan()
        self.ask(w)
        self.scan(times=90)                  # answered at once: the busy line never left the screen
        w.text = UNKNOWN
        self.scan(times=10)
        self.assertEqual(self.up()["1"], "done")


class FailedHook(Base):
    def test_failure_beats_a_lingering_spinner(self):
        w = self.pane()
        self.scan()
        self.hook(w, "error", "build failed")
        self.scan(step=.5)
        self.assertEqual(self.up(), {"1": "error"})
        self.assertEqual(self.rt["verdicts"]["1"]["state"], "error")

    def test_a_failed_turn_is_an_error_until_you_look_or_it_works(self):
        for ends in ("focus", "work"):
            with self.subTest(ends):
                w = self.pane(wid=len(self.windows) + 1, agent="opencode", text="esc interrupt")
                self.scan(w, times=3)
                w.text = ""
                self.hook(w, "error", "key rejected")
                self.scan(w, times=8)
                v = self.rt["verdicts"][str(w.id)]
                self.assertEqual((v["state"], v["reason"]), ("error", "key rejected"))
                self.assertEqual(self.up()[str(w.id)], "error")
                if ends == "focus":
                    w.is_focused = True
                else:
                    w.text = BUSY
                self.scan(w, times=8)
                w.is_focused, w.text = False, ""
                self.scan(w, times=8)
                self.assertNotEqual(self.rt["verdicts"][str(w.id)]["state"], "error")


class Budget(Base):
    def ask(self, wid, n):
        return scan._notify(self.pane(wid), "waiting", f"Allow {n}?", "claude", f"event-{wid}-{n}")

    def test_one_noisy_pane_leaves_room_for_the_others(self):
        for n in range(6):
            self.ask(1, n)
            notices.clear(scan._RT, "1")
            self.now += .3
        self.assertEqual(self.outcome_of(2), notices.HANDED)
        self.assertTrue(self.ask(1, 9).startswith("suppressed: this pane"))
        self.now += notices.WINDOW_S
        self.assertEqual(self.ask(1, 10), notices.HANDED)

    def outcome_of(self, wid):
        return self.ask(wid, 0)

    def test_replacing_your_own_notice_is_free(self):
        self.assertEqual({self.ask(1, n) for n in range(20)}, {notices.HANDED})
        self.assertEqual([self.ask(w, 0) for w in range(2, 6)], [notices.HANDED] * 4)
        self.assertEqual(self.ask(6, 0), "suppressed: global notification rate limit")


class Channel(Base):
    def test_sent_is_logged_when_the_service_took_it(self):
        w = self.pane()
        self.scan()
        scan._record("notify", "1", "claude", outcome=scan._notify(w, "waiting", "Allow?", "claude", "event-1"))
        self.scan()
        self.assertNotIn("sent", self.outcomes())
        self.helper.say(w="1", n=1, shown=True)
        self.scan()
        self.assertEqual(self.outcomes()[-1], "sent")
        scan._notify(w, "error", "broke", "claude", "event-2")
        self.helper.say(w="1", n=2, shown=False, why="no notification service")
        self.scan()
        self.assertEqual(self.outcomes()[-1], "failed: no notification service")

    def test_a_helper_that_died_never_counts_as_sent(self):
        w = self.pane()
        scan._notify(w, "waiting", "Allow?", "claude", "event-1")
        self.helper.ends[-1].close()
        self.scan()
        self.assertEqual(self.outcomes(), ["error: the notice helper stopped before it was shown"])
        self.assertEqual(scan._notify(w, "waiting", "Allow?", "claude", "event-2"), notices.HANDED)
        self.assertEqual(len(self.helper.ends), 2)

    def test_one_helper_serves_every_pane_and_leaves_when_nothing_is_up(self):
        for wid in (1, 2, 3):
            scan._notify(self.pane(wid), "waiting", "Allow?", "claude", f"event-{wid}")
        self.assertEqual(len(self.helper.ends), 1)
        for w in self.windows:
            scan.clear_notice(w.id)
        self.scan()
        self.assertEqual(self.up(), {})
        self.assertIsNotNone(scan._RT.notices.channel)
        self.scan(step=notices.LINGER_S + 1)
        self.assertIsNone(scan._RT.notices.channel)
        self.assertEqual(self.helper.read(), ["eof"])

    def test_closed_windows_give_up_their_notice(self):
        scan._notify(self.pane(), "waiting", "Allow?", "claude", "event-1")
        self.windows.clear()
        notices.poll(scan._RT, set())
        self.assertEqual(self.up(), {})


def load_notify():
    loader = importlib.machinery.SourceFileLoader("mux_notify_under_test", str(Path(__file__).resolve().parents[1] / "bin/mux-notify"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def argv(wid, state="waiting"):
    return ["mux-notify", "unix:/nonexistent", wid, "1", "normal", "im", "kitty", "t", "b", "", "claude", "claude", state, "agent"]


class Desktop(unittest.TestCase):
    """The real helper against a stand-in bus: one call in flight per pane, and the test decides when and how it is answered."""

    def setUp(self):
        import kittymux_noticed as noticed
        self.kit, self.said, self.calls, self.closed, self.timers = load_notify(), [], [], [], {}
        desk = self.desk = noticed.Desk.__new__(noticed.Desk)
        noticed.Plain.__init__(desk, self.kit, Mock())
        desk.panes, desk.ending, desk.loop = {}, False, Mock()
        desk.read = lambda *notes: []
        desk.tell = lambda wid, n, **what: self.said.append((wid, n, what))
        ticks = iter(range(1, 1000))

        def arm(_seconds, call, *args):
            self.timers[tick := next(ticks)] = lambda: call(*args)
            return tick
        desk.GLib = types.SimpleNamespace(Variant=lambda _type, value: value, Error=TimeoutError, timeout_add_seconds=arm,
                                          source_remove=self.timers.pop)
        desk.Gio = Mock(DBusMessageType=types.SimpleNamespace(ERROR="error"))
        desk.Gio.DBusMessage.new_method_call.side_effect = lambda *_: Mock(set_body=lambda body: self.calls.append(body))
        desk.bus = Mock()
        desk.bus.call.side_effect = lambda _owner, _path, _name, _method, args, *_: self.closed.append(args[0])

    def packet(self, **what):
        self.desk.packets = lambda _flags: iter([what])
        self.desk.receive()

    def show(self, n, wid="7", state="waiting"):
        self.packet(n=n, show=argv(wid, state))

    def reply(self, nid=0, error="", wid="7"):
        """The service answers the pane's call: with the notice's id, an error, or nothing in time."""
        reply = Mock(get_message_type=lambda: "error" if error else "ok", get_error_name=lambda: error, get_sender=lambda: ":1.5")
        reply.get_body().unpack.return_value = (nid,)
        bus = self.desk.bus
        bus.send_message_with_reply_finish = Mock(return_value=reply, side_effect=None if nid or error else TimeoutError)
        self.desk.replied(bus, None, self.desk.panes[wid])

    def signal(self, name, *args):
        self.desk.signal(None, ":1.5", "", "", name, Mock(unpack=lambda: args))

    def expire(self):
        tick, late = self.timers.popitem()
        self.timers[tick] = late                         # GLib drops the source itself once the callback has returned False
        late()
        self.timers.pop(tick, None)

    def test_only_a_notice_that_asks_nothing_runs_out(self):
        """The notice of an agent that still asks stays in the desktop's list until there is evidence, however long you are away."""
        for n, (state, expire) in enumerate((("waiting", 0), ("limited", 0), ("done", 20000), ("error", 20000)), 1):
            self.show(n, state=state)
            self.assertEqual(self.calls[-1][-1], expire, state)
            self.reply(5)
            self.assertEqual(len(self.timers), bool(expire), state)
            send = self.kit.command(self.kit.parse(argv("7", state)), True)
            self.assertEqual(send[send.index("-t") + 1], str(expire))

    def test_an_expiry_never_takes_the_replacement(self):
        self.show(1, state="done")
        self.reply(5)
        self.assertEqual(len(self.timers), 1)
        self.show(2, state="error")
        self.assertEqual(self.timers, {})                # in flight: there is no deadline that could close id 5
        self.reply(5)
        self.assertEqual((self.closed, len(self.timers)), ([], 1))
        self.expire()
        self.assertEqual((self.closed, self.said[-1]), ([5], ("7", 2, {"gone": "expired"})))
        self.assertEqual((self.desk.panes, self.timers), ({}, {}))

    def test_a_refused_replacement_leaves_nothing_behind(self):
        for error in ("org.example.Refused", ""):        # refused, or no answer in time
            self.show(1, state="done")
            self.reply(5)
            self.show(2)
            self.reply(error=error)
            self.assertIs(self.said[-1][2]["shown"], False)
            self.assertEqual((self.closed, self.desk.panes, self.timers), ([5], {}, {}))
            self.closed.clear()

    def test_every_way_out_forgets_the_pane(self):
        ways = (lambda: self.packet(clear="7"), lambda: self.signal("NotificationClosed", 5, 2), lambda: self.signal("ActionInvoked", 5, "jump"),
                lambda: self.desk.owner_changed(None, "", "", "", "", Mock(unpack=lambda: ("", ":1.5", ""))))
        with patch.object(self.kit, "follow"):
            for n, way in enumerate(ways * 5, 1):
                self.show(n, state="done" if n % 2 else "waiting")
                self.reply(5)
                self.assertEqual(list(self.desk.panes), ["7"])
                way()
                self.assertEqual((self.desk.panes, self.timers), ({}, {}))

    def test_what_arrives_during_a_call_waits_for_the_reply(self):
        self.show(1)
        self.show(2)
        self.show(3)
        self.reply(5)
        self.assertEqual(len(self.calls), 2)             # the newest only, in place of the first
        self.assertEqual(self.calls[-1][1], 5)
        self.signal("NotificationClosed", 5, 2)          # the first one was dismissed: not the third
        self.assertNotIn("gone", str(self.said))
        self.reply(6)
        self.assertEqual((self.said[-1], self.closed), (("7", 3, {"shown": True}), []))
        self.show(4)
        self.packet(clear="7")
        self.reply(6)
        self.assertEqual((self.closed, self.desk.panes), ([6], {}))


class Workers(unittest.TestCase):
    """Without PyGObject: real notify-send stand-ins, which wait like `notify-send --wait`."""

    def setUp(self):
        import kittymux_noticed as noticed
        # A background shell job ignores SIGINT and its children inherit that. serve() sees to it in the real helper.
        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.default_int_handler))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        stub = Path(tmp.name, "notify-send")
        stub.write_text("#!/bin/sh\necho 7\nexec sleep 30\n")
        stub.chmod(0o700)
        path = patch.dict(os.environ, PATH=f"{tmp.name}:{os.environ['PATH']}")
        path.start()
        self.addCleanup(path.stop)
        self.helper = noticed.Plain(load_notify(), Mock())
        self.said, self.started = [], []
        self.helper.tell = lambda wid, n, **what: self.said.append((n, what))
        popen = noticed.subprocess.Popen
        spy = patch.object(noticed.subprocess, "Popen", lambda *a, **kw: self.started.append(popen(*a, **kw)) or self.started[-1])
        spy.start()
        self.addCleanup(spy.stop)
        self.addCleanup(lambda: [p.kill() for p in self.started])

    def until(self, test):
        end = time.monotonic() + 8
        while not test():
            self.assertLess(time.monotonic(), end, (self.said, self.started))
            time.sleep(.005)

    def running(self):
        return [p for p in self.started if p.poll() is None]

    def test_a_pane_has_one_worker_and_a_clear_ends_it(self):
        for n in (1, 2, 3):
            self.helper.show(n, argv("7"))
            self.until(lambda: (n, {"shown": True}) in self.said)
        self.helper.show(4, argv("8"))
        self.until(lambda: (4, {"shown": True}) in self.said and len(self.running()) == 2)
        self.helper.clear("7")
        self.until(lambda: len(self.running()) == 1)
        self.helper.clear()
        self.until(lambda: not self.running() and not self.helper.procs)

    def test_a_worker_that_starts_after_its_clear_ends_too(self):
        with patch.object(threading, "Thread"):
            self.helper.show(1, argv("7"))
        self.helper.clear("7")
        self.helper.wait(1, argv("7"))
        self.assertEqual((len(self.started), self.running(), self.helper.procs), (1, [], {}))


if __name__ == "__main__":
    unittest.main()
