"""Check each GLX swap through the toggle, excluding the button's own press feedback."""
import json
from pathlib import Path
import struct
import subprocess
import sys
import time

sock, dest = sys.argv[1:]
out = Path(dest)
record, frames = out / "record-frames", out / "resize.frames"


def kitty(*args):
    return subprocess.check_output(["kitty", "@", "--to", sock, *args])


def snapshot(*args):
    return json.loads(kitty("kitten", str(Path(__file__).with_name("probe_toggle.py")), *args))


def transitions():
    previous = None
    changed = 0
    with frames.open("rb") as f:
        while size := f.read(4):
            width, = struct.unpack("i", size)
            data = f.read(width * 80 * 4)
            assert len(data) == width * 80 * 4
            strip = b"".join(data[(y * width + 72) * 4:(y + 1) * width * 4] for y in range(80))
            changed += previous is not None and strip != previous
            previous = strip
    return changed


for compact in (True, False):
    before = snapshot("arm")
    assert len(before["cards"]) == 3
    frames.unlink(missing_ok=True)
    record.touch()
    subprocess.run(["xdotool", "mousemove", *map(str, before["button"]), "mousedown", "1",
                    "sleep", ".20", "mouseup", "1"], check=True)
    time.sleep(.55)
    record.unlink()
    after = snapshot("quick")
    count = transitions()
    print("compact", compact, "main thread", after["ms"], "ms, transitions", count, flush=True)
    assert len(after["cards"]) == 3, "pane cards disappeared"
    assert [g[1::2] for g in before["cells"]] == [g[1::2] for g in after["cells"]]
    assert (after["left"] < before["left"]) == compact and after["left"] != before["left"]
    assert after["synchronous"] == after["left"], "width applied after the handler returned"
    assert count == 1 and 0 < after["ms"] < 90
    kitty("load-config")
    time.sleep(.6)
    reloaded = snapshot("compare")
    assert not reloaded["changed"], reloaded["changed"]
    for key in ("title_limit", "left", "cards", "cells", "windows"):
        assert after[key] == reloaded[key], (key, after[key], reloaded[key])

# The cycle chord takes the same fast path. Removing the inactive tab
# must neither hide the rail nor move the remaining tab's three panes.
wide = snapshot("arm")
subprocess.run(["xdotool", "key", "ctrl+alt+backslash"], check=True)
time.sleep(.5)
rail = snapshot()
assert rail["synchronous"] == rail["left"] < wide["left"]
assert len(rail["cards"]) == 3 and len(rail["tabs"]) == 2
kitty("close-tab", "--match", f'id:{rail["tabs"][-1]}')
time.sleep(.5)
single = snapshot()
assert len(single["tabs"]) == 1 and single["cards"] == rail["cards"]
assert single["cells"] == rail["cells"][:3]
(out / "toggle.ok").write_text("ok")
