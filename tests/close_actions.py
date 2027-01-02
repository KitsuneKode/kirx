"""Real kitty regressions and bounded mixed actions, on the private display of smoke_undo."""
import os
import random
import subprocess
import time

from undo_rig import KIT, R, close, gone, kit, ls, pid_of, probe, rc, runs, tabs, undo, until


def x(*args):
    subprocess.run(["xdotool", *map(str, args)], check=True, timeout=5)


def check(k):
    state = probe(k)
    shown = [w[0] for tab in state["tabs"] for w in tab]
    # Held panes intentionally stay in window_id_map. Every ID must have exactly one owner.
    assert sorted(shown + state["held"]) == state["ids"], state
    assert set(state["grabs"]) <= set(shown), state
    return state


def expire(k):
    probe(k, "expire")
    until("held windows survived expiry", lambda: not (s := check(k))["held"] and not s["ending"])


def regressions(k, xid):
    # Shrink until the question's target row is out of view, then add a pane under it.
    for _ in range(7):
        last = rc(k, "launch", "--type=tab", "sleep", "600")
    x("windowsize", xid, 800, 550)
    target = str(tabs(k)[1][0])
    until("target row missing", lambda: probe(k, "anchor", target))
    probe(k, "ask", target)
    until("no question", lambda: check(k)["grabs"])
    for width, height in ((720, 400), (680, 300), (620, 260), (620, 262)):
        x("windowsize", xid, width, height)
        time.sleep(.2)
    until("row still visible", lambda: not probe(k, "anchor", target))
    until("layout stuck under question", lambda: check(k)["tabs"][-1][0][3] <= 620)
    pane = int(rc(k, "launch", "--keep-focus", "sleep", "600"))
    split = check(k)["tabs"][-1]
    assert any(w == pane and left < right and top < bottom for w, left, top, right, bottom in split), split
    x("key", "Escape")
    until("question stayed", lambda: not check(k)["grabs"])
    close(k, "tab", last)
    undo(k, last)
    assert [int(last), pane] in [ws for _, _, ws in tabs(k)], tabs(k)
    x("windowsize", xid, 860, 560)

    # A held graphics screen and a menu when the second OS window goes away.
    other = rc(k, "launch", "--type=os-window", "sh")
    until("second OS window", lambda: len(ls(k)) == 2)
    x("windowfocus", "--sync", ls(k)[1]["platform_window_id"])
    image = r"printf '\033_Ga=T,f=24,s=1,v=1,q=2;AAAA\033\\'; exec sleep 600"
    job = rc(k, "launch", "--type=tab", "--match", f"id:{other}", "sh", "-c", image)
    close(k, "tab", job)
    probe(k, "menu")
    until("no menu", lambda: check(k)["grabs"])
    rc(k, "action", "close_os_window")
    until("second OS window stayed", lambda: len(ls(k)) == 1)
    x("windowfocus", "--sync", xid)
    until("dead menu or held entry", lambda: not (s := check(k))["grabs"] and not s["ending"])
    print("ok  question resized, split restored, menu and held screen released", flush=True)


def docks(k):
    """kitty's dock panes (0.51.1) lie outside the tab's ordinary groups: a dock closes alone, and a pane with docks the ordinary way, with them."""
    for panes in (1, 2):
        owner = rc(k, "launch", "--type=tab", "sleep", "600")
        rest = [int(rc(k, "launch", "--keep-focus", "sleep", "600")) for _ in range(panes - 1)]
        dock = rc(k, "launch", "--type=window-dock", "--dock-edge=bottom", "--dock-size=3", "sleep", "600")
        pid, mine = pid_of(k, dock), pid_of(k, owner)
        close(k, "window", dock)
        gone(time.monotonic(), [pid], f"a dock of a tab with {panes} panes", 3)
        assert sorted([int(owner), *rest]) in [sorted(ws) for _, _, ws in tabs(k)] and runs(mine) and not check(k)["held"], (tabs(k), probe(k))
        if not rest:
            rc(k, "close-tab", "--match", f"window_id:{owner}")
            continue
        dock = rc(k, "launch", "--type=window-dock", "--match", f"window_id:{owner}", "--next-to", f"id:{owner}", "sleep", "600")
        pid = pid_of(k, dock)
        close(k, "window", owner)
        gone(time.monotonic(), [mine, pid], "a pane and its dock", 3)
        assert rest in [ws for _, _, ws in tabs(k)] and not check(k)["held"], (tabs(k), probe(k))
    # The whole tab takes its docks along, and brings them back.
    tab_dock = rc(k, "launch", "--type=tab-dock", "sleep", "600")
    mine = [*rest, int(tab_dock)]
    pids = [pid_of(k, w) for w in mine]
    close(k, "tab", rest[0])
    undo(k, rest[0])
    assert sorted(mine) in [sorted(ws) for _, _, ws in tabs(k)] and [pid_of(k, w) for w in mine] == pids, tabs(k)
    close(k, "tab", rest[0])
    expire(k)
    gone(time.monotonic(), pids, "a kept tab and its dock", 3)
    # `kirx worktree put-away` ends one pane of a kept tab: its dock goes with it, and the other pane still comes back.
    owner = rc(k, "launch", "--type=tab", "sleep", "600")
    other = rc(k, "launch", "--keep-focus", "sleep", "600")
    dock = rc(k, "launch", "--type=window-dock", "--match", f"window_id:{owner}", "--next-to", f"id:{owner}", "sleep", "600")
    ends, stays = [pid_of(k, owner), pid_of(k, dock)], pid_of(k, other)
    close(k, "tab", owner)
    assert rc(k, "kitten", f"{KIT}/focus-kit.py", "end", owner, str(ends[0])) == owner
    gone(time.monotonic(), ends, "a pane of a kept tab and its dock", 3)
    until("kitty has not let go of them", lambda: not {int(owner), int(dock)} & set(check(k)["held"]))      # until then an undo is refused
    undo(k, other)
    assert [int(other)] in [ws for _, _, ws in tabs(k)] and pid_of(k, other) == stays and not check(k)["held"], (tabs(k), probe(k))
    rc(k, "close-tab", "--match", f"window_id:{other}")
    print("ok  docks: one closes alone, a pane takes its own along, a tab keeps them, and one pane of a kept tab can end", flush=True)


def mixed(k, xid, seed):
    rng = random.Random(seed)
    for action in rng.choices("tab pane pane close tab-close undo undo ask menu resize script expire reload".split(), k=20):
        rows = ls(k)[0]["tabs"]
        # Kitty reports an active pane for *each* tab of the focused OS window.
        focused = [w["id"] for t in rows if t["is_focused"] for w in t["windows"] if w["is_active"]]
        assert focused == [check(k)["active"]], (seed, action, focused)
        if len(rows) == 1 or action == "tab":
            rc(k, "launch", "--type=tab", "sleep", "600")
        else:
            tab = rng.choice(rows[1:])  # never close the probe pane
            wid = rng.choice(tab["windows"])["id"]
            rc(k, "focus-window", "--match", f"id:{wid}")
            if action == "pane":
                rc(k, "launch", "--location=" + rng.choice(("vsplit", "hsplit")), "sleep", "600")
            elif action in ("close", "tab-close"):
                close(k, "tab" if action == "tab-close" else "window", wid)
            elif action == "undo":
                kit(k, "focus-kit.py", "undo")
            elif action in ("menu", "ask"):
                probe(k, action, str(tab["id"]))
                until(f"no {action}", lambda: check(k)["grabs"])
                x("windowsize", xid, rng.randrange(580, 890), rng.randrange(250, 580))
                x("key", "Escape")
                until("input still captured", lambda: not check(k)["grabs"])
            elif action == "resize":
                x("windowsize", xid, rng.randrange(580, 890), rng.randrange(250, 580))
            elif action == "script":
                rc(k, "close-window", "--match", f"id:{wid}")
                until("script close", lambda: wid not in check(k)["ids"])
            elif action == "reload":
                rc(k, "load-config")
            elif action == "expire":
                expire(k)
        check(k)
    expire(k)
    print(f"ok  seed {seed}", flush=True)


def main():
    for cards in ("off", "on"):
        k = R.start(cards, True, "tab_bar_edge left\ntab_bar_min_tabs 1\nenabled_layouts splits,stack\n",
                    {"KITTYMUX_PXBAR": "on", "KITTYMUX_CARDS": cards})
        (k["state"] / "closeguard-off").touch()
        if os.environ.get("SMOKE_UNDO_CONTROL"):
            (k["state"] / "undo-close-off").touch()
        xid = ls(k)[0]["platform_window_id"]
        x("windowfocus", "--sync", xid)
        until("pane card mode", lambda: (s := check(k))["drawn"] and s["cards"] == (cards == "on"), 15)
        print(f"pane cards {cards}", flush=True)
        docks(k)
        regressions(k, xid)
        for seed in range(1, 7):
            mixed(k, xid, seed)
        rc(k, "action", "quit")
        R.clean_exit(k["proc"])
        log = (R.home / cards / "log").read_text()
        assert "Traceback" not in log, log[-1800:]


if __name__ == "__main__":
    R.run_all(main)
