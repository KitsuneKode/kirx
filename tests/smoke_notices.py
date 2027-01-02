"""The scanner, the real notice helper and a stand-in notification service on a bus of their own. Never the user's bus: the driver starts a
dbus-daemon that knows only this rig's service folder, and a tripwire checks the address. SKIP without PyGObject or dbus-daemon."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_inbox as inbox  # noqa: E402
import kittymux_notices as notices  # noqa: E402
import kittymux_scan as scan  # noqa: E402

BUS = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:path={d}/bus</listen><auth>EXTERNAL</auth><servicedir>{d}/services</servicedir>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/></policy></busconfig>"""


class Rig:
    def __init__(self, d):
        self.d, self.log, self.service, self.outcomes, self.live = d, d / "log", None, {}, set()

    def start(self, service=True):
        env = dict(os.environ, FAKE_LOG=str(self.log))
        n = len(self.seen("own"))
        self.service = subprocess.Popen([sys.executable, str(ROOT / "tests/fake_notifications.py")], env=env)
        self.until(lambda: len(self.seen("own")) > n, "the stand-in service did not start")

    def stop(self):
        self.service.terminate()
        self.service.send_signal(signal.SIGCONT)            # if it was stopped: it ends before it reads anything
        self.service.wait()

    def seen(self, *names):
        try:
            events = [json.loads(line) for line in self.log.read_text().splitlines()]
        except OSError:
            return []
        return [e for e in events if not names or e["m"] in names]

    def tell(self, line):
        tmp = self.d / "ctl"
        tmp.write_text(line + "\n")
        n = len(self.seen("jump", "dismiss"))
        tmp.rename(str(self.log) + ".ctl")
        self.until(lambda: len(self.seen("jump", "dismiss")) > n, line)

    def poll(self):
        scan._drain_inbox()                                  # as every scan does: an event that met a busy inbox comes now
        for wid, _state, _agent, outcome in notices.poll(scan._RT, self.live):
            self.outcomes.setdefault(wid, []).append(outcome)

    def until(self, test, what, seconds=6):
        end = time.monotonic() + seconds
        while not test():
            self.poll()
            if time.monotonic() > end:
                raise SystemExit(f"FAIL {what}\n  log {self.seen()[-4:]}\n  outcomes {self.outcomes}")
            time.sleep(.005)

    def say(self, wid, kind, text):
        vars(scan._RT).pop("notify_log", None)              # the budget has its own tests
        self.live.add(str(wid))
        window = SimpleNamespace(id=wid, is_focused=False, title="sample")
        got = scan._announce(window, kind, "claude", "agent", text, tag="psp" if kind == "error" else "")
        assert got in (notices.HANDED, "inbox busy: deferred"), got

    def up(self, wid, body):
        """The pane's newest notice says `body` and is on screen."""
        mine = [e for e in self.seen("Notify") if e["window"] == str(wid)]
        return bool(mine) and mine[-1]["body"] == body and not any(
            e["id"] == mine[-1]["id"] and e["t"] > mine[-1]["t"] for e in self.seen("Close", "dismiss"))

    def gone(self, wid):
        mine = [e for e in self.seen("Notify") if e["window"] == str(wid)][-1]
        return any(e["id"] == mine["id"] and e["t"] > mine["t"] for e in self.seen("Close"))

    def helper(self):
        return [p.pid for p in vars(scan._RT).get("children", []) if p.poll() is None]

    def restart_helper(self):
        for wid in list(self.live):
            scan.clear_notice(wid)
        if hub := vars(scan._RT).pop("notices", None):
            if hub.channel:
                hub.channel.close()
        self.until(lambda: not self.helper(), "the helper outlived its channel")
        self.outcomes.clear()
        self.live.clear()


def exercise(d):
    r = Rig(d)
    kitty = d / "bin/kitty"
    kitty.write_text('#!/bin/sh\nsleep 0.4\necho "$@" >> "$KITTYMUX_STATE/focus"\n')
    kitty.chmod(0o700)
    boss = SimpleNamespace(listening_on=f"unix:{d}/fake")
    sys.modules["kitty.fast_data_types"] = SimpleNamespace(get_boss=lambda: boss)

    # Nobody serves and nothing can be started: say so, never "sent".
    r.say(1, "permission", "Allow nobody?")
    r.until(lambda: r.outcomes.get("1"), "no outcome without a service")
    assert r.outcomes["1"] == ["failed: no notification service, and notify-send is not installed"], r.outcomes
    print("PASS no service and no notify-send: failed, not sent")

    # A notify-send that works (and reports Jump) is used when D-Bus has nobody.
    stub = d / "bin/notify-send"
    stub.write_text('#!/bin/sh\necho "$@" >> "$KITTYMUX_STATE/sends"\necho 7\ncase "$*" in *action*) sleep 0.2; echo jump;; esac\n')
    stub.chmod(0o700)
    r.say(2, "permission", "Allow plain?")
    r.until(lambda: r.outcomes.get("2") == ["sent"], "notify-send was not used")
    r.until(lambda: (d / "state/focus").exists(), "notify-send's Jump did nothing")
    assert (d / "state/focus").read_text().split()[-1] == "id:2"
    r.restart_helper()

    # Without PyGObject the same, from the start.
    (d / "nogi/gi").mkdir(parents=True)
    (d / "nogi/gi/__init__.py").write_text("raise ImportError('not here')\n")
    os.environ["PYTHONPATH"] = str(d / "nogi")
    r.say(3, "permission", "Allow without gi?")
    r.until(lambda: r.outcomes.get("3") == ["sent"], "notify-send was not used without PyGObject")
    del os.environ["PYTHONPATH"]
    stub.write_text("#!/bin/sh\nexit 1\n")
    r.restart_helper()
    print("PASS notify-send fallback: no service, no PyGObject, Jump")

    # The service is installed but not running: D-Bus starts it.
    (d / "services/fake.service").write_text("[D-BUS Service]\nName=org.freedesktop.Notifications\n"
                                             f"Exec=/usr/bin/env FAKE_LOG={r.log} {sys.executable} {ROOT}/tests/fake_notifications.py\n")
    subprocess.run(["dbus-send", "--session", "--dest=org.freedesktop.DBus", "--type=method_call", "--print-reply", "/", "org.freedesktop.DBus.ReloadConfig"],
                   check=True, stdout=subprocess.DEVNULL)
    r.say(4, "permission", "Allow on demand?")
    r.until(lambda: r.up(4, "Allow on demand?") and r.outcomes.get("4") == ["sent"], "D-Bus did not start the service")
    print("PASS the service starts on demand")
    os.kill(r.seen("own")[-1]["pid"], signal.SIGTERM)
    (d / "services/fake.service").unlink()
    r.restart_helper()
    r.log.unlink()
    r.start()

    # Replace in place; panes apart; one process for all; each way out clears only its own.
    r.say(11, "error", "first")
    r.until(lambda: r.up(11, "first"), "no notice")
    r.say(11, "error", "next")
    r.until(lambda: r.up(11, "next"), "no replacement")
    first, second = r.seen("Notify")[-2:]
    assert second["id"] == first["id"] == second["replaces"], "a second notice piled up"
    for wid in range(12, 16):
        r.say(wid, "permission", f"Allow {wid}?")
        r.until(lambda: r.up(wid, f"Allow {wid}?"), "another pane's notice")
    helper, = r.helper()
    pss = next(int(line.split()[1]) for line in open(f"/proc/{helper}/smaps_rollup") if line.startswith("Pss:"))
    inbox.ack(scan.state_dir(), time.time(), window=12, pid=os.getpid())
    r.until(lambda: r.gone(12), "an answer elsewhere did not withdraw it")
    scan._ack_window("13")
    r.until(lambda: r.gone(13), "focus did not withdraw it")
    r.live.discard("14")
    r.until(lambda: r.gone(14), "a closed window kept its notice")
    assert r.up(11, "next") and r.up(15, "Allow 15?")
    assert {e["window"]: e["expire"] for e in r.seen("Notify") if e["window"] in ("11", "15")} == {"11": 20000, "15": 0}
    print(f"PASS replace, answer, focus and close, one helper for 5 panes ({pss / 1024:.0f} MiB)")

    # A notice dismissed, answered or jumped from while the next one is on its way: the next one stays.
    for n in range(10):
        wid = 100 + n
        r.say(wid, "permission", f"Q1 {n}?")
        r.until(lambda: r.up(wid, f"Q1 {n}?"), "first question")
        r.tell(f"dismiss {r.seen('Notify')[-1]['id']}")
        r.say(wid, "error", f"E {n}")
        r.until(lambda: r.up(wid, f"E {n}"), f"lost after a dismissal, try {n}")
    for n in range(10):
        wid = 200 + n
        r.say(wid, "permission", f"Q1 {n}?")
        if n % 2:
            r.until(lambda: r.up(wid, f"Q1 {n}?"), "first question")
        inbox.ack(scan.state_dir(), time.time(), window=str(wid), pid=os.getpid())
        r.say(wid, "permission", f"Q2 {n}?")
        r.until(lambda: r.up(wid, f"Q2 {n}?"), f"lost after an answer, try {n}")
    for n in range(3):
        wid = 300 + n
        r.say(wid, "permission", "Q1?")
        r.until(lambda: r.up(wid, "Q1?"), "first question")
        r.tell(f"jump {r.seen('Notify')[-1]['id']}")
        r.say(wid, "error", "next")
        r.until(lambda: any(e["body"] == "next" and e["window"] == str(wid) for e in r.seen("Notify")), "lost during a jump", 1)
        r.until(lambda: f"id:{wid}" in (d / "state/focus").read_text(), "the jump did not focus")
    print("PASS nothing lost after a dismissal (10), an answer (10) or a slow jump (3)")

    # The service restarts and its ids start over: no stranger's notice is touched.
    r.say(401, "permission", "Allow before?")
    r.until(lambda: r.up(401, "Allow before?"), "before the restart")
    r.stop()
    r.start()
    r.say(402, "permission", "Allow stranger?")
    r.until(lambda: r.up(402, "Allow stranger?"), "after the restart")
    scan._ack_window("401")
    r.say(401, "question", "Which one?")
    r.until(lambda: r.up(401, "Which one?"), "the same pane after the restart")
    assert r.up(402, "Allow stranger?") and not [e for e in r.seen("Close") if not e["known"]][-1:], "closed an id that was not ours"

    # kitty dies: EOF withdraws everything and ends the helper.
    assert len(r.helper()) == 1, r.helper()
    scan._RT.notices.channel.close()
    r.until(lambda: r.gone(401) and r.gone(402), "EOF left something behind")
    r.outcomes.clear()
    vars(scan._RT).pop("notices")
    r.until(lambda: not r.helper(), "EOF did not end the helper")

    # A helper that is killed is not "sent", and the next notice gets a new one. The service is stopped meanwhile: it cannot accept first.
    r.service.send_signal(signal.SIGSTOP)
    r.say(501, "permission", "Allow one?")
    r.until(r.helper, "no helper started")
    os.kill(r.helper()[0], signal.SIGKILL)
    r.until(lambda: r.outcomes.get("501"), "a killed helper went unnoticed")
    assert r.outcomes["501"] == ["error: the notice helper stopped before it was shown"], r.outcomes
    r.stop()
    r.start()
    r.say(501, "question", "Which two?")
    r.until(lambda: r.up(501, "Which two?"), "no new helper")
    scan._ack_window("501")
    r.until(lambda: not r.helper(), "the helper stayed with nothing to show", notices.LINGER_S + 3)
    assert r.seen()[-1]["open"] == 0, r.seen()[-1]
    print("PASS service restart, EOF, a killed helper, no helper left")
    r.stop()


def main():
    if not shutil.which("dbus-daemon") or subprocess.run([sys.executable, "-c", "from gi.repository import Gio"], capture_output=True).returncode:
        print("SKIP: needs dbus-daemon and PyGObject")
        return
    with tempfile.TemporaryDirectory(prefix="kn-", dir="/tmp") as tmp:
        d = Path(tmp)
        for name in ("state", "services", "bin"):
            (d / name).mkdir(mode=0o700)
        for tool in ("env", "sh", "sleep", "python3", "dbus-send"):         # a PATH without this machine's notify-send and kitty
            (d / "bin" / tool).symlink_to(shutil.which(tool))
        (d / "bus.conf").write_text(BUS.format(d=d))
        for var in ("DISPLAY", "WAYLAND_DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE", "KITTY_LISTEN_ON", "KITTY_WINDOW_ID", "KITTY_PID", "KITTYMUX_TARGET", "PYTHONPATH"):
            os.environ.pop(var, None)
        os.environ.update(DBUS_SESSION_BUS_ADDRESS=f"unix:path={d}/bus", KITTYMUX_STATE=f"{d}/state", KITTYMUX_SOCKET_DIRS=tmp, KITTYMUX_NOTIFY="1", KITTYMUX_NOTIFY_PRIVATE="0",
                          GIO_USE_VFS="local", XDG_RUNTIME_DIR=tmp, XDG_DATA_DIRS=tmp, XDG_DATA_HOME=tmp, PATH=f"{d}/bin")
        bus = subprocess.Popen([DAEMON, f"--config-file={d}/bus.conf", "--nofork", "--nopidfile"])
        try:
            end = time.monotonic() + 10
            while not (d / "bus").exists():
                if bus.poll() is not None or time.monotonic() > end:
                    raise SystemExit(f"FAIL: dbus-daemon did not start (exit status {bus.poll()})")
                time.sleep(.01)
            exercise(d)
        finally:
            bus.terminate()
            bus.wait()


DAEMON = shutil.which("dbus-daemon")
if __name__ == "__main__":
    main()
