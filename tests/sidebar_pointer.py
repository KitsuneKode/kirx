"""Exercise visible targets with X events in look.sh's private display."""
import json
from pathlib import Path
import subprocess
import sys
import time


def run(*args):
    return subprocess.check_output(list(map(str, args)), text=True)


def state():
    return json.loads(run("kitty", "@", "--to", sock, "kitten", Path(__file__).with_name("probe_sidebar.py")))


def until(check, why):
    deadline = time.monotonic() + 5
    while not check(state()):
        assert time.monotonic() < deadline, why
        time.sleep(.05)


def click(kind, target):
    h = next(h for h in state()["hits"] if h["kind"] == kind and (h.get("pane") or h["project"]) == target)
    run("xdotool", "mousemove", (h["x0"] + h["x1"]) // 2 or 54, (h["y0"] + h["y1"]) // 2, "click", 1)


def has(data, pane):
    return any(h.get("pane") == pane for h in data["hits"])


sock, folder, theme = sys.argv[1:]
original = sum(h["kind"] == "tab" for h in state()["hits"])
click("group", "Needs you")
until(lambda d: sum(h["kind"] == "tab" for h in d["hits"]) < original, "waiting pane did not fold")
click("group", "Needs you")
until(lambda d: has(d, 2), "waiting pane did not unfold")
click("tab", 2)
until(lambda d: d["page"] == "request", "waiting split did not open its request")
time.sleep(.3)
run("import", "-window", "root", Path(folder) / f"{theme}-pane-request.png")
until(lambda d: d.get("place"), "no visible request")
card = state()
left, top = card["place"]
scale = card["scale"]
run("xdotool", "mousemove", left + round(18*scale), top + round(57*scale), "sleep", ".15", "mousedown", 1, "sleep", ".15",
    "mousemove", left + round(230*scale), top + round(76*scale), "sleep", ".15", "mouseup", 1)
time.sleep(.3)
run("import", "-window", "root", Path(folder) / f"{theme}-request-selected.png")
until(lambda d: d["selected"], "the visible request text could not be selected")
run("xdotool", "key", "Escape")
until(lambda d: not d["page"], "Escape left the request open")
click("tab", 1)
until(lambda d: d["active"] == 1, "wrong sibling pane")
read = next(h for h in state()["hits"] if h["project"] == "read-done")
region = f'{read["x1"]-read["x0"]}x{read["y1"]-read["y0"]}+{read["x0"]}+{read["y0"]}'


def ink():
    return subprocess.check_output(["import", "-window", "root", "-crop", region, "rgb:-"])


time.sleep(.25)
quiet = ink()
run("xdotool", "mousemove", (read["x0"] + read["x1"]) // 2, (read["y0"] + read["y1"]) // 2)
until(lambda _: ink() != quiet, "read action did not brighten on hover")
run("import", "-window", "root", Path(folder) / f"{theme}-read-hover.png")
click("act", "read-done")
until(lambda d: "Done" not in d["groups"] and d["active"] == 1, "Done persisted or stole focus")
print("ok  fold, unfold, split request, Escape, sibling focus and read Done")
