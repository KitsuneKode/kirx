"""Real pointer input on the private glass cards scene created by look.sh."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

if sys.argv[1:] == ["writer"]:
    print("A visible line of terminal text", flush=True)
    time.sleep(240)
    sys.exit()

from PIL import Image

sock, folder, theme, root, scene, xid, pid = sys.argv[1:]
out = Path(folder)


def run(*args):
    return subprocess.check_output(list(map(str, args)), text=True)


def rc(*args):
    return run("kitty", "@", "--to", sock, *args)


def geometry():
    return json.loads(rc("kitten", Path(__file__).with_name("probe_card_geometry.py")))[0]


def pointer(*args):
    run("xdotool", *args)
    time.sleep(.28)


def snap(label):
    path = out / f"{theme}-{label}.png"
    run("import", "-window", xid, path)
    return Image.open(path).convert("RGB")


def wait_for(check):
    deadline = time.monotonic() + 7
    while not check():
        assert time.monotonic() < deadline, geometry()
        time.sleep(.09)


rc("goto-layout", "splits")
width, height = geometry()["size"]
pointer("windowsize", xid, width-100, height-80)
wait_for(lambda: geometry()["size"][0] == width-100)
time.sleep(.4)
base = geometry()
source, dest = sorted(base["cards"], key=lambda key: base["cards"][key][0][0])
l, t, r, b = base["cards"][dest][0]
sx, sy, ex, ey = base["cards"][source][1]
sx, sy = (sx+ex)//2, (sy+ey)//2
x, y = r-25, (t+b)//2


def drag():
    pointer("mousemove", sx, sy, "mousedown", 1, "mousemove", sx+35, sy)
    pointer("mousemove", x, y)
    wait_for(lambda: geometry()["drop"] == ["pane", int(dest), 2, "right"])


def clear(label):
    pointer("mousemove", 10, height-120)
    wait_for(lambda: not geometry()["drop"] and geometry()["cells"] == base["cells"])
    seen = snap(label)
    for xx in (l+20, r-20):
        assert seen.getpixel((xx, y)) == bare.getpixel((xx, y)), f"stale {label} preview"
    assert geometry()["bands"] == base["bands"], "the tab list shifted"


pointer("mousemove", 10, height-120)
bare = snap("bare")
drag()
preview = snap("half")
# Checking the rim alone misses shaders that skip the interior of a pane.
for xx in (r-20, (l+3*r)//4):
    assert preview.getpixel((xx, y)) != bare.getpixel((xx, y)), "missing split preview inside terminal cells"
# The brightest part of the rim must be neutral on both fixture themes.
rim = [preview.getpixel((r-dx, y)) for dx in range(2, 14)]
strongest = max(rim, key=lambda rgb: sum(abs(a-b) for a,b in zip(rgb, bare.getpixel((r-20, y)))))
assert max(strongest) - min(strongest) < 32, f"attention colour in the drop rim: {strongest}"
assert preview.getpixel((l+20, y)) == bare.getpixel((l+20, y))
# Keep the button held. A focused destination takes a different shader
# path. Pin that case without changing focus (which would cancel the drag).
rc("kitten", Path(__file__).with_name("probe_card_geometry.py"), "preview-active")
time.sleep(.35)
active = snap("active-drop")
sl, _, sr, _ = base["cards"][source][0]
assert active.getpixel(((sl+sr)//2, y)) != bare.getpixel(((sl+sr)//2, y)), "missing focused preview"
if not os.environ.get("SMOKE_DRAG_CONTROL"):
    pointer("mousemove", width-5, height-5)
pointer("mouseup", 1)
clear("outside")
drag()
rc("load-config")
time.sleep(.8)
pointer("mouseup", 1)
clear("reload")
drag()
pointer("key", "ctrl+alt+v")
wait_for(lambda: geometry()["menu_ready"] and geometry()["active"] not in (int(source), int(dest)))
pointer("key", "Escape", "mouseup", 1)
wait_for(lambda: geometry()["active"] == int(source))
clear("overlay")
drag()
band = next(h for h in base["bands"] if h[0] == "tab")
pointer("mousemove", 34, (band[2]+band[3])//2)
assert geometry()["drop"] == ["tab", band[1]]
snap("tab")
pointer("mousemove", 34, band[2]+1)
assert geometry()["drop"] == ["before", band[1]]
snap("insertion")
pointer("key", "Escape", "mouseup", 1)
clear("escape")
drag()
pointer("mouseup", 1)
wait_for(lambda: geometry()["cells"][source][0] > geometry()["cells"][dest][0])
assert not geometry()["drop"]
snap("landed")
print("ok  half preview, outside release, reload, overlay, tab insertion, Escape and drop on glass")
