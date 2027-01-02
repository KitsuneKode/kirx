"""What moves that nobody asked to move. Runs in look.sh's private kitty (KMX_SHIFT=1) and keeps every picture that reaches the screen.

For each step it prints how many pictures it took, those that are neither the one before nor the one after (something was drawn in a
place where it did not stay), and every row, header button and pane that is in another place afterwards. The pictures are in OUT.
KMX_SHIFT="tab project state" picks the steps.
"""
import base64
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import time

from PIL import Image, ImageChops

sock, dest, world, xid, frames = sys.argv[1:]
out, world, frames = Path(dest), Path(world), Path(frames)
record, here = out / "record-frames", Path(__file__).resolve().parent
only = [w for w in os.environ["KMX_SHIFT"].split() if w != "1"]
report = []


def run(*args) -> str:
    return subprocess.check_output(list(map(str, args)), text=True).strip()


def kitty(*args) -> str:
    return run("kitty", "@", "--to", sock, *args)


def x(*args) -> None:
    run("xdotool", *args)


def key(chord) -> None:
    x("key", "--clearmodifiers", chord)


def where() -> dict:
    return json.loads(kitty("kitten", here / "probe_shift.py", "where"))


def say(window: int, text: str) -> None:
    kitty("kitten", here / "probe_shift.py", "say", window, text.encode().hex())


def state(window: int, name: str, message: str = "", app: str = "claude") -> None:
    msg = base64.b64encode(message.encode()).decode().rstrip("=")
    say(window, f"\x1b]7501;state={name}:app={app}:msg={msg}\x1b\\")


def title(window: int, text: str) -> None:
    say(window, f"\x1b]2;{text}\x1b\\")


def pictures():
    with frames.open("rb") as f:
        while len(header := f.read(16)) == 16:
            stamp, h, w = struct.unpack("dii", header)
            data = f.read(w * h * 4)
            if len(data) == w * h * 4:
                yield stamp, Image.frombytes("RGBA", (w, h), data, "raw", "RGBA", 0, -1).convert("RGB")


def box(a, b):
    if a.size != b.size:
        return (0, 0, *b.size)
    return ImageChops.difference(a, b).point(lambda v: 255 if v > 2 else 0).getbbox()


def moved(a: dict, b: dict) -> list[str]:
    """Everything that is there before and after but not in the same place."""
    said = []
    for kind in ("rows", "headers", "cells"):
        for name, old in a[kind].items():
            new = b[kind].get(name)
            if new is None or new == old:
                continue
            if kind == "headers":
                (ra, da, ca), (rb, db, cb) = old, new
                if ra != rb:
                    said.append(f"{name} {ra} to {rb}")
                elif da != db:
                    said.append(f"{name} text ends {da[2]} to {db[2]}")
                elif ca != cb:
                    said.append(f"{name} buttons {len(ca)} to {len(cb)}")
            else:
                by = [n - o for o, n in zip(old, new)]
                said.append(f"{name} by {by}")
    return said


def step(group: str, name: str, act, wait: float = 0.9) -> None:
    if only and group not in only:
        act()
        time.sleep(0.5)
        return
    before = where()
    frames.unlink(missing_ok=True), frames.touch()
    record.touch()
    kitty("kitten", here / "probe_shift.py", "paint")
    until = time.monotonic() + 15
    while not frames.stat().st_size and time.monotonic() < until:   # one picture of what was there
        time.sleep(0.05)
    time.sleep(0.4)
    start = time.monotonic()
    act()
    time.sleep(wait)
    size, until = -1, time.monotonic() + 20                       # a slow machine: until no new picture comes for a while
    while time.monotonic() < until and frames.stat().st_size != size:
        size = frames.stat().st_size
        time.sleep(0.6)
    record.unlink()
    time.sleep(0.15)
    after = where()
    seen = []
    for stamp, image in pictures():
        if not seen or box(seen[-1][1], image):
            seen.append((stamp, image))
    if not seen:
        print(f"{group}/{name}: no picture", flush=True)
        return
    old = [i for s, i in seen if s < start]
    old = old[-1] if old else seen[0][1]
    new = [(s, i) for s, i in seen if s >= start]
    last = new[-1][1] if new else old
    odd = [(s, i) for s, i in new[:-1] if box(old, i) and box(last, i)]
    slug = f"{group}-{name}".replace(" ", "-")
    for n, image in enumerate([old, *(i for _, i in odd[:6]), last]):
        image.save(out / f"{slug}-{n}{'-last' if n and image is last else ''}.png")
    ms = round((new[-1][0] - start) * 1000) if new else 0
    row = {"step": f"{group}/{name}", "pictures": len(new), "between": len(odd), "ms": ms, "changed": box(old, last), "moved": moved(before, after),
           "odd": [(round((s - start) * 1000), box(old, i), box(last, i)) for s, i in odd[:6]]}
    report.append(row)
    print(json.dumps(row), flush=True)


def windows() -> dict:
    return {t["id"]: [w["id"] for w in t["windows"]] for t in json.loads(kitty("ls"))[0]["tabs"]}


def tab(folder: str, *more: str) -> int:
    (world / folder).mkdir(parents=True, exist_ok=True)
    return int(kitty("launch", "--type=tab", "--keep-focus", f"--cwd={world / folder}", *(more or ("sleep", "86400"))))


W, H = (int(line.split("=")[1]) for line in run("xdotool", "getwindowgeometry", "--shell", xid).splitlines() if line[:5] in ("WIDTH", "HEIGH"))
scale = int(os.environ.get("KMX_DPI", 96)) / 96
x("mousemove", W - 20, H - 20)
first = next(iter(windows().values()))[0]
api, infra = tab("api", "bash", "-c", "exec -a claude sleep 86400"), tab("infra")   # only a known agent's state is read
time.sleep(1.5)
tabs = set(windows())
step("tab", "new", lambda: key("ctrl+shift+t"))
until = time.monotonic() + 15                                     # by its id: "the active tab" is the first one until the new one is there
while not (made := set(windows()) - tabs) and time.monotonic() < until:
    time.sleep(0.1)
step("tab", "closed", lambda: kitty("close-tab", "--match", f"id:{made.pop()}"))
step("toggle", "to rail", lambda: kitty("kitten", here / "probe_shift.py", "toggle"), 1.5)
step("toggle", "to full", lambda: kitty("kitten", here / "probe_shift.py", "toggle"), 1.5)

step("state", "working", lambda: state(api, "working", "Reading"))
step("state", "title", lambda: title(api, "Write the migration tests for every table in the schema"))
step("state", "waiting", lambda: state(api, "blocked", "Run the tests?"))
step("state", "answered", lambda: state(api, "working", "Running"))
step("state", "done", lambda: state(api, "done", "All pass"))
step("state", "idle", lambda: state(api, "idle"))
step("progress", "9 percent", lambda: say(infra, "\x1b]9;4;1;9\x1b\\"))
step("progress", "10 percent", lambda: say(infra, "\x1b]9;4;1;10\x1b\\"))
step("progress", "gone", lambda: say(infra, "\x1b]9;4;0;0\x1b\\"))

other = int(kitty("launch", "--type=window", f"--match=window_id:{api}", "--keep-focus", f"--cwd={world / 'site'}", "sleep", "86400"))
time.sleep(1)
step("project", "other pane", lambda: kitty("focus-window", "--match", f"id:{other}"), 1.5)
step("project", "and back", lambda: kitty("focus-window", "--match", f"id:{api}"), 1.5)
step("project", "appears", lambda: tab("billing"), 1.5)
step("project", "goes", lambda: kitty("close-tab", "--match", "cwd:billing"), 1.5)
kitty("close-window", "--match", f"id:{other}")

kitty("focus-window", "--match", f"id:{first}")
shell = int(kitty("launch", "--type=window", f"--cwd={world / 'web'}", "sh"))
second = int(kitty("launch", "--type=window", f"--cwd={world / 'web'}", "sh"))
time.sleep(1.5)
step("header", "a command runs", lambda: kitty("send-text", "--match", f"id:{shell}", "sleep 2\\r"), 0.8)
step("header", "it ends", lambda: time.sleep(2), 1.5)
step("header", "focus", lambda: kitty("focus-window", "--match", f"id:{shell}"))
step("header", "title", lambda: title(first, "Review the changes in the payment module"))


def over(name: str) -> None:
    now = where()
    if name in now["rows"]:
        a, t, b, d = now["rows"][name]
        x("mousemove", 60, (t + d) // 2)
    else:
        rect = now["headers"][name][0]
        x("mousemove", rect[0] + 120, rect[1] + 15)


step("hover", "a header", lambda: over(f"header {second}"))
step("hover", "the focused header", lambda: over(f"header {shell}"))
step("hover", "a row", lambda: over(next(k for k in where()["rows"] if k.startswith("tab"))))
step("hover", "away", lambda: x("mousemove", W - 20, H - 20))

split = []
step("pane", "split", lambda: split.append(kitty("launch", "--location=vsplit", "--cwd=current", "sh")))
step("pane", "closed", lambda: kitty("close-window", "--match", f"id:{split[0]}"))
step("pane", "zoom", lambda: kitty("action", "toggle_layout", "stack"))
step("pane", "zoom back", lambda: kitty("action", "toggle_layout", "stack"))

step("card", "opens", lambda: key("ctrl+alt+v"), 1.5)
step("card", "one letter", lambda: x("type", "w"))
step("card", "no result", lambda: x("type", "qxz"))
step("card", "cleared", lambda: x("key", "BackSpace", "BackSpace", "BackSpace", "BackSpace"))
step("card", "closed", lambda: key("Escape"))

step("reload", "config", lambda: kitty("load-config"), 2)
step("font", "bigger", lambda: kitty("set-font-size", "+1"), 1.5)
step("font", "back", lambda: kitty("set-font-size", "0"), 1.5)
(out / "shift.json").write_text(json.dumps(report, indent=1))
