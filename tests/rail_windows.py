"""The checks of tests/smoke_rail_windows.sh: the slim rail in two OS windows whose cells differ. kitty keeps one rail width, in cells, for all of them."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import ending_rig as R  # noqa: E402
from ending_rig import rc, until  # noqa: E402

SAY = """import os, signal, sys
def say(*_):
    with open(sys.argv[1], "a") as f: print(*os.get_terminal_size(), file=f)
signal.signal(signal.SIGWINCH, say)
say()
while True: signal.pause()"""


def probe(k, *args):
    wid = json.loads(rc(k, "ls"))[0]["tabs"][0]["windows"][0]["id"]
    return json.loads(rc(k, "kitten", "--match", f"id:{wid}", str(ROOT / "tests/probe_rail_windows.py"), *args))


def fits(windows):
    """Every bar ends where kitty says the panes begin, every pane begins there, and no rail is too narrow for its marks."""
    return all(w["bar"] == w["native"] and min(w["panes"]) >= w["bar"] and w["bar"] >= 37 * w["scale"] and w["drawn"] == w["bar"] for w in windows)


def heard(files):
    return [len(f.read_text().splitlines()) if f.exists() else 0 for f in files]


def check(cards):
    name = "cards" if cards else "plain"
    k = R.start(name, True, "tab_bar_edge left\ntab_bar_min_tabs 1\nfont_size 10.5\nremember_window_size no\ninitial_window_width 800\ninitial_window_height 500\n",
                {"KITTYMUX_PXBAR": "on", "KITTYMUX_CARDS": "on" if cards else "off"})
    until("no sidebar", lambda: probe(k)[0]["drawn"])
    probe(k, "compact")
    until("no rail", lambda: fits(probe(k)) and probe(k)[0]["bar"] < 60 and probe(k)[0]["cards"] == cards)
    files = [R.home / f"{name}-first", R.home / f"{name}-second"]
    rc(k, "launch", "--type=tab", sys.executable, "-c", SAY, str(files[0]))
    rc(k, "launch", "--type=os-window", sys.executable, "-c", SAY, str(files[1]))
    until("the programs never started", lambda: all(heard(files)) and len(probe(k)) == 2)
    one, two = [w["id"] for w in probe(k)]

    def change(label, sizes, twice=()):
        time.sleep(.5)                                  # a negative check follows: whatever still comes from before must not be counted
        before = heard(files)
        probe(k, "fonts", *[f"{osw}={size}" for osw, size in sizes])
        try:
            until(label, lambda: fits(probe(k)), 3)
        finally:
            print(label, [(w["cell"], w["bar"], w["native"], w["panes"]) for w in probe(k)], flush=True)
        time.sleep(.5)
        count = [b - a for a, b in zip(before, heard(files))]
        assert all(n <= 1 for n in count), f"{label}: resized {count} times"
        assert fits(probe(k)), label
        print(f"ok  {name}: {label}: nothing is cut, and each program heard of it at most once {count}", flush=True)

    change("a larger font in one window", [(two, 15)])
    change("a much larger font in one window", [(two, 24.1)])
    change("the same font in both again", [(two, 10.5)])
    change("one larger font for both at once", [(one, 15), (two, 15)])
    change("another font in the first window", [(one, 10.5)])
    change("both change to different ones at once", [(one, 24.1), (two, 10.5)])
    if picture := os.environ.get("KMX_PICTURE"):
        for w in json.loads(subprocess.check_output(["kitty", "@", "--to", k["sock"], "ls"], env=k["env"])):
            subprocess.run(["xdotool", "windowraise", str(w["platform_window_id"]), "sleep", ".5"], check=True)
            subprocess.run(["import", "-window", str(w["platform_window_id"]), f"{picture}-{name}-{w['id']}.png"], check=True)
    before = heard(files[1:])
    rc(k, "action", "--match", "id:1", "close_os_window")
    until("the window that is left has its own width again", lambda: len(w := probe(k)) == 1 and fits(w) and w[0]["bar"] == w[0]["best"])
    time.sleep(.5)
    news = files[1].read_text().splitlines()[before[0] - 1:]
    assert len(news) <= 2, f"resized more than once: {news}"
    errors = [log.read_text()[-2500:] for log in k["state"].glob("*error.log")]
    assert not any(errors), errors[0]
    print(f"ok  {name}: the window that is left has its own width again", flush=True)


if __name__ == "__main__":
    try:
        for cards in ([sys.argv[3] == "cards"] if sys.argv[3:] else (False, True)):
            check(cards)
    finally:
        for p in R.kitties:
            p.terminate()
