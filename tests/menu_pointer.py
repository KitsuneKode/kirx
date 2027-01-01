"""X events on look.sh's isolated display. Read geometry from the actual menu, never a guessed row height."""
import json
from pathlib import Path
import subprocess
import sys
import time

from PIL import Image, ImageChops

sock, folder, theme, height = sys.argv[1:]


def run(*args):
    return subprocess.check_output(list(map(str, args)), text=True)


def state():
    return json.loads(run("kitty", "@", "--to", sock, "kitten", Path(__file__).with_name("probe_open.py")))


def until(check, label):
    deadline = time.monotonic() + 5
    while True:
        info = state()
        if check(info):
            return info
        assert time.monotonic() < deadline, (label, info["menu"])
        time.sleep(.08)


def x(*args):
    run("xdotool", *args)


def snap(name):
    time.sleep(.25)
    run("import", "-window", "root", Path(folder) / f"{theme}-{name}.png")


def open_at(point, label, name):
    x("mousemove", *point, "click", 3)
    info = until(lambda s: label in s["menu"].get("labels", ()), label)
    menu = info["menu"]
    left, top = menu["place"]
    width, high = menu["size"][:2]
    screen_w, screen_h = map(int, run("xdotool", "getdisplaygeometry").split())
    assert min(left, top, screen_w - left - width, screen_h - top - high) >= round(8 * info["scale"]), (name, menu)
    box = (left + 10, top + 10, left + width - 10, top + high - 10)
    bare = Image.open(Path(folder) / f"{theme}-cards-2.png").convert("RGB").crop(box)

    def painted(data):
        snap(name)
        now = Image.open(Path(folder) / f"{theme}-{name}.png").convert("RGB").crop(box)
        diff = ImageChops.difference(bare, now)
        return data["menu"] and sum(diff.convert("L").histogram()[5:]) > width * high * .12

    until(painted, f"{label} has no visible menu")
    return menu


def pick(menu, label):
    i = menu["labels"].index(label)
    x0, y0, x1, y1, _ = next(hit for hit in menu["hits"] if hit[-1] == i)
    left, top = menu["place"]
    x("mousemove", left + (x0+x1)//2, top + (y0+y1)//2, "click", 1)


def escape():
    x("key", "Escape")
    until(lambda s: not s["menu"] and s["active"] == start["active"], "Escape changed focus")


run("kitty", "@", "--to", sock, "goto-layout", "splits")
time.sleep(.6)
start = state()
row = start["tabs"][0]["row"]
# An uncovered second row must replace or dismiss the first menu. Never run its actions.
first = open_at(start["tabs"][-1]["row"], "Close", "first-target")
x("mousemove", *row, "click", 3)
until(lambda s: not s["menu"] or s["menu"].get("place") != first["place"], "first target still armed")
if state()["menu"]:
    escape()
menu = open_at(row, "Close", "tab-menu")
assert menu["labels"][0] == "Rename…" and menu["labels"][-2:] == ["Close other tabs", "Close"]
x("key", "Up")
until(lambda s: s["menu"].get("index") == len(menu["labels"]) - 1, "Up did not wrap")
x("key", "Down", "s", "s")
until(lambda s: s["menu"].get("index") == 2, "letters did not cycle through splits")
pick(menu, "Close")
until(lambda s: "working" in str(s["menu"].get("said")), "no working question")
snap("close-question")
x("key", "Return")
until(lambda s: not s["menu"] and s["active"] == start["active"], "Enter should cancel")
other = open_at(start["tabs"][-1]["row"], "Close other tabs", "other-menu")
pick(other, "Close other tabs")
question = until(lambda s: "2 agents" in str(s["menu"].get("said")), "incorrect count of working agents")["menu"]
assert question["said"][0] == "Close Review changes?", question
assert question["place"][0] >= other["place"][0] + other["size"][0], question
snap("batch-question")
escape()
point = (50, start["headings"][0])
project = open_at(point, "New tab here", "project-menu")
pick(project, "Fold")
until(lambda s: len(s["tabs"]) < len(start["tabs"]), "project stayed open")
run("kitty", "@", "--to", sock, "load-config")
time.sleep(.7)
until(lambda s: s["headings"] and len(s["tabs"]) < len(start["tabs"]), "reload unfolded project")
x("mousemove", *point, "click", 1)
until(lambda s: len(s["tabs"]) == len(start["tabs"]), "project stayed folded")
open_at((50, int(height) - 50), "Group by activity", "bar-bottom")
escape()
_, drag, _ = next(iter(start["cards"].values()))
menu = open_at(((drag[0]+drag[2])//2, (drag[1]+drag[3])//2), "Close pane", "pane-menu")
assert "Maximise" in menu["labels"]
escape()
assert [t["id"] for t in state()["tabs"]] == [t["id"] for t in start["tabs"]]
spot = (50, int(height) - 155)
bar = open_at(spot, "Group by activity", "bar-menu")
pick(bar, "Group by activity")
time.sleep(.5)
bar = open_at(spot, "Compact", "bar-activity")
pick(bar, "Compact")
until(lambda s: s["right"] < start["right"], "did not become compact")
open_at((25, int(height) - 200), "Compact", "bar-compact")
escape()
print("ok  menu targets, keys, questions, cancellation, fold and focus")
