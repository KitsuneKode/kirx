"""Hands for the hidden Hyprland: real Wayland key and pointer events from xdotool's own words, so a rig does not know which screen it is on.

    hands.py serve SOCKET        the one virtual keyboard and pointer of a run (started by tests/hypr/inside.sh)
    hands.py mousemove 80 300 mousedown 1 sleep .1 mouseup 1       a chain; also key, keydown, keyup, type, click, search,
                                 windowsize, windowmove, windowfocus, getwindowgeometry, getdisplaygeometry, getmouselocation

Coordinates are device pixels of the first output, as on Xvfb. The events enter through zwp_virtual_keyboard_v1 and zwlr_virtual_pointer_v1 of
the compositor named by $WAYLAND_DISPLAY: no uinput, so they cannot reach anything else. It refuses to run outside the sandbox.
With KMX_INPUTS every event is logged as `ns word args` just before it is sent. The wire protocol is spoken here: nothing to build."""
import json
import os
import shlex
import socket
import struct
import subprocess
import sys
import time

KEYMAP = ('xkb_keymap { xkb_keycodes { include "evdev+aliases(qwerty)" }; xkb_types { include "complete" }; '
          'xkb_compat { include "complete" }; xkb_symbols { include "pc+us+inet(evdev)" }; };\0').encode()
ROWS = {2: "1234567890-=", 16: "qwertyuiop[]", 30: "asdfghjkl;'`", 43: "\\zxcvbnm,./"}
SHIFTED = dict(zip("!@#$%^&*()_+{}:\"~|<>?", "1234567890-=[];'`\\,./"))
CODES = {c: first + i for first, row in ROWS.items() for i, c in enumerate(row)} | {" ": 57, "\n": 28, "\t": 15}
NAMES = dict(Escape=1, BackSpace=14, Tab=15, Return=28, space=57, Up=103, Left=105, Right=106, Down=108, Home=102, End=107, Prior=104,
             Next=109, Page_Up=104, Page_Down=109, Insert=110, Delete=111, minus=12, equal=13, bracketleft=26, bracketright=27, semicolon=39,
             apostrophe=40, grave=41, backslash=43, comma=51, period=52, slash=53, F11=87, F12=88) | {f"F{i}": 58 + i for i in range(1, 11)}
MODS = dict(shift=(42, 1), ctrl=(29, 4), alt=(56, 8), super=(125, 64))
BUTTONS = {1: 0x110, 2: 0x112, 3: 0x111}
WORDS = {"mousemove", "mousemove_relative", "mousedown", "mouseup", "click", "key", "keydown", "keyup", "type", "sleep", "search", "windowsize",
         "windowmove", "windowfocus", "windowactivate", "getwindowgeometry", "getdisplaygeometry", "getmouselocation"}


def hypr(*args):
    return subprocess.run(["hyprctl", *args], capture_output=True, text=True, check=True).stdout


class Hands:
    def __init__(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(f'{os.environ["XDG_RUNTIME_DIR"]}/{os.environ["WAYLAND_DISPLAY"]}')
        self.last = 1
        registry = self.new()
        self.send(1, 1, "I", registry)
        names = {}
        for obj, op, data in self.roundtrip():
            if obj == registry and op == 0:
                name, size = struct.unpack_from("II", data)
                names[data[8:8 + size - 1].decode()] = name
        def bind(what, version):
            ident = self.new()
            raw = what.encode() + b"\0"
            self.send(registry, 0, "I", names[what], tail=struct.pack("I", len(raw)) + raw.ljust(-(-len(raw) // 4) * 4, b"\0")
                      + struct.pack("II", version, ident))
            return ident
        seat = bind("wl_seat", 1)
        keyboards, pointers = bind("zwp_virtual_keyboard_manager_v1", 1), bind("zwlr_virtual_pointer_manager_v1", 1)
        self.keyboard, self.pointer = self.new(), self.new()
        self.send(keyboards, 0, "II", seat, self.keyboard)
        self.send(pointers, 0, "II", seat, self.pointer)
        fd = os.memfd_create("keymap")
        os.write(fd, KEYMAP)
        self.send(self.keyboard, 0, "II", 1, len(KEYMAP), fd=fd)
        self.roundtrip()
        self.mods, self.at = 0, (0, 0)
        mon = json.loads(hypr("monitors", "-j"))
        self.scale = float(os.environ["KMX_MODES"].split()[0].rsplit("x", 1)[1])      # hyprctl rounds it to 1.33
        self.scale = 4 / 3 if abs(self.scale - 4 / 3) < .01 else self.scale
        self.size = mon[0]["width"], mon[0]["height"]
        # a position is a share of the whole desktop, all outputs together
        self.extent = [round(max(m[a] + round(m[s] / (self.scale if i == 0 else m["scale"])) for i, m in enumerate(mon)) * self.scale) for a, s in (("x", "width"), ("y", "height"))]
        self.log = open(os.environ["KMX_INPUTS"], "a", buffering=1) if os.environ.get("KMX_INPUTS") else None

    def new(self):
        self.last += 1
        return self.last

    def send(self, obj, op, fmt="", *args, tail=b"", fd=None):
        body = struct.pack(fmt, *args) + tail
        head = struct.pack("IHH", obj, op, 8 + len(body))
        socket.send_fds(self.sock, [head + body], [] if fd is None else [fd])

    def roundtrip(self):
        done = self.new()
        self.send(1, 0, "I", done)
        out, buf = [], b""
        while True:
            buf += self.sock.recv(65536)
            while len(buf) >= 8:
                obj, op, size = struct.unpack_from("IHH", buf)
                if len(buf) < size:
                    break
                data, buf = buf[8:size], buf[size:]
                if obj == 1 and op == 0:
                    raise SystemExit(f"Hyprland refused: {data[12:]}")
                if obj == done:
                    return out
                out.append((obj, op, data))

    def note(self, *what):
        if self.log:
            print(time.monotonic_ns(), *what, file=self.log)

    @staticmethod
    def ms():
        return time.monotonic_ns() // 1000000 & 0xffffffff

    def key(self, code, down):
        self.send(self.keyboard, 1, "III", self.ms(), code, down)

    def hold(self, combo, down):
        *mods, name = combo.split("+") if combo != "+" else ["+"]
        mods = [m.lower() for m in mods]
        if name in SHIFTED or (len(name) == 1 and name.isupper()):
            mods, name = mods + ["shift"], SHIFTED.get(name, name.lower())
        code = NAMES.get(name) or CODES[name]
        if down:
            self.note("key", combo)
            for m in mods:
                self.key(MODS[m][0], 1)
                self.mods |= MODS[m][1]
            self.send(self.keyboard, 2, "IIII", self.mods, 0, 0, 0)
            self.key(code, 1)
        else:
            self.key(code, 0)
            for m in reversed(mods):
                self.key(MODS[m][0], 0)
                self.mods &= ~MODS[m][1]
            self.send(self.keyboard, 2, "IIII", self.mods, 0, 0, 0)

    def move(self, x, y):
        self.at = x, y
        self.note("move", x, y)
        self.send(self.pointer, 1, "IIIII", self.ms(), max(0, x), max(0, y), *self.extent)
        self.send(self.pointer, 4)

    def button(self, n, down):
        self.note("button", n, down)
        if n in (4, 5):      # the wheel: one step per press, as X has it
            if down:
                self.send(self.pointer, 5, "I", 0)
                self.send(self.pointer, 7, "IIii", self.ms(), 0, (15 if n == 5 else -15) * 256, 1 if n == 5 else -1)
                self.send(self.pointer, 4)
            return
        self.send(self.pointer, 2, "III", self.ms(), BUTTONS[n], down)
        self.send(self.pointer, 4)

    def window(self, ident):
        return next(c for c in json.loads(hypr("clients", "-j")) if int(c["address"], 16) == int(ident))

    def place(self, verb, ident, a, b):
        a, b = (round(float(v) / self.scale) for v in (a, b))
        answer = hypr("dispatch", f'hl.dsp.window.{verb}({{ x = {a}, y = {b}, window = "address:{hex(int(ident))}" }})').strip()
        if answer != "ok":
            raise ValueError(answer)

    def run(self, argv):
        out, todo = [], list(argv)

        def options():
            got = {}
            while todo and todo[0].startswith("--"):
                name = todo.pop(0)
                got[name] = todo.pop(0) if name in ("--delay", "--repeat", "--window", "--class", "--name") else True
            return got
        while todo:
            word = todo.pop(0)
            if word not in WORDS:
                raise ValueError(f"no such word here: {word}")
            opt = options()
            gap = float(opt.get("--delay", 12)) / 1000
            if word == "mousemove":
                self.move(int(float(todo.pop(0))), int(float(todo.pop(0))))
            elif word == "mousemove_relative":
                dx, dy = int(todo.pop(0)), int(todo.pop(0))
                self.move(self.at[0] + dx, self.at[1] + dy)
            elif word in ("mousedown", "mouseup"):
                self.button(int(todo.pop(0)), int(word == "mousedown"))
            elif word == "click":
                n = int(todo.pop(0))
                for i in range(int(opt.get("--repeat", 1))):
                    if i:
                        time.sleep(gap)
                    self.button(n, 1)
                    time.sleep(.004)
                    self.button(n, 0)
            elif word == "sleep":
                time.sleep(float(todo.pop(0)))
            elif word in ("key", "keydown", "keyup"):
                while todo and todo[0] not in WORDS:
                    combo = todo.pop(0)
                    if word != "keyup":
                        self.hold(combo, 1)
                    if word == "key":
                        time.sleep(gap / 2)
                    if word != "keydown":
                        self.hold(combo, 0)
                    if word == "key":
                        time.sleep(gap / 2)
            elif word == "type":
                for c in todo.pop(0):
                    c = {"\n": "Return", "\t": "Tab", " ": "space"}.get(c, c)
                    self.hold(c, 1)
                    time.sleep(min(gap / 2, .02))
                    self.hold(c, 0)
                    time.sleep(max(gap - .02, gap / 2))
            elif word == "search":
                found = [c for c in json.loads(hypr("clients", "-j")) if opt.get("--class", "") in c["class"] and opt.get("--name", "") in c["title"]]
                out += [str(int(c["address"], 16)) for c in found]
            elif word in ("windowsize", "windowmove"):
                ident, a, b = (todo.pop(0) for _ in range(3))
                corner = [v * self.scale for v in self.window(ident)["at"]]
                self.place("resize" if word == "windowsize" else "move", ident, a, b)
                if word == "windowsize":      # Hyprland grows a window around its middle, X from its corner
                    self.place("move", ident, *corner)
            elif word in ("windowfocus", "windowactivate"):
                hypr("dispatch", f'hl.dsp.focus({{ window = "address:{hex(int(todo.pop(0)))}" }})')
            elif word == "getwindowgeometry":
                c = self.window(todo.pop(0))
                w, h = (round(v * self.scale) for v in c["size"])
                x, y = (round(v * self.scale) for v in c["at"])
                out += [f"Window {int(c['address'], 16)}", f"  Position: {x},{y} (screen: 0)", f"  Geometry: {w}x{h}"]
            elif word == "getdisplaygeometry":
                out.append("%d %d" % self.size)
            elif word == "getmouselocation":
                out.append("x:%d y:%d screen:0 window:0" % self.at)
        return "\n".join(out)


def serve(path):
    hands = Hands()
    door = socket.socket(socket.AF_UNIX)
    door.bind(path)
    door.listen()
    while True:
        conn, _ = door.accept()
        with conn:
            try:
                reply = ["0", hands.run(shlex.split(conn.recv(65536).decode()))]
            except Exception as e:      # a rig's mistake is the rig's to read; the hands stay
                reply = ["1", f"{type(e).__name__}: {e}"]
            conn.sendall("\n".join(reply).encode())


def main():
    if os.environ.get("KMX_INSIDE") != "1":
        raise SystemExit("hands.py moves only the hidden Hyprland's keyboard and pointer (tests/hyprland.sh)")
    if sys.argv[1] == "serve":
        return serve(sys.argv[2])
    conn = socket.socket(socket.AF_UNIX)
    conn.connect(os.environ["KMX_HANDS"])
    conn.sendall(shlex.join(sys.argv[1:]).encode())
    conn.shutdown(socket.SHUT_WR)
    status, _, text = b"".join(iter(lambda: conn.recv(65536), b"")).decode().partition("\n")
    if text:
        print(text, file=sys.stderr if status == "1" else sys.stdout)
    return int(status)


if __name__ == "__main__":
    sys.exit(main())
