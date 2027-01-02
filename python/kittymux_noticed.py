"""The notice helper (`bin/mux-notify --serve`): one process shows every desktop notice of one kitty.

kitty's side is kittymux_notices. Packets arrive on stdin, a SOCK_SEQPACKET socket: {"n", "show": argv} and {"clear": window id}. Every
`show` is answered by {"w", "n", "shown": true}, or false and why: only an accepted notice is logged as "sent". A notice that goes away by
itself is answered by {"w", "n", "gone": how}. EOF (kitty died, or nothing is shown) withdraws what is left and ends the process.

With PyGObject the helper speaks D-Bus: it replaces and withdraws notices, and lets D-Bus start the service. Without it, or without a
service it can reach, `notify-send` shows a notice whose life the desktop controls.
"""
import json
import signal
import socket
import subprocess
import threading

NAME, PATH = "org.freedesktop.Notifications", "/org/freedesktop/Notifications"
START_S = 10          # for the service to answer, its start by D-Bus included
SHOWN_S = 30          # a notice that asks nothing of you is withdrawn this long after its latest replacement
LATE = "the notification service did not answer in time"


class Plain:
    """notify-send, one waiting process per pane. SIGINT ends it, and since libnotify 0.8 also takes its notice back.

    `asked` names the notice a pane may have. A worker for any other one ends: clear() stops those it can see, and a worker that
    started meanwhile checks `asked` after it registered."""

    def __init__(self, kit, channel):
        self.kit, self.channel, self.procs, self.asked = kit, channel, {}, {}        # procs: {n: (window id, process)}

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
        self.clear(argv[2])
        self.asked[argv[2]] = n
        threading.Thread(target=self.wait, args=(n, argv), daemon=True).start()

    def wait(self, n, argv):
        wid, note = argv[2], self.kit.parse(argv)
        if note is None:
            return self.tell(wid, n, shown=False, why="bad arguments")
        why = "no notification service, and notify-send is not installed"
        for action in (True, False) if note.socket else (False,):    # an old libnotify knows neither --action nor --print-id
            try:
                proc = subprocess.Popen(self.kit.command(note, action, *(["--print-id"] if action else [])),
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            except OSError:
                break
            self.procs[n] = wid, proc
            if self.asked.get(wid) != n:
                proc.send_signal(signal.SIGINT)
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
                self.procs.pop(n, None)
                self.tell(wid, n, gone="jumped" if answer == "jump" else "closed")
                if answer == "jump":
                    self.kit.follow(note)
                return
            if proc.wait() < 0:
                why = LATE
                break
            why = "notify-send failed"
        self.procs.pop(n, None)
        self.tell(wid, n, shown=False, why=why)

    def clear(self, wid=None):
        """This pane's workers, or all."""
        self.asked.pop(wid, None)
        for owner, proc in list(self.procs.values()):
            if wid in (None, owner):
                proc.send_signal(signal.SIGINT)

    def run(self):
        for packet in self.packets():
            if packet is None:
                break
            if "show" in packet:
                self.show(packet["n"], packet["show"])
            else:
                self.clear(packet["clear"])
        self.clear()


class Pane:
    """One pane's notice, kept while it is up (`id`) or a call to the service is in flight (`busy`). One call at a time: what comes
    meanwhile waits in `want`, the newest (n, argv) not yet handed over, or `off`, withdraw it. Desk.pump alone acts on these."""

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
        self.clear()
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
        shown = [p for p in self.panes.values() if not (p.want or p.off)]
        done = self.read(*(p.note for p in shown))
        for pane in shown:
            if pane.note in done:
                pane.off = True
                self.tell(pane.wid, pane.n, gone="answered")
                self.pump(pane)

    def pump(self, pane):
        """The pane's next step, after every change. Only here does a deadline start, a worker stop and an entry go."""
        if pane.busy:
            return                                                  # the reply comes back here
        if pane.timer:
            self.GLib.source_remove(pane.timer)
            pane.timer = 0
        if pane.want or pane.off:
            self.clear(pane.wid)                                    # a notify-send of this pane
        if pane.want:
            (pane.n, pane.argv), pane.want, pane.off = pane.want, None, False
            pane.note = self.kit.parse(pane.argv)
            if pane.note and not self.read(pane.note):
                return self.notify(pane)
            self.tell(pane.wid, pane.n, shown=False, why="it was answered first" if pane.note else "bad arguments")
            pane.off = True
        if pane.off and pane.id:
            self.bus.call(pane.owner, PATH, NAME, "CloseNotification", self.GLib.Variant("(u)", (pane.id,)), None,
                          self.Gio.DBusCallFlags.NO_AUTO_START, 1000, None, None)
            pane.id = 0
        if not pane.id:
            self.panes.pop(pane.wid, None)
        elif pane.note.expire:                                      # it asks nothing of you
            pane.timer = self.GLib.timeout_add_seconds(SHOWN_S, self.end, pane, "expired")

    def end(self, pane, how):
        """The notice on screen is over, unless a newer one is on its way to take its place."""
        if not pane.busy:
            self.tell(pane.wid, pane.n, gone=how)
            pane.off = True
            self.pump(pane)
        return False

    def notify(self, pane):
        note, V = pane.note, self.GLib.Variant
        hints = {"category": V("s", note.category), "urgency": V("y", ("low", "normal", "critical").index(note.urgency)),
                 "x-kittymux-pid": V("s", note.pid), "x-kittymux-window": V("s", note.window)}
        for hint in note.hints:
            _, key, value = hint.split(":")
            hints[key] = V("s", value)
        body = V("(susssasa{sv}i)", ("kittymux", pane.id, self.kit.safe_icon(note.icon), note.title, note.body,
                                     ["jump", "Jump to it"] if note.socket else [], hints, note.expire))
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
        elif why != "none":
            self.tell(pane.wid, pane.n, shown=False, why=why)
            pane.off = True                                       # what it was to replace is old news
        elif not (pane.want or pane.off):
            self.show(pane.n, pane.argv)
        self.pump(pane)
        self.rest()

    def signal(self, bus, sender, path, iface, name, params, *_):
        args = params.unpack()
        pane = next((p for p in self.panes.values() if p.id and p.id == args[0] and p.owner == sender), None)
        if pane is None:
            return
        if name == "NotificationClosed":
            pane.id = 0
            self.end(pane, "closed")
        elif name == "ActionInvoked" and args[1] == "jump" and pane.note.socket:
            threading.Thread(target=self.kit.follow, args=(pane.note,)).start()    # kitty may answer slowly; the next notice must not wait
            self.end(pane, "jumped")

    def owner_changed(self, bus, sender, path, iface, name, params, *_):
        for pane in list(self.panes.values()):
            if pane.id and pane.owner == params.unpack()[1]:
                pane.id = 0                                        # the service took its notices with it, and its ids start over
                self.end(pane, "closed")


def serve(kit, fd=0):
    signal.signal(signal.SIGINT, signal.SIG_DFL)          # also if kitty ignores it: a notify-send inherits this
    channel = socket.socket(fileno=fd)
    try:
        helper = Desk(kit, channel)
    except Exception:                 # no PyGObject, or no session bus
        helper = Plain(kit, channel)
    helper.run()
    return 0
