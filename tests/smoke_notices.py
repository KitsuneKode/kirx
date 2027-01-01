"""Run with python3 tests/smoke_notices.py. Never connect to the inherited bus."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))


def exercise():
    from gi.repository import Gio, GLib
    import kittymux_scan as scan
    import kittymux_inbox as inbox
    directory = Path(scan.state_dir())
    kitty = directory / "kitty"
    kitty.write_text('#!/bin/sh\necho "$@" > "$KITTYMUX_STATE/focus"\n')
    kitty.chmod(0o700)
    os.environ["PATH"] = f"{directory}:{os.environ['PATH']}"
    os.environ.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
    boss = SimpleNamespace(listening_on="unix:" + str(directory / "fake"))
    sys.modules["kitty.fast_data_types"] = SimpleNamespace(get_boss=lambda: boss)

    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    name = "org.freedesktop.Notifications"
    path = "/org/freedesktop/Notifications"
    api = Gio.DBusNodeInfo.new_for_xml(f"""<node><interface name="{name}">
        <method name="GetCapabilities"><arg type="as" direction="out"/></method>
        <method name="GetServerInformation"><arg type="s" direction="out"/><arg type="s" direction="out"/>
        <arg type="s" direction="out"/><arg type="s" direction="out"/></method>
        <method name="Notify">{''.join(f'<arg type="{t}" direction="in"/>' for t in ('s','u','s','s','s','as','a{sv}','i'))}
        <arg type="u" direction="out"/></method>
        <method name="CloseNotification"><arg type="u" direction="in"/></method>
        </interface></node>""")
    sent, closed = [], []

    def call(_, sender, obj, iface, method, params, reply):
        args = params.unpack()
        if method == "Notify":
            sent.append(args)
            result = GLib.Variant("(u)", (args[1] or len(sent),))
        elif method == "CloseNotification":
            closed.append(args[0])
            result = None
        elif method == "GetCapabilities":
            result = GLib.Variant("(as)", (["actions"],))
        else:
            result = GLib.Variant("(ssss)", ("fake", "fake", "1", "1.2"))
        reply.return_value(result)

    bus.register_object(path, api.interfaces[0], call)
    def own(conn):
        conn.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                       "RequestName", GLib.Variant("(su)", (name, 0)), None, 0, 1000)
    own(bus)

    def until(test, what):
        end = time.monotonic() + 3
        ctx = GLib.MainContext.default()
        while not test():
            if time.monotonic() > end:
                raise AssertionError(what)
            ctx.iteration(False)
            time.sleep(.01)

    def announce(wid, msg):
        window = SimpleNamespace(id=wid, is_focused=False, title="sample")
        assert scan._announce(window, "error", "claude", "agent", msg, tag="psp") == "sent"

    announce(1, "first")
    until(lambda: sent, "no notice")
    announce(1, "next")
    until(lambda: len(sent) == 2, "replacement missing")
    assert sent[1][1] == 1, "a second notice piled up instead of replacing the first"
    assert sent[1][4] == "next" and sent[1][6]["x-kittymux-window"] == "1"
    announce(2, "another pane")
    until(lambda: len(sent) == 3, "other pane missing")
    assert sent[2][1] == 0
    inbox.ack(scan.state_dir(), time.time(), window=1, pid=os.getpid())
    until(lambda: closed == [1], "answer did not withdraw the right notice")
    assert len(inbox.load(scan.state_dir())) == 2  # two reports of the same error fold
    scan._ack_window("2")
    until(lambda: closed == [1, 3], "focus did not withdraw the other notice")
    announce(3, "exit")
    until(lambda: len(sent) == 4, "exit case missing")
    scan._RT.notices["3"].close()  # EOF, as on abrupt kitty exit
    until(lambda: closed == [1, 3, 4], "helper leaked the notice on EOF")
    announce(4, "old owner")
    until(lambda: len(sent) == 5, "owner case missing")
    bus.set_exit_on_close(False)
    bus.close_sync()
    other = Gio.DBusConnection.new_for_address_sync(os.environ["DBUS_SESSION_BUS_ADDRESS"],
        Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None)

    other.register_object(path, api.interfaces[0], call)
    own(other)
    scan._ack_window("4")
    until(lambda: not scan.reap_children(), "helper survived exit")
    assert closed == [1, 3, 4], "closed a recycled ID on another service"
    scan._RT.notify_log.clear()
    announce(6, "jump")
    until(lambda: len(sent) == 6, "action notice missing")
    assert sent[-1][5] == ["jump", "Jump to it"]
    other.emit_signal(None, path, name, "ActionInvoked", GLib.Variant("(us)", (6, "jump")))
    until(lambda: not scan.reap_children(), "action did not finish")
    assert (directory / "focus").read_text().strip().endswith("focus-window --match id:6")
    assert inbox.load(scan.state_dir())[-1]["status"] == "read"
    other.close_sync()
    announce(5, "no service")
    until(lambda: not scan.reap_children(), "missing service blocked helper")
    assert len(inbox.load(scan.state_dir())) == 6
    print("PASS private bus: replace, answer, focus, EOF, owner change, absent service")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        env = dict(os.environ, GIO_USE_VFS="local", KITTYMUX_STATE=d, KITTYMUX_NOTIFY="1", XDG_DATA_DIRS=d, XDG_DATA_HOME=d)
        for var in ("DISPLAY", "WAYLAND_DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE"):
            env.pop(var, None)
        # Only the private subprocess imports Gio and the scanner.
        subprocess.run(["dbus-run-session", "--", sys.executable, "-c", "import smoke_notices; smoke_notices.exercise()"],
                       cwd=ROOT / "tests", env=env, check=True, timeout=20)
