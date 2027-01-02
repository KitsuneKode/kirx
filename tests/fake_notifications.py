"""A notification service for tests/smoke_notices.py, on the private bus that rig starts. Writes what it was asked to $FAKE_LOG, one JSON line
each. Commands arrive as lines in $FAKE_LOG.ctl (renamed into place): `jump ID`, `dismiss ID`."""
import json
import os
import time

from gi.repository import Gio, GLib

LOG, NAME, PATH = os.environ["FAKE_LOG"], "org.freedesktop.Notifications", "/org/freedesktop/Notifications"
bus = Gio.bus_get_sync(Gio.BusType.SESSION)
last, shown = 0, set()


def log(**what):
    with open(LOG, "a") as f:
        f.write(json.dumps({"t": time.time(), **what, "open": len(shown)}) + "\n")


def emit(name, types, *args):
    bus.emit_signal(None, PATH, NAME, name, GLib.Variant(types, args))


def call(_bus, _sender, _path, _iface, method, params, reply):
    global last
    args = params.unpack()
    if method == "Notify":
        new = args[1] if args[1] in shown else last + 1
        last = max(last, new)
        shown.add(new)
        log(m="Notify", id=new, replaces=args[1], title=args[3], body=args[4], actions=args[5], expire=args[7], window=args[6].get("x-kittymux-window"))
        reply.return_value(GLib.Variant("(u)", (new,)))
    elif method == "CloseNotification":
        known = args[0] in shown
        shown.discard(args[0])
        log(m="Close", id=args[0], known=known)
        reply.return_value(None)
        emit("NotificationClosed", "(uu)", args[0], 3)
    elif method == "GetCapabilities":
        reply.return_value(GLib.Variant("(as)", (["actions", "body"],)))
    else:
        reply.return_value(GLib.Variant("(ssss)", ("fake", "fake", "1", "1.2")))


def control():
    try:
        os.rename(LOG + ".ctl", LOG + ".now")
    except OSError:
        return True
    with open(LOG + ".now") as f:
        for line in f:
            what, nid = line.split()
            if what == "jump":
                emit("ActionInvoked", "(us)", int(nid), "jump")
            else:
                shown.discard(int(nid))
                emit("NotificationClosed", "(uu)", int(nid), 2)
            log(m=what, id=int(nid))
    return True


def method(name, takes="", gives=""):
    args = "".join(f'<arg type="{t}" direction="{d}"/>' for d, ts in (("in", takes.split()), ("out", gives.split())) for t in ts)
    return f'<method name="{name}">{args}</method>'


api = Gio.DBusNodeInfo.new_for_xml(
    f'<node><interface name="{NAME}">' + method("Notify", "s u s s s as a{sv} i", "u") + method("CloseNotification", "u")
    + method("GetCapabilities", "", "as") + method("GetServerInformation", "", "s s s s") + "</interface></node>")
bus.register_object(PATH, api.interfaces[0], call)
GLib.timeout_add(5, control)
Gio.bus_own_name_on_connection(bus, NAME, 0, lambda *_: log(m="own", pid=os.getpid()), None)
GLib.MainLoop().run()
