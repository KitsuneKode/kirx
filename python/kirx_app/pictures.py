"""Track Kitty graphics placements on a private Rex output stream, never pixel data."""
import base64
import re
import select

import kittymux_rexattach as rex

# Only an adjacent absolute cursor move gives a reliable origin without
# emulating the terminal. Count other placements without guessing coordinates.
EVENT = re.compile(rb"(?:\x1b\[(\d{1,5});(\d{1,5})H)?\x1b_G([\w=,.-]{0,512})[;\x1b]|"
                   rb"\x1b(?:c|\[(?:2J|\?1049[hl]))")


class Pictures:
    def __init__(self):
        self.active = {}
        self.tail = b""
        self.ws = None
        self.lost = False

    def connect(self, term):
        res = term.ctrl.call("data.connect", {**term.target, "data_ref_id": "terminal",
                                              "subprotocol": rex.TERMINAL})
        ticket = base64.urlsafe_b64decode(res["ticket"] + "==")
        endpoint = rex.Endpoint(path=term.ctrl.ws.sock.getpeername())
        self.ws, welcome = rex.open_data(endpoint, b"\x01" + ticket)
        self.stream = rex.TerminalStream(welcome.nonce)

    def drain(self):
        if not self.ws:
            return
        try:
            for _ in range(128):
                message = self.ws.message()
                if message:
                    self.feed(self.stream.feed(message[1])[0])
                elif select.select([self.ws.sock], [], [], 0)[0]:
                    self.ws.read()
                else:
                    break
        except (OSError, rex.ProtocolError):
            self.close()
            self.active.clear()
            self.lost = True

    def close(self):
        if self.ws:
            self.ws.close()
            self.ws = None

    def feed(self, chunk):
        data = self.tail + chunk
        end = 0
        for match in EVENT.finditer(data):
            end = match.end()
            row, col, header = match.groups()
            if header is None:
                self.active.clear()
                continue
            opts = dict(re.findall(rb"(\w)=([\w-]+)", header))
            image, placement = opts.get(b"i"), opts.get(b"p")
            if opts.get(b"a") == b"d":
                op = opts.get(b"d", b"a").lower()
                if op == b"a":
                    self.active.clear()
                elif op == b"i":
                    self.active = {k: v for k, v in self.active.items()
                                   if k[0] != image or (placement and k[1] != placement)}
            elif opts.get(b"a") in (b"T", b"p") and opts.get(b"U") != b"1":
                box = None
                w, h = opts.get(b"c", b""), opts.get(b"r", b"")
                if row and w.isdigit() and h.isdigit() and max(len(w), len(h)) <= 5:
                    if int(w) and int(h):
                        box = [max(1, int(col)), max(1, int(row)), int(w), int(h)]
                if len(self.active) < 128:
                    self.active[image, placement] = box
        # A header or its absolute move may straddle a WebSocket frame.
        suffix = data[max(end, len(data)-550):]
        self.tail = suffix[suffix.find(b"\x1b"):] if b"\x1b" in suffix else b""

    def info(self):
        self.drain()
        if self.lost:
            return {"pictures": None}
        boxes = [b for b in self.active.values() if b]
        return dict(pictures=len(self.active), placements=boxes) if self.active else {}
