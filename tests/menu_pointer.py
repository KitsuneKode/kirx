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


def open_at(point, label, name, replacing=None):
    x("mousemove", *point, "click", 3)
    info = until(lambda s: label in s["menu"].get("labels", ())
                 and (not replacing or s["menu"]["place"] != replacing["place"]), name)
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
    info = until(lambda s: not s["menu"] and s["active"] == start["active"], "Escape changed focus")
    until(lambda s: s["all_images"] == 0 and s["live_images"] == 0, "leftover images after closing menu")
    return info


run("kitty", "@", "--to", sock, "goto-layout", "splits")
time.sleep(.6)
start = state()
row = start["tabs"][0]["row"]
# Open the lower menu first so the upper row is uncovered. Close below must ask about the upper tab.
first = open_at(start["tabs"][-1]["row"], "Close", "first-target")
menu = open_at(row, "Close", "tab-menu", replacing=first)
assert menu["labels"][0] == "Rename…" and menu["labels"][-2:] == ["Close other tabs", "Close"]
assert menu["images"]["ids"] == [1] and 0 < menu["images"]["bytes"] <= (1 << 20), menu["images"]
x("key", "Up")
info = until(lambda s: s["menu"].get("index") == len(menu["labels"]) - 1, "Up did not wrap")
assert info["menu"]["images"]["ids"] == [1, 2] and info["menu"]["images"]["bytes"] <= (1 << 20), info["menu"]["images"]
assert info["live_images"] == 0, info["live_images"]
x("key", "Down", "s", "s")
until(lambda s: s["menu"].get("index") == 2, "letters did not cycle through splits")
# A mouse press invalidates the second cached image; dragging off cancels without choosing.
left, top = menu["place"]
rx0, ry0, rx1, ry1, _ = menu["hits"][0]
x("mousemove", left + (rx0 + rx1) // 2, top + (ry0 + ry1) // 2, "mousedown", 1)
info = until(lambda s: s["menu"].get("images", {}).get("ids") == [1], "press did not drop second cached image")
assert info["menu"]["images"]["bytes"] <= (1 << 20), info["menu"]["images"]
x("mousemove", left + menu["size"][0] + 30, top + 10, "mouseup", 1)
time.sleep(.15)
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


def kitty(*args):
    return run("kitty", "@", "--to", sock, *args).strip()


def windows():
    return {w["id"]: w["pid"] for t in json.loads(kitty("ls"))[0]["tabs"] for w in t["windows"]}


def row_of(wid):
    tab_id = next(t["id"] for t in json.loads(kitty("ls"))[0]["tabs"] if any(w["id"] == wid for w in t["windows"]))
    return next(t for t in state()["tabs"] if t["id"] == tab_id)


def exercise(compact, split):
    """No kitty threshold. A foreground program must still get kirX's question, then undo must return the same process."""
    job = ["bash", "-c", "exec -a tail sleep 600"]
    first = int(kitty("launch", "--type=tab", "--tab-title=logs", *job))
    target = int(kitty("launch", "--location=vsplit", *job)) if split else first
    before = windows()
    for door in ("middle", "menu", "key", "cross"):
        label = ("compact" if compact else "full") + (" split " if split else " single ") + door
        until(lambda s: s["active"] == target and str(target) in s["cards"] and not s["menu"], label)
        row = row_of(target)
        if door == "middle":
            x("mousemove", *row["row"], "click", 2)
        elif door == "menu":
            x("mousemove", *row["row"], "click", 3)
            until(lambda s: "Close" in s["menu"].get("labels", ()), label)
            x("key", "Up", "Return")
        elif door == "key":
            x("key", "ctrl+shift+q")
        else:
            x("mousemove", *row["cross"], "click", 1)
        until(lambda s: "Ends after 30 seconds" in str(s["menu"].get("said")), label)
        assert windows().get(target) == before[target], label
        x("key", "y")
        until(lambda s: not s["menu"] and target not in windows(), label)
        assert first not in windows(), label
        x("key", "ctrl+alt+shift+BackSpace")
        until(lambda s: windows() == before, "undo " + label)
        print("ok ", label, flush=True)
    kitty("close-tab", "--match", f"window_id:{first}")
    until(lambda s: first not in windows(), "remove the fixture")


# Remove a background target while its menu still holds the keyboard.
victim = int(kitty("launch", "--type=tab", "--keep-focus", "sleep", "600"))
until(lambda s: len(s["tabs"]) > len(start["tabs"]), "missing temporary row")
x("mousemove", *row_of(victim)["row"], "click", 3)
until(lambda s: "Close" in s["menu"].get("labels", ()), "no menu on temporary row")
kitty("close-tab", "--match", f"window_id:{victim}")
until(lambda s: victim not in windows(), "stale target stayed")
if state()["menu"]:
    x("key", "Up", "Return")
until(lambda s: not s["menu"] and s["active"] == start["active"], "stale menu acted on a neighbour")

for compact in (True, False):
    if not compact:
        x("mousemove", 22, 22, "click", 1)
        until(lambda s: s["right"] == start["right"], "did not leave compact")
    for split in (False, True):
        exercise(compact, split)
