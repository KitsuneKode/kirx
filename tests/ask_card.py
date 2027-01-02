"""The close question with real keys and clicks and every swap recorded. Runs through tests/smoke_ask.sh in a private kitty."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys

HERE = Path(__file__).resolve().parent
if sys.argv[1:] == ["writer"]:
    runpy.run_path(str(HERE / "open_times.py"))

import time  # noqa: E402
from PIL import Image, ImageChops  # noqa: E402

os.environ["BENCH_LIBRARY"] = "1"
B = runpy.run_path(str(HERE / "open_times.py"))           # the same input, recording and waiting as the measurement
key, click, move, kitty, swaps, settle, same = B["P_"].key, B["P_"].click, B["P_"].move, B["kitty"], B["swaps"], B["settle"], B["same"]
frames, record, out, theme, W, H, REST, sock = (B[n] for n in ("frames", "record", "out", "theme", "W", "H", "REST", "sock"))
control = bool(os.environ.get("SMOKE_ASK_CONTROL"))
scale = B["at"]["scale"]


def tabs():
    return [t["id"] for t in json.loads(kitty("ls"))[0]["tabs"]]


def active():
    return next(w["id"] for t in json.loads(kitty("ls"))[0]["tabs"] if t["is_active"] for w in t["windows"] if w["is_active"])


def until(label, good, wait=6):
    end = time.monotonic() + wait
    while not good():
        assert time.monotonic() < end, label
        time.sleep(.05)


def box(a, b):
    return ImageChops.difference(a, b).convert("RGB").point(lambda v: 255 if v > 1 else 0).getbbox()


def drawn(act, quiet, wait=4):
    """Do it, then wait for the first picture after it (a busy machine takes its time) and until kitty stopped drawing. When it was done."""
    size, at = frames.stat().st_size, act()
    end = time.monotonic() + wait
    while frames.stat().st_size == size and time.monotonic() < end:
        time.sleep(.01)
    settle(quiet)
    return at


def watched(act, quiet=.3):
    """Every picture kitty showed from just before `act` until it stopped drawing."""
    frames.unlink(missing_ok=True), frames.touch()
    record.touch()
    move(*B["at"]["tabs"][0]["row"])                         # a row that answers the pointer: swaps to compare with
    settle(.2)
    move(*REST)
    settle(.25)
    at = drawn(act, quiet)
    record.unlink(missing_ok=True)
    seen = list(swaps())
    return [p for t, p in seen if t < at], [p for t, p in seen if t >= at], at


def leaving(name, act):
    """Every picture from `act` until the pane has the keyboard again and looks as it did, and stays so. On a busy machine the closing swap
    comes long after the key, and after swaps that change nothing: waiting for a silence of a quarter second was once too short."""
    frames.unlink(missing_ok=True), frames.touch()
    record.touch()
    at = act()
    until(f"{name}: the focus did not come back", lambda: active() == wid)
    after = lambda: [p for t, p in swaps() if t >= at]                                   # noqa: E731
    until(f"{name}: something stayed on the pane", lambda: (seen := after()) and not box(seen[-1].crop(where), rest.crop(where)))
    settle(.25)
    record.unlink(missing_ok=True)
    return after()


def strip(label, pictures, bounds):
    """One crop per swap, including the last settled frame before input."""
    l, t, r, b = bounds
    crop = (max(0, l-16), max(0, t-16), min(W, r+16), min(H, b+16))
    w, h = crop[2]-crop[0], crop[3]-crop[1]
    cols = min(len(pictures), 4)
    sheet = Image.new("RGB", (cols*w, ((len(pictures)+cols-1)//cols)*h))
    for i, pic in enumerate(pictures):
        sheet.paste(pic.crop(crop), (i % cols*w, i // cols*h))
    sheet.save(out / f"{theme}-{label}-strip.png")


def new_tab(command=("python3", "-c", "import time; print(end='\\033[?25l', flush=True); time.sleep(600)")):
    """A tab with one program that is not a shell and no agent: what kitty asks about. Its cursor is off: a pane's cursor leaves while any card has the
    keyboard. It has one name from the start: the pane header shows it, and a bash that turns into something else changes the pictures we compare."""
    wid = int(kitty("launch", "--type=tab", "--tab-title", "logs", "--cwd", "/", *command))
    until("the tab never came", lambda: active() == wid)
    time.sleep(.4)
    return wid, next(t["id"] for t in json.loads(kitty("ls"))[0]["tabs"] if any(w["id"] == wid for w in t["windows"]))


def button(where, name):
    """The middle of a button of the card at `where` = (left, top, right, bottom)."""
    l, t, r, b = where
    return (l + (r - l) * (.28 if name == "no" else .72), b - (14 + 14) * scale)


wid, tab = new_tab()
if control:                 # text mode: kitty's own question, which covers the pane. Every check below must see that.
    (Path(B["root"]) / "world/state/pxbar-off").touch()
    kitty("load-config", "--override", "confirm_os_window_close=-1", "--override", "map f8 close_window_with_confirmation")
    time.sleep(1)

# the question: one picture, over a pane that is never blanked, in the middle, and nothing else on the window moves
subprocess.run(["import", "-window", "root", out / "still.png"], check=True)
still = Image.open(out / "still.png").convert("RGBA")
before, during, _ = watched(lambda: key("F8"))
rest = before[-1] if before else still                            # the text sidebar of the control does not answer the pointer
shown = during[-1]
shown.save(out / f"{theme}-ask-tab.png")
where = box(rest, shown)
assert where, "no question came"                      # narrower than 296 only in a window without room for it beside the sidebar; two lines: what runs, and what becomes of it
width, height = where[2] - where[0], where[3] - where[1]
print("question", where, flush=True)
assert 180 * scale <= width <= 296 * scale + 2 and abs(height - 127 * scale) <= 2, f"the question is {width} x {height}, not the small card"
strip("open", [rest, *during], where)
side = B["at"]["right"]                                          # the sidebar's width: the pane is what is left of the window
if side + width < W - side:                                      # a narrow window keeps the card clear of the sidebar's edge
    assert abs(where[0] + where[2] - side - W) <= 8 * scale, "not in the middle of the pane"
wrong = [n for n, p in enumerate(during) if not same(p, rest) and not same(p, shown)]
assert not wrong, f"swaps {wrong} of {len(during)} show something else than the pane or the finished card"
print(f"ok  one finished picture over the live pane ({len(during)} swaps)")

# every way to say no leaves the tab, gives the keyboard back and takes the card off without a trace
for name, act in (("n", lambda: key("n")), ("Escape", lambda: key("Escape")), ("ctrl+c", lambda: key("ctrl+c")),
                  ("click Cancel", lambda: (move(*button(where, "no")), click())[1]), ("click outside", lambda: click())):
    after = leaving(name, act)
    if name == "Escape":
        strip("close", [shown, *after], where)
    if "click" not in name:                                       # a click also lights its button
        assert all(same(p, shown) or same(p, rest) for p in after), f"flash on {name}"
    assert not box(after[-1].crop(where), rest.crop(where)), f"{name}: the question came back"
    assert tab in tabs(), f"{name} closed the tab"
    move(*REST)
    frames.unlink(missing_ok=True), frames.touch()
    record.touch()
    key("F8")
    until("the question did not come back as it was", lambda: active() != wid and (seen := list(swaps())) and same(seen[-1][1], shown))
    record.unlink(missing_ok=True)
print("ok  n, Escape, ctrl+c, Cancel and a click outside keep the tab")

# hover, arrows, other keys: nothing is decided
until("the question is not open", lambda: active() != wid)
settle(.2)
_, hovered, _ = watched(lambda: (move(*button(where, "yes")), time.monotonic())[1])
assert hovered and box(hovered[-1], shown), "the button does not answer the pointer"
for k in ("x", "Left", "Right", "Left"):
    key(k)
time.sleep(.3)
assert tab in tabs() and active() != wid, "a key that means nothing decided something"
key("Return")                                                    # the arrow moved the default to Cancel
until("Enter on Cancel did not cancel", lambda: active() == wid)
assert tab in tabs()
print("ok  hover, arrows and Enter on the chosen button")

# every way to say yes, from every door
middle = lambda: next(t["row"] for t in B["spots"]()["tabs"] if t["id"] == tab)             # noqa: E731
cross = lambda: next(t["cross"] for t in B["spots"]()["tabs"] if t["id"] == tab)            # noqa: E731


def by_menu():
    x, y = middle()
    move(x, y), time.sleep(.2), click(3), time.sleep(.5)
    menu = B["spots"]()["menu"]
    x, y = menu["place"]
    _, top, _, bottom, _ = menu["hits"][-1]
    move(x + 60 * scale, y + (top + bottom) / 2), time.sleep(.2), click()


def card():
    """Where kitty has the card, as (left, top, right, bottom). Nothing while there is none."""
    got = json.loads(kitty("kitten", HERE / "probe_card_geometry.py", "close-state"))
    if not got:
        return ()
    (x, y), (w, h) = got["place"], got["size"]
    return x, y, x + w, y + h


def said():
    return (json.loads(kitty("kitten", HERE / "probe_card_geometry.py", "close-state")) or {}).get("said")


def under_row(door):
    row, at = next(t for t in B["spots"]()["tabs"] if t["id"] == tab), card()
    assert at[0] <= 12 * scale and abs(at[1] - row["bottom"] - 4 * scale) <= 1, (door, at, row)


doors = (("kitty's own close_tab", lambda: key("F7")), ("ctrl+shift+q", lambda: key("ctrl+shift+q")),
         ("the close cross", lambda: (move(*cross()), time.sleep(.25), click())), ("a middle click", lambda: (move(*middle()), time.sleep(.25), click(2))),
         ("the menu", by_menu))
answers = (("Right then Enter", lambda: (key("Right"), key("Return"))), ("y", lambda: key("y")), ("click Close", lambda: (move(*button(card(), "yes")), time.sleep(.1), click())))
for n, (door, act) in enumerate(doors):
    act()
    until(f"{door}: no question", lambda: active() != wid)
    settle(.2)
    assert tab in tabs(), f"{door} closed the tab without asking"
    at = card()
    under_row(door)                                              # the tab's own row, for a key as well
    if n == 2:
        subprocess.run(["import", "-window", "root", out / f"{theme}-ask-row.png"], check=True)
    name, yes = answers[n % len(answers)]
    yes()
    until(f"{door}, {name}: the tab is still there", lambda: tab not in tabs())
    print(f"ok  {door} asks, {name} closes", flush=True)
    move(*REST)
    wid, tab = new_tab()

# a held key asks once and answers nothing: the close key itself, and the Enter that chose Close in the menu
B["P_"].hold("ctrl+shift+q", 1.5)
settle(.2)
assert tab in tabs() and active() != wid, "a held ctrl+shift+q answered its own question"
key("ctrl+shift+q")
until("a second press did not close it", lambda: tab not in tabs())
wid, tab = new_tab()
x, y = middle()
move(x, y), time.sleep(.2), click(3), time.sleep(.5)
key("Up"), time.sleep(.1)                                       # the last row: Close
B["P_"].hold("Return", 1.5)
settle(.2)
assert tab in tabs() and active() != wid, "the Enter held in the menu also answered the question"
key("Right"), key("Return")
until("Enter on Close did not close it", lambda: tab not in tabs())
print("ok  a held key asks once; only a new press answers", flush=True)
move(*REST)

# a command that ended in a tab you were not in
marks = "sleep 1; printf '\\033]133;C;cmdline_url=make%20all\\007'; sleep 1.5; printf '\\033]133;D;0\\007\\033]133;A\\007$ '; exec sleep 600"
wid, tab = new_tab(["bash", "-c", "printf '\\033]133;A\\007$ '; " + marks])
time.sleep(1)
kitty("focus-tab", "--match", f"id:{tabs()[0]}")
until("the command never ended", lambda: next(w["at_prompt"] for t in json.loads(kitty("ls"))[0]["tabs"] for w in t["windows"] if w["id"] == wid))
time.sleep(1)
front = active()
move(*cross()), time.sleep(.25), click()
until("no question about what ended unseen", lambda: active() != front)
settle(.2)
assert said()[1].splitlines()[0] == "make ended, and you have not looked.", said()
subprocess.run(["import", "-window", "root", out / f"{theme}-ask-ended.png"], check=True)
key("Escape")
until("Escape did not put it away", lambda: active() == front)
kitty("focus-tab", "--match", f"id:{tab}"), time.sleep(.5)
kitty("focus-tab", "--match", f"window_id:{front}"), time.sleep(.5)
move(*REST), time.sleep(.1), move(*cross()), time.sleep(.25), click()
until("it asked about something you looked at", lambda: tab not in tabs())
print("ok  a command that ended in a hidden tab asks until you have looked", flush=True)
move(*REST)

# the compact bar, and a busy agent: it has no room for the one-line question, and once said nothing at all (right-click, Close)
agent = ["bash", "-c", "printf '\\033[?25l\\n  * Thinking (esc to interrupt)\\n'; exec -a claude sleep 600"]
move(*(round(v * scale) for v in (23, 22))), click(), time.sleep(.8)
for door, act in (("the menu", by_menu), ("a middle click", lambda: (move(*middle()), time.sleep(.25), click(2))), ("ctrl+shift+q", lambda: key("ctrl+shift+q"))):
    wid, tab = new_tab(agent)
    act()
    until(f"compact, {door}: no question", lambda: active() != wid)
    settle(.2)
    assert said() == ["Close Claude Code?", "Claude Code is working.\nEnds after 30 seconds unless undone."], (door, said())
    under_row(f"compact, {door}")
    subprocess.run(["import", "-window", "root", out / f"{theme}-ask-compact.png"], check=True)
    move(*button(card(), "no")), time.sleep(.1), click()
    until(f"compact, {door}: Cancel did not give the pane back", lambda: active() == wid)
    assert tab in tabs(), f"compact, {door}: Cancel closed it"
    act()
    until(f"compact, {door}: no second question", lambda: active() != wid)
    settle(.2)
    move(*button(card(), "yes")), time.sleep(.1), click()
    until(f"compact, {door}: Close did not close", lambda: tab not in tabs())
    print(f"ok  compact bar, a working agent: {door} asks under the row, Cancel keeps, Close closes", flush=True)
move(*(round(v * scale) for v in (23, 22))), click(), time.sleep(.8)
move(*REST)
wid, tab = new_tab()

# the menu lies over the strip where the sidebar hides the pane headers' pixels: closing it must never show them, not for one frame
last = lambda: (seen := list(swaps())) and seen[-1][1]                                # noqa: E731
for turn in range(8):
    frames.unlink(missing_ok=True), frames.touch()
    record.touch()
    move(*middle())
    until("the row did not answer the pointer", last)
    settle(.15)
    row = last()
    click(3)
    until("the menu did not open", lambda: box(row, last()))
    settle(.15)
    menu, at = last(), key("Escape")
    until("the menu did not close", lambda: box(menu, last()))                       # a busy machine shows the same picture again first
    settle(.25)
    record.unlink()
    seen = list(swaps())
    closed = seen[-1][1]
    assert not box(row, closed), f"closing the menu left something (turn {turn}), at {box(row, closed)}"
    wrong = [p for t, p in seen if t >= at and not same(p, menu) and not same(p, closed)]
    if wrong:
        wrong[0].convert("RGB").save(out / f"{theme}-menu-close-wrong.png")
    assert not wrong, f"closing the menu showed something else for {len(wrong)} swaps (turn {turn}), at {box(wrong[0], closed)}"
    move(*REST)
    settle(.1)
print("ok  the menu goes in one step, 8 times")

# another row's right click while a menu is open: that row's menu now, so Close is about that tab; and a question takes no right click.
# From the lower row to the upper one: a menu opens below the pointer and covers the rows there.
upper = next(t for t in reversed(B["spots"]()["tabs"]) if t["id"] != tab and t["bottom"] < middle()[1])
move(*middle()), time.sleep(.2), click(3)
until("no menu on the lower row", lambda: active() != wid and card())
time.sleep(.3)
x, y = upper["row"]
move(x, y), time.sleep(.2), click(3)
until("the menu did not move to the upper row", lambda: card() and abs(card()[1] - y) <= 4 * scale)
time.sleep(.2)
assert abs(card()[0] - x) <= 4 * scale, (card(), x, y)
menu = B["spots"]()["menu"]
_, top, _, bottom, _ = menu["hits"][menu["labels"].index("Close")]
move(x + 60 * scale, y + (top + bottom) / 2), time.sleep(.2), click()
until("Close in the second menu asked nothing", lambda: active() != wid and said())
settle(.2)
assert abs(card()[1] - upper["bottom"] - 4 * scale) <= 1, ("the question is not about the upper row", card(), upper)
for at in (button(card(), "yes"), button(card(), "no"), middle()):
    move(*at), time.sleep(.1), click(3), time.sleep(.2)
    assert said() and {tab, upper["id"]} <= set(tabs()), "a right click answered the question"
key("n")
until("n did not close the question", lambda: not card())
kitty("focus-tab", "--match", f"id:{tab}")                       # kitty's own close_tab went to the tab it asked about
until("the keyboard did not come back", lambda: active() == wid)
move(*middle()), time.sleep(.2), click(3)
until("no menu on the lower row", lambda: active() != wid)
move(*REST), time.sleep(.1), click(3)
until("a right click on the pane left the menu open", lambda: active() == wid)
print("ok  a right click takes the menu to that row, closes it over the pane, and never answers a question")

# a tab closed from outside while its question is open: the question goes too and the keyboard works again
key("F7")
until("no question", lambda: active() != wid)
kitty("close-tab", "--match", f"id:{tab}")
until("the tab did not close", lambda: tab not in tabs())
wid, tab = new_tab()
key("F8")                                                        # a pane, kitty's close_window_with_confirmation
until("the keyboard is still held by a card that is gone", lambda: active() != wid)
key("y")
until("the pane is still there", lambda: tab not in tabs())
print("PASS: the close question is one small card over the live pane, from every door, with keys and clicks")
