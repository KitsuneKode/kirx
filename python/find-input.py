"""Keys to the owning kitten result processor. No remote control or query in argv."""
import base64
import json
import re

from kittens.tui.handler import Handler, result_handler
from kittens.tui.loop import Loop
from kitty.key_encoding import EventType


class Keys(Handler):
    pending = 0

    def send(self, key, text=""):
        data = base64.b85encode(json.dumps([key, text], ensure_ascii=False).encode())
        # One synchronized update per burst. Do not show an old picture over
        # newer text if the user types again before the first frame comes back.
        if not self.pending:
            self.write("\x1b[?2026h")
        self.pending += 1
        self.write(b"\x1bP@kitty-kitten-result|" + data + b"\x1b\\")

    def initialize(self):
        self.write("\x1b[?25l")
        self.send("open")

    def on_resize(self, new_size):
        self.screen_size = new_size
        self.send("resize")

    def on_kitty_cmd_response(self, response):
        """Only emit a directly supplied PNG. N=1 keeps it in memory on kitty ≥ 0.49.1."""
        if "scope" in response:
            self.send("scope", response["scope"])
            return
        if not self.pending:
            return
        self.pending -= 1
        if self.pending and response.get("edit"):
            return
        if response.get("cells"):
            if not self.pending:
                self.write("\x1b[?2026l")
            return
        png = response.get("png", "")
        if not isinstance(png, str) or not re.fullmatch("[A-Za-z0-9+/]+={0,2}", png):
            return
        size = self.screen_size
        if not all(type(response.get(k)) is int and response[k] >= 0 for k in ("x", "y")):
            return
        x, dx = divmod(response["x"], size.cell_width)
        y, dy = divmod(response["y"], size.cell_height)
        layer = 2 if response.get("edit") else 1
        head = f"a=T,N=1,f=100,C=1,i={layer},p=1,z={layer},X={dx},Y={dy},q=2"
        out = [f"\x1b7\x1b[{y+1};{x+1}H"]
        if layer == 1:
            out.append("\x1b_Ga=d,d=A,q=2;\x1b\\")
        for offset in range(0, len(png), 4096):
            chunk = png[offset:offset+4096]
            out.append(f"\x1b_G{head},m={int(offset+4096<len(png))};{chunk}\x1b\\")
            head = "q=2"
        self.write("".join(out) + "\x1b8" + ("" if self.pending else "\x1b[?2026l"))

    def on_text(self, text, in_bracketed_paste=False):
        if text:
            self.send("type", text[:128])

    def on_key_event(self, event, in_bracketed_paste=False):
        if event.type == EventType.RELEASE:
            return
        key = event.key.lower()
        if key == "escape" or event.matches("ctrl+c"):
            self.quit_loop()
        elif event.matches("ctrl+u"):
            self.send("clear")
        elif key in ("tab", "enter", "up", "down", "left", "right", "backspace"):
            self.send(("shift+" if event.mods & 1 else "") + key)
        elif event.text:
            self.on_text(event.text)


def main(args):
    Loop().loop(Keys())


@result_handler()
def handle_result(args, answer, target_window_id, boss):
    pass
