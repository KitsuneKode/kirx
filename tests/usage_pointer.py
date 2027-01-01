"""Called by look.sh inside its private X display. Measure the visible card, never a model hit map."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from PIL import ImageGrab, ImageChops

out, theme, pid, sock = sys.argv[1:]
target = Path(out) / (theme + "-usage")


def shot(name):
    im = ImageGrab.grab(xdisplay=os.environ["DISPLAY"])
    im.save(f"{target}-{name}.png")
    return im


def click(x, y):
    subprocess.run(["xdotool", "mousemove", str(x), str(y), "click", "1"], check=True)
    time.sleep(.75)


def cpu():
    tree = json.loads(subprocess.check_output(["kitty", "@", "--to", sock, "ls"]))
    pids = [pid] + [w["pid"] for o in tree for t in o["tabs"] for w in t["windows"]
                    if "palette-kit" in str(w["cmdline"])]

    def ticks():
        return [sum(map(int, Path(f"/proc/{p}/stat").read_text().rsplit(")", 1)[1].split()[11:13])) for p in pids]

    start, baseline = time.monotonic(), ticks()
    time.sleep(5)
    elapsed = time.monotonic() - start
    print("idle CPU % (kitty, card)", [round((b-a)*100/os.sysconf("SC_CLK_TCK")/elapsed, 2)
                                      for a, b in zip(baseline, ticks())], flush=True)


before = shot("open")
if os.environ.get("KMX_USAGE_CPU"):
    cpu()
# The orange Claude tile marks the first provider row. On the control
# tree click in the first group anyway and check that no fold occurred.
left = max(48, before.width//2 - 240*int(os.environ.get("KMX_DPI", 96))//96)
# The narrow sidebar also has a Claude tile in the first eighth of the screen.
points = [(x, y) for y in range(before.height//8, before.height//2) for x in range(left, before.width*3//4)
          for r, g, b in [before.getpixel((x, y))] if r > 185 and r > g + 60 and g > b + 12]
if points:
    x, y = min(points, key=lambda p: p[1])
    x, y = x + 36, y + 12
else:
    x, y = before.width//2, before.height//4
click(x, y)
closed = shot("closed")
if os.environ.get("KMX_USAGE_STRIP"):
    film = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-f", "x11grab", "-framerate", "60",
                             "-video_size", f"{before.width}x{before.height}", "-i", os.environ["DISPLAY"],
                             "-t", "1.1", "-c:v", "ffv1", "-y", f"{target}.mkv"])
    time.sleep(.35)
click(x, y)
if os.environ.get("KMX_USAGE_STRIP"):
    assert film.wait(timeout=5) == 0
after = shot("reopened")
# The expanded account limits have multiple long rows of green ticks.
def meters(im):
    pixels = im.load()
    return sum(sum(g > r + 35 and g > b + 25 for x in range(im.width) for r, g, b in [pixels[x, j]]) > 60
               for j in range(im.height))


counts = [meters(im) for im in (before, closed, after)]
print("green scanlines", counts)
assert counts[0] >= 15 and counts[1] < counts[0] - 12 and counts[2] == counts[0], "provider did not fold and reopen"
scale = round(int(os.environ.get("KMX_DPI", 96)) / 96 * 8) / 8
# A later reading can legitimately move the time marker. The account
# names, value columns and rows below the provider must stay in place.
labels = (x, y+round(35*scale), x+round(96*scale), y+round(70*scale))
assert ImageChops.difference(before, after).crop(labels).getbbox() is None

# Hover a bar, then move just above it within the same row. Only the label
# should change, never the readout or the position of the rows below it.


def move(delta):
    subprocess.run(["xdotool", "mousemove", str(x+70), str(y+round(delta*scale))], check=True)
    time.sleep(.4)


move(65)
plain = shot("plain")
move(85)
hover = shot("hover")
move(65)
restored = shot("restored")
change = ImageChops.difference(hover, plain).getbbox()
assert change and y + 45*scale < change[1] < change[3] < y + 80*scale, ("missing or displaced pace label", change)
assert ImageChops.difference(restored, plain).crop((x, y+40, x+160, y+160)).getbbox() is None
