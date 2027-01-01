"""The notice helper (`bin/mux-notify --serve`): one process shows every desktop notice of one kitty.

kitty's side is kittymux_notices. Packets arrive on stdin, a SOCK_SEQPACKET socket: {"n", "show": argv} and {"clear": window id}. Every
`show` is answered by {"w", "n", "shown": true}, or false and why: only an accepted notice is logged as "sent". A notice that goes away by
itself is answered by {"w", "n", "gone": how}. EOF (kitty died, or nothing is shown) withdraws what is left and ends the process.

With PyGObject the helper speaks D-Bus: it replaces and withdraws notices, and lets D-Bus start the service. Without it, or without a
service it can reach, `notify-send` shows a notice whose life the desktop controls.
"""
import json
import socket
import subprocess
import threading

from kittymux_notices import ASKS

NAME, PATH = "org.freedesktop.Notifications", "/org/freedesktop/Notifications"
START_S = 10          # for the service to answer, its start by D-Bus included
SHOWN_S = 30          # a notice that asks nothing of you is withdrawn this long after its latest replacement
LATE = "the notification service did not answer in time"


class Plain:
    """notify-send, one waiting process per notice (it can report Jump, not withdraw)."""

    def __init__(self, kit, channel):
        self.kit, self.channel, self.procs, self.asked = kit, channel, {}, {}

    def tell(self, wid, n, **what):
        try:
            self.channel.send(json.dumps({"w": wid, "n": n, **what}).encode(), socket.MSG_DONTWAIT | socket.MSG_NOSIGNAL)
        except OSError:
            pass

    def packets(self, flags=0):
        """What is waiting now, then None at EOF."""
        while True:
            try:
                packet = self.channel.recv(65536, flags)
            except BlockingIOError:
                return
            except OSError:
                packet = b""
            yield json.loads(packet) if packet else None
            if not packet:
                return

    def show(self, n, argv):
        self.asked[argv[2]] = n
        threading.Thread(target=self.wait, args=(n, argv), daemon=True).start()

    def wait(self, n, argv):
        wid, note = argv[2], self.kit.parse(argv)
        if note is None:
            return self.tell(wid, n, shown=False, why="bad arguments")
        why = "no notification service, and notify-send is not installed"
        for action in (True, False) if note.socket else (False,):    # an old libnotify knows neither --action nor --print-id
            if self.asked.get(wid) != n:
                return self.tell(wid, n, shown=False, why="it was over before it was shown")
            try:
                proc = subprocess.Popen(self.kit.command(note, action, *(["--print-id"] if action else [])),
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            except OSError:
                break
            self.procs[wid] = proc
            late = threading.Timer(START_S, proc.kill)
            late.start()
            told = proc.stdout.readline().strip() if action else ""      # its id: the service took it
            if not action:
                proc.wait()
            late.cancel()
            if told or (not action and proc.returncode == 0):
                self.tell(wid, n, shown=True)
                answer = proc.stdout.read().strip() if action else ""
                proc.wait()
                if self.procs.get(wid) is proc:
                    self.procs.pop(wid, None)
                    self.tell(wid, n, gone="jumped" if answer == "jump" else "closed")
                if answer == "jump":
                    self.kit.follow(note)
                return
            if proc.wait() < 0:
                why = LATE
                break
            why = "notify-send failed"
        self.tell(wid, n, shown=False, why=why)

    def clear(self, wid):
        self.asked.pop(wid, None)
        proc = self.procs.pop(wid, None)
        if proc and proc.poll() is None:
            proc.kill()

    def run(self):
        for packet in self.packets():
            if packet is None:
                break
            if "show" in packet:
                self.show(packet["n"], packet["show"])
            else:
                self.clear(packet["clear"])
        for wid in list(self.procs):
            self.clear(wid)


class Pane:
    """One pane's notice. `want` is the newest (n, note) not yet handed over; `off` withdraws. One call to the service at a time."""

    def __init__(self, wid):
        self.wid, self.id, self.owner, self.timer = wid, 0, "", 0
        self.n, self.argv, self.note, self.want, self.off, self.busy = 0, None, None, None, False, False


class Desk(Plain):
    """The notification service over D-Bus. Calls are asynchronous, so a reply and a "closed" signal are handled in the order the service
    sent them: a notice dismissed just before its replacement cannot take the replacement with it."""

    def __init__(self, kit, channel):
        super().__init__(kit, channel)
        import kittymux_inbox
        import kittymux_layout
        from gi.repository import Gio, GLib
        self.Gio, self.GLib, self.inbox, self.state_dir = Gio, GLib, kittymux_inbox, kittymux_layout.state_dir()
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.bus.set_exit_on_close(False)
        self.loop, self.panes, self.ending = GLib.MainLoop(), {}, False
        quiet = Gio.DBusSignalFlags.NONE
        self.bus.signal_subscribe(None, NAME, None, PATH, None, quiet, self.signal)
        self.bus.signal_subscribe("org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged", None, NAME, quiet, self.owner_changed)
        self.bus.connect("closed", lambda *_: self.loop.quit())
        # An answer from another app acknowledges the event: watch the inbox's atomic snapshot, then read the event itself.
        self.watch = Gio.File.new_for_path(kittymux_inbox.snapshot_path(self.state_dir)).monitor_file(Gio.FileMonitorFlags.NONE)
        self.watch.connect("changed", self.inbox_changed)
        GLib.io_add_watch(channel.fileno(), GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self.receive)

    def run(self):
        self.loop.run()
        for wid in list(self.procs):
            super().clear(wid)
        if not self.bus.is_closed():
            self.bus.flush_sync()

    def receive(self, *_):
        touched = {}
        for packet in self.packets(socket.MSG_DONTWAIT):          # all of them first: only the newest per pane is shown
            if packet is None:
                self.ending = True
                for pane in self.panes.values():
                    pane.want, pane.off = None, True
                touched = dict(self.panes)
                break
            wid = packet["show"][2] if "show" in packet else packet["clear"]
            pane = touched[wid] = self.panes.setdefault(wid, Pane(wid))
            pane.want, pane.off = ((packet["n"], packet["show"]), False) if "show" in packet else (None, True)
        for pane in touched.values():
            self.pump(pane)
        self.rest()
        return not self.ending

    def rest(self):
        if self.ending and not any(p.busy for p in self.panes.values()):
            self.loop.quit()

    def read(self, *notes):
        """The notes among these whose event was answered or read."""
        ids = {note.event for note in notes if note and note.event}
        if not ids:
            return []
        done = {e["id"] for e in self.inbox.load(self.state_dir) if e["id"] in ids and e.get("status") != "unread"}
        return [note for note in notes if note and note.event in done]

    def inbox_changed(self, *_):
        shown = [p for p in self.panes.values() if p.note and not p.want and (p.id or p.busy)]
        done = self.read(*(p.note for p in shown))
        for pane in shown:
            if pane.note in done:
                pane.off = True
                self.tell(pane.wid, pane.n, gone="answered")
                self.pump(pane)

    def pump(self, pane):
        if pane.busy:
            return                                                  # the reply comes back here
        if pane.want:
            (pane.n, pane.argv), pane.want = pane.want, None
            pane.note = self.kit.parse(pane.argv)
            if pane.note is None:
                self.tell(pane.wid, pane.n, shown=False, why="bad arguments")
                pane.off = True
            elif self.read(pane.note):
                self.tell(pane.wid, pane.n, shown=False, why="it was answered first")
                pane.off = True
            else:
                super().clear(pane.wid)
                return self.notify(pane)
        if pane.off:
            self.withdraw(pane)
            super().clear(pane.wid)

    def notify(self, pane):
        note, V = pane.note, self.GLib.Variant
        hints = {"category": V("s", note.category), "urgency": V("y", ("low", "normal", "critical").index(note.urgency)),
                 "x-kittymux-pid": V("s", note.pid), "x-kittymux-window": V("s", note.window)}
        for hint in note.hints:
            _, key, value = hint.split(":")
            hints[key] = V("s", value)
        body = V("(susssasa{sv}i)", ("kittymux", pane.id, self.kit.safe_icon(note.icon), note.title, note.body,
                                     ["jump", "Jump to it"] if note.socket else [], hints, self.kit.EXPIRE_MS))
        # An id belongs to the connection that gave it. A new notice goes to the name, so D-Bus starts a service that is not running.
        message = self.Gio.DBusMessage.new_method_call(pane.owner if pane.id else NAME, PATH, NAME, "Notify")
        message.set_body(body)
        pane.busy = True
        self.bus.send_message_with_reply(message, self.Gio.DBusSendMessageFlags.NONE, START_S * 1000, None, self.replied, pane)

    def replied(self, bus, result, pane):
        pane.busy = False
        why = ""
        try:
            reply = bus.send_message_with_reply_finish(result)
            if reply.get_message_type() == self.Gio.DBusMessageType.ERROR:
                name = reply.get_error_name() or ""
                gone = "Spawn" in name or name.endswith((".ServiceUnknown", ".NameHasNoOwner"))
                if gone and pane.id:                              # its service left: a new notice, from whoever serves now
                    pane.id = 0
                    if not (pane.want or pane.off):
                        return self.notify(pane)
                why = "none" if gone else "the notification service refused it"
            else:
                pane.id, pane.owner = reply.get_body().unpack()[0], reply.get_sender()
        except self.GLib.Error:
            why = LATE
        if not why:
            self.tell(pane.wid, pane.n, shown=True)
            self.expire(pane)
        elif why != "none":
            self.tell(pane.wid, pane.n, shown=False, why=why)
        elif not (pane.want or pane.off):
            self.show(pane.n, pane.argv)
        self.pump(pane)
        self.rest()

    def expire(self, pane):
        if pane.timer:
            self.GLib.source_remove(pane.timer)
            pane.timer = 0
        if pane.id and pane.argv[12] not in ASKS:
            def late():
                pane.timer = 0
                self.tell(pane.wid, pane.n, gone="expired")
                self.withdraw(pane)
                return False
            pane.timer = self.GLib.timeout_add_seconds(SHOWN_S, late)

    def withdraw(self, pane):
        pane.off, (old, pane.id) = False, (pane.id, 0)
        self.expire(pane)
        if old:
            self.bus.call(pane.owner, PATH, NAME, "CloseNotification", self.GLib.Variant("(u)", (old,)), None,
                          self.Gio.DBusCallFlags.NO_AUTO_START, 1000, None, None)

    def signal(self, bus, sender, path, iface, name, params, *_):
        args = params.unpack()
        pane = next((p for p in self.panes.values() if p.id and p.id == args[0] and p.owner == sender), None)
        if pane is None:
            return
        if name == "NotificationClosed":
            pane.id = 0
            self.expire(pane)
            if not pane.busy:
                self.tell(pane.wid, pane.n, gone="closed")
        elif name == "ActionInvoked" and args[1] == "jump" and pane.note.socket:
            self.tell(pane.wid, pane.n, gone="jumped")
            self.withdraw(pane)
            threading.Thread(target=self.kit.follow, args=(pane.note,)).start()    # kitty may answer slowly; the next notice must not wait

    def owner_changed(self, bus, sender, path, iface, name, params, *_):
        for pane in self.panes.values():
            if pane.id and pane.owner == params.unpack()[1]:
                pane.id = 0                                        # the service took its notices with it, and its ids start over
                self.expire(pane)
                if not pane.busy:
                    self.tell(pane.wid, pane.n, gone="closed")


def serve(kit, fd=0):
    channel = socket.socket(fileno=fd)
    try:
        helper = Desk(kit, channel)
    except Exception:                 # no PyGObject, or no session bus
        helper = Plain(kit, channel)
    helper.run()
    return 0
