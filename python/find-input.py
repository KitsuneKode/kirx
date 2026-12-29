"""Keys to the owning kitten result processor. No remote control or query in argv."""
import base64
import json

from kittens.tui.handler import Handler, result_handler
from kittens.tui.loop import Loop
from kitty.key_encoding import EventType


class Keys(Handler):
    def send(self, key, text=""):
        data = base64.b85encode(json.dumps([key, text], ensure_ascii=False).encode())
        self.write(b"\x1bP@kitty-kitten-result|" + data + b"\x1b\\")

    def initialize(self):
        self.write("\x1b]2;kirX-Find\x07\x1b[?25l")
        self.send("open")

    def on_resize(self, new_size):
        self.send("resize")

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
