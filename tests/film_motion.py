"""The film of what moves (film_motion.sh): real pictures of a private kitty at the times it drew them, and a pointer drawn on top.

Without more than "writer" this is the program in each pane. From look.sh it plays the moments and keeps each one's pictures (cards_capture.c).
"compose OUT.mp4 FOLDER..." puts them together: 60 pictures a second, each the last one kitty had drawn by then. Every moment runs at real
speed, then the part that matters once at a quarter of it."""
import base64
import ctypes as ct
import json
import os
from pathlib import Path
import re
import signal
import struct
import subprocess
import sys
import time

W, H, CAPTION, FPS, SLOW = 1600, 1000, 64, 60, 4
TEXT = {                                                     # made up, like the projects. [1] bold, [90] quiet, [3x] a colour, [0] plain
    "Review changes": """[90]Pricing page, 3 files changed

[1]Plans.tsx
[31]- const yearly = plan.price * 12
[32]+ const yearly = plan.price * 10

[1]Card.tsx
[32]+ <Badge>Save two months</Badge>

The yearly price now matches the offer.""",
    "Write tests": """[90]Running the checkout tests

[32]ok[0]  adds an item to the cart
[32]ok[0]  keeps the cart after a reload
[32]ok[0]  applies a discount once
[32]ok[0]  shows tax before paying""",
    "Build docs": """[90]Guide for the public API

Getting started
Sign in with a key
Your first request

[34]https://docs.example.com""",
    "Dev server": """[32]ready[0] in 312 ms

Local  [34]http://localhost:4321

[90]10:42  GET  /pricing      200
[90]10:42  GET  /api/plans    200
[90]10:43  GET  /checkout     200""",
}


def says(what, agent, words):
    return f"\033]7501;state={what}:app={agent}:msg={base64.b64encode(words.encode()).decode().rstrip('=')}\033\\"


def program():
    """What runs in a pane. As a full screen program does, it draws itself again when its size changes."""
    agent, what, title, words, *_ = os.environ["KMX_PANE"].splitlines() + [""] * 4

    def draw(*_):
        text = "".join("\r\n  " + re.sub(r"\[(\d+)\]", "\033[\\1m", line) + "\033[0m" for line in TEXT.get(title, "").splitlines())
        os.write(1, f"\033[?1049h\033[?25l\033[H\033[J{text}".encode())

    signal.signal(signal.SIGWINCH, draw)
    draw()
    if agent not in ("bash", "sh") and title not in ("Review changes", "Build docs"):
        os.write(1, says(what, agent, words).encode())
    while True:
        signal.pause()


if sys.argv[1:] == ["writer"]:               # under the agent's own name: a report from before it started would be a dead one's
    name = os.environ["KMX_PANE"].splitlines()[0]
    os.execv(sys.executable, [{"bash": "node", "sh": "node"}.get(name, name), __file__, "program"])
if sys.argv[1:] == ["program"]:
    program()


# ── the moments ───────────────────────────────────────────────────────────────
class Pointer:
    """The private display's mouse. Keeps where it was and when, for the film."""

    def __init__(self):
        self.x11, self.test = ct.CDLL("libX11.so.6"), ct.CDLL("libXtst.so.6")
        self.x11.XOpenDisplay.restype = ct.c_void_p
        self.display = ct.c_void_p(self.x11.XOpenDisplay(None))
        self.at, self.down, self.log = (W // 2, 500), 0, []

    def _done(self):
        self.x11.XFlush(self.display)
        self.log.append((time.monotonic(), *self.at, self.down))

    def put(self, x, y):
        self.at = round(x), round(y)
        self.test.XTestFakeMotionEvent(self.display, -1, *self.at, 0)
        self._done()

    def go(self, x, y, lasts=.35):
        """As a hand moves: slow, fast, slow."""
        (x0, y0), start = self.at, time.monotonic()
        while (t := (time.monotonic() - start) / lasts) < 1:
            k = t * t * (3 - 2 * t)
            self.put(x0 + (x - x0) * k, y0 + (y - y0) * k)
            time.sleep(.007)
        self.put(x, y)

    def press(self, button=1):
        self.down = button
        self.test.XTestFakeButtonEvent(self.display, button, 1, 0)
        self._done()

    def release(self, button=1):
        self.down = 0
        self.test.XTestFakeButtonEvent(self.display, button, 0, 0)
        self._done()

    def click(self, button=1, times=1):
        for i in range(times):
            time.sleep(.05 if i else 0)
            self.press(button)
            time.sleep(.035)
            self.release(button)


def play(sock, folder, theme, *_):
    here = Path(__file__).parent
    out, frames = Path(folder), Path(os.environ["KMX_ABOVE_FRAMES"])
    record, p, takes = out / "record-frames", Pointer(), []
    only = os.environ.get("FILM_ONLY", "").split() or (["menu", "ask", "finish"] if theme == "light" else None)

    def rc(*args):
        return subprocess.check_output(["kitty", "@", "--to", sock, *map(str, args)], text=True).strip()

    def probe(*args):
        return rc("kitten", here / "motion_probe.py", *args)

    def state():
        return json.loads(probe("state"))

    def cards():
        got = json.loads(rc("kitten", here / "probe_card_geometry.py"))[0]
        return [(int(wid), c[0], c[1]) for wid, c in sorted(got["cards"].items(), key=lambda kv: kv[1][0])]

    def middle(box):
        return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2

    def pane(n):
        return cards()[n]

    def rest():
        for _ in range(200):
            if state()["timer"] is None:
                return time.sleep(.3)
            time.sleep(.05)
        raise SystemExit("FAIL: it never comes to rest")

    def tell(title, what, agent, words):
        window = next(w for t in json.loads(rc("ls"))[0]["tabs"] for w in t["windows"] if w["title"].endswith(title))
        with open(os.readlink(f"/proc/{window['pid']}/fd/0"), "w") as tty:
            tty.write(says(what, agent, words))

    def take(name, caption, act, before=.05, after=.25, lead=None, watch=None):
        """`act` yields at each moment that is worth a slower look. `watch`: a part of the window, and it starts when that changes."""
        if only and name not in only:
            return
        rest()
        frames.unlink(missing_ok=True), frames.touch()      # never emptied: kitty may be halfway through a frame
        record.touch()
        probe("repaint")
        time.sleep(.15)
        start, p.log[:] = time.monotonic(), p.log[-1:]
        marks = [time.monotonic() for _ in act()]
        end = time.monotonic()
        record.unlink()
        frames.rename(out / f"{len(takes)}-{name}.frames")
        takes.append(dict(name=name, caption=caption, theme=theme, start=start, end=end, marks=marks, before=before, after=after, lead=lead, watch=watch, pointer=list(p.log)))
        print(f"  {theme} {name}: {end - start:.1f} s", flush=True)

    def panes():
        time.sleep(.15)
        for n in 3, 1:
            p.go(*middle(pane(n)[1]))
            yield
            p.click()
            time.sleep(.35)

    def menu():
        row = state()["rows"][2]
        p.go(150, (row[1] + row[2]) / 2, .4)
        time.sleep(.1)
        yield
        p.click(3)
        time.sleep(.8)

    def rows():
        places = [(160 + 6 * i, (r[1] + r[2]) / 2) for i, r in enumerate(state()["rows"][1:7])]
        p.go(*places[0], .3)
        for i, place in enumerate(places[1:]):
            if i == 2:
                yield
            p.go(*place, .13)
            time.sleep(.06 if i != 2 else .12)
        time.sleep(.1)
        p.go(state()["right"] + 200, places[-1][1] + 60, .3)
        time.sleep(.15)

    def drag():
        order = cards()
        (l, t, r, b), far = order[-1][1], order[1][1]
        x, y = middle(order[0][2])
        p.go(x - 40, y, .35)
        p.press()
        time.sleep(.05)
        p.go(r - 60, (t + b) / 2, .5)
        time.sleep(.25)
        yield
        p.go((far[0] + far[2]) / 2, far[3] - 50, .3)
        time.sleep(.3)
        yield
        p.release()
        time.sleep(.55)

    def zoom():
        for _ in range(2):
            now = state()
            p.go(*middle(next(c for c in cards() if c[0] == now["active"])[2]), .3)
            yield
            p.click(times=2)
            time.sleep(.55)

    def fold():
        for _ in range(2):
            p.go(*map(int, probe("act", "collapse").split()), .35)
            yield
            p.click()
            time.sleep(.6)

    def ask():
        yield
        tell("Deploy", "blocked:kind=question", "codex", "Ship it to staging?")
        time.sleep(1.3)

    def finish():
        yield
        tell("Write tests", "done", "codex", "All tests pass")
        time.sleep(3)

    rc("goto-layout", "splits")
    time.sleep(.4)
    for n in 0, 2:                                   # four columns to two by two
        rc("focus-window", "--match", f"id:{cards()[n][0]}")
        rc("action", "layout_action", "rotate")
        time.sleep(.4)
    p.put(*middle(pane(0)[1]))
    p.click()
    time.sleep(.4)
    take("panes", "Click a pane", panes)
    take("menu", "Open a tab's menu", menu, before=.06, after=.24, watch=(335, 300, 385, 420))
    subprocess.run(["xdotool", "key", "Escape"], check=True)
    time.sleep(.5)
    p.put(700, 700)
    take("rows", "Move over the tabs", rows, before=.02, after=.3)
    take("drag", "Drag a pane to a new place", drag, before=.02, after=.36)
    take("zoom", "Zoom a pane, and back", zoom, before=.02, after=.36)
    take("fold", "Make the sidebar narrow, and wide", fold, before=.02, after=.33)
    p.put(760, 620)
    take("ask", "An agent asks you something", ask, lead=.45, watch=(0, 0, 300, 900))
    take("finish", "An agent finishes", finish, lead=.45, watch=(0, 0, 300, 900))
    (out / "takes.json").write_text(json.dumps(takes))


# ── the film ──────────────────────────────────────────────────────────────────
def compose(target, *folders):
    from bisect import bisect_right
    from PIL import Image, ImageChops, ImageDraw, ImageFont
    names = sorted(Path.home().glob(".local/share/fonts/Inter/static/Inter_18pt-Medium.ttf")) + [Path("/usr/share/fonts/TTF/DejaVuSans.ttf")]
    font = ImageFont.truetype(str(next(n for n in names if n.exists())), 20)
    big = Image.new("RGBA", (26 * 8, 34 * 8))
    outline = [(2, 2), (2, 25), (8, 19.5), (12.2, 29), (16, 27.3), (11.8, 18), (20, 17.6)]
    ImageDraw.Draw(big).polygon([(8 * a, 8 * b) for a, b in outline], fill=(15, 15, 18), outline=(255, 255, 255), width=14)
    arrow = big.resize((26, 34), Image.LANCZOS)
    film = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264",
                             "-preset", "medium", "-crf", "15", "-pix_fmt", "yuv420p", "-movflags", "+faststart", target], stdin=subprocess.PIPE)
    total, rates = 0, []
    for folder in map(Path, folders):
        for n, take in enumerate(json.loads((folder / "takes.json").read_text())):
            data = (folder / f"{n}-{take['name']}.frames").read_bytes()
            stamps, offsets, at = [], [], 0
            while at < len(data):
                stamp, h, w = struct.unpack_from("dii", data, at)
                assert (w, h) == (W, H - CAPTION), (w, h)
                stamps.append(stamp)
                offsets.append(at + 16)
                at += 16 + w * h * 4

            def part(k):
                return Image.frombuffer("RGBA", (W, H - CAPTION), memoryview(data)[offsets[k]:offsets[k] + W * (H - CAPTION) * 4], "raw", "RGBA", 0, -1).crop(take["watch"]).convert("RGB")

            first = take["marks"]
            if take["watch"]:
                k = max(0, bisect_right(stamps, first[0]) - 1)
                was = part(k)
                k = next((k for k in range(k + 1, len(stamps)) if ImageChops.difference(part(k), was).getbbox()), None)
                if k is None:
                    raise SystemExit(f"FAIL: {take['name']}: nothing came up")
                first = [stamps[k]]
            start, end = take["start"], take["end"]
            if take["lead"]:
                start, end = first[0] - take["lead"], first[0] + .8
                first = [m + take["before"] for m in first]
            base = [f - take["before"] for f in first]
            parts = [(start, end, 1)] + [(b, b + take["before"] + take["after"], SLOW) for b in base]
            gaps = [b - a for m in base for a, b in zip(stamps, stamps[1:]) if m < a < m + take["after"] and b - a < .1]
            rates.append((take["theme"], take["name"], round(1 / (sum(gaps) / len(gaps))) if gaps else 0))
            dark, moves = take["theme"] == "dark", [e[0] for e in take["pointer"]]
            ground, ink, quiet = ((7, 9, 13), (220, 224, 229), (125, 133, 142)) if dark else ((234, 236, 239), (31, 35, 40), (101, 109, 118))
            for begin, until, slow in parts:
                frame = Image.new("RGB", (W, H), ground)
                draw, words = ImageDraw.Draw(frame), take["caption"] + ("" if slow == 1 else "   1/4 speed")
                left = (W - draw.textlength(words, font)) / 2
                draw.text((left, H - CAPTION / 2), take["caption"], ink, font, anchor="lm")
                draw.text((left + draw.textlength(words, font), H - CAPTION / 2), "" if slow == 1 else "1/4 speed", quiet, font, anchor="rm")
                last, picture = None, None
                for i in range(round((until - begin) * slow * FPS)):
                    t = begin + i / FPS / slow
                    shown = max(0, bisect_right(stamps, t) - 1)
                    if shown != last:
                        last, picture = shown, Image.frombuffer("RGBA", (W, H - CAPTION), memoryview(data)[offsets[shown]:offsets[shown] + W * (H - CAPTION) * 4], "raw", "RGBA", 0, -1).convert("RGB")
                    frame.paste(picture, (0, 0))
                    _, x, y, _ = take["pointer"][max(0, bisect_right(moves, t) - 1)]
                    frame.paste(arrow, (x - 2, y - 2), arrow)
                    frame.paste(ground, (0, H - CAPTION, 1, H - CAPTION + 1))
                    film.stdin.write(frame.tobytes())
                    total += 1
    film.stdin.close()
    if film.wait():
        raise SystemExit("FAIL: ffmpeg")
    print(f"{target}: {total / FPS:.1f} s. Pictures a second that kitty drew while something moved: " + ", ".join(f"{t} {n} {r}" for t, n, r in rates))


if __name__ == "__main__":
    compose(*sys.argv[2:]) if sys.argv[1] == "compose" else play(*sys.argv[1:])
