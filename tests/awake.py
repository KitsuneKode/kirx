"""Driven only inside look.sh (KMX_AWAKE_CHECK): the line at the foot of the sidebar, with real pointer events, against a stand-in
systemd-inhibit that writes down when it was started and when it ended."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from PIL import Image

sock, out, name, log, pid = sys.argv[1:]
out, log, compact = Path(out), Path(log), "rail" in name


def kitty(*cmd):
    return subprocess.check_output(["kitty", "@", "--to", sock, *cmd])


def pointer(*args):
    subprocess.run(["xdotool", *map(str, args)], check=True)


def bar():
    kitty("kitten", str(Path(__file__).with_name("probe_pxbar.py")), str(out / "foot.json"))
    data = json.loads((out / "foot.json").read_text())
    return data["windows"][str(data["os_window_id"])]


def foot():
    return [h for h in bar()["hits"] if h[0] == "foot"]


def until(label, what, timeout=12):
    end = time.monotonic() + timeout
    while not (got := what()):
        assert time.monotonic() < end, label
        time.sleep(.1)
    return got


def screen(suffix):
    path = out / f"{name}{suffix}.png"
    subprocess.run(["import", "-window", "root", str(path)], check=True)
    with Image.open(path) as im:
        return im.convert("RGB")


def count(word):
    return sum(line.startswith(word) for line in log.read_text().splitlines()) if log.exists() else 0


def lid_check():
    """The warning at the foot, the card it opens, and the hold that card asks for. The stand-in logind would sleep."""
    line, = until("no warning about the lid", foot)
    assert line[4] == "lid" and not count("took"), (line, log.exists())
    screen("-lid")
    pointer("mousemove", bar()["right"] // 2, (line[1] + line[2]) // 2)
    time.sleep(.6)
    pointer("click", 1)
    until("no lid check", lambda: b"kittymux_modal" in kitty("ls"))
    time.sleep(1.5)
    screen("-lid-check")
    subprocess.run(["xdotool", "key", "Next", "Next", "Return"], check=True)          # to the last row
    until("the lid check stayed", lambda: b"kittymux_modal" not in kitty("ls"))
    until("the lid is not held", lambda: count("took") == 1)
    assert "--what=idle:handle-lid-switch" in log.read_text()
    until("the line does not say so", lambda: [h[4] for h in foot()] == ["let-go"])
    pointer("mousemove", 600, 400)
    time.sleep(.6)
    screen("-lid-held")
    os.kill(int(pid), signal.SIGKILL)
    until("the hold outlived a killed kitty", lambda: count("gone") == 1)


if os.environ.get("KMX_LID"):
    lid_check()
    print("  ok  ", name, "lid line, lid check, hold, kill -9")
    sys.exit()
line, = until("no line at the foot", foot)
assert count("took") == 1 and count("gone") == 0, log.read_text()
assert "--what=idle" in log.read_text()
state = bar()
y, right = (line[1] + line[2]) // 2, state["right"]
base = screen("")
box = 0, line[1], right, line[2]
pointer("mousemove", right // 2, y)
time.sleep(.6)
over = screen("-hover")
assert base.crop(box).tobytes() != over.crop(box).tobytes(), "the line does not answer the pointer"
beside = right + 4, 0, *base.size
if compact:
    assert base.crop(beside).tobytes() != over.crop(beside).tobytes(), "no words beside the compact bar"
    os.kill(int(pid), signal.SIGKILL)
    until("the hold outlived a killed kitty", lambda: count("gone") == 1)
else:
    pointer("click", 1)
    until("the line stayed after a click", lambda: not foot())
    until("the hold stayed after a click", lambda: count("gone") == 1)
    time.sleep(7)          # the agents never stopped, so it must not come back by itself
    assert not foot() and count("took") == 1, "it came back by itself"
print("  ok  ", name, "line, hover,", "kill -9" if compact else "click")
