"""Real kitty regressions and bounded mixed actions, on the private display of smoke_undo."""
import random
import subprocess
import time

from undo_rig import R, close, kit, ls, probe, rc, tabs, undo, until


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
        xid = ls(k)[0]["platform_window_id"]
        x("windowfocus", "--sync", xid)
        until("pane card mode", lambda: (s := check(k))["drawn"] and s["cards"] == (cards == "on"), 15)
        print(f"pane cards {cards}", flush=True)
        regressions(k, xid)
        for seed in range(1, 7):
            mixed(k, xid, seed)
        rc(k, "action", "quit")
        R.clean_exit(k["proc"])
        log = (R.home / cards / "log").read_text()
        assert "Traceback" not in log, log[-1800:]


if __name__ == "__main__":
    R.run_all(main)
