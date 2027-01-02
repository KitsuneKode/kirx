"""One selection for the GitHub matrix and local PR runs. Run from the repo root."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

VERSIONS = ("0.49.1", "0.49.2", "0.50.0", "0.51.1")
ENDS = VERSIONS[0], VERSIONS[-1]

# Seconds between PASS lines (successful 0.51.1 run 53081409605, rounded).
# The app budgets are estimates. Keep risk on PRs, not every variant of a feature.
# The last column says what the related rig in parentheses doesn't cover.
PR = {
    "install": 12,       # clean install, reinstall and uninstall (upgrade)
    "start": 12,         # built shaders are on at once, the compiler is not run (timers)
    "state": 16,         # screen verdicts and spinner cadence (inbox)
    "resources": 2,      # resource accounting for isolated pane processes (state)
    "scroll": 6,         # classify live output behind scrollback (state)
    "psp": 2,            # OSC relay and no-relay control (state)
    "resume": 23,        # agent-specific resume argv, pruning (exit_save)
    "socket": 11,        # printed escape cannot control kitty (workflows)
    "agent_panes": 15,   # companion ownership, focus, exit and redaction
    "spawn": 21,         # real spawn chords, picker, mute (panes)
    "inbox": 13,         # OSC 99 delivery, focus acknowledgement (state)
    "notices": 10,       # private notification bus, replacement and withdrawal (inbox)
    "pxbar": 20,         # picture hit map, folding, hidden ghosts (click)
    "topbar": 26,        # horizontal hover, paging and drag on both supported releases
    "card_clicks": 28,   # header press/drag, guarded close, PTY bytes (cards)
    "painter": 15,       # no cairo: kirX's own library, a new and a wrong build (reload)
    "compact": 20,       # narrow rail dwell, dismissal, drop and close (toggle)
    "frames": 60,        # one frame for a typed letter, by count (cost)
    "windows": 45,       # a window without the focus after a reload, and beside larger ones (cards)
    "toggle": 15,        # one visible change per sidebar click, steady text (above)
    "ask": 67,           # the close question from every door, keys and clicks (closeguard)
    "menus": 50,         # row, project, pane and sidebar targets, close and undo (ask)
    "again": 30,         # ten cards in a row from one waiting program (ask)
    "cards_ink": 20,     # contrast of dimmed panes, light and dark (cards)
    "fuzz": 60,          # seeded random use: pile-ups, leftovers, memory (above)
    "above": 58,         # bad intermediate swaps, reader and reload (palette)
    "cost": 45,          # pictures and publishes per action, by count (cards)
    "rest": 44,         # private memory, wake-ups and positive controls (cost)
    "exit": 40,          # what draws ends without a signal: kitty and the card (exit_save)
    "tabnav": 3,         # keyboard order follows grouped rows (panes)
    "native": 16,        # native divider pixels, cursor and fallback (resize)
    "panes": 27,         # numbers, zoom, equalize, scroll keys (pane_ux)
    "find": 41,          # search offsets, marker cleanup, reader loss (palette)
    "workflows": 3,      # two kitty instances, overlapping ids (socket)
    "reload": 14,        # repeated reload of stale helpers (upgrade)
    "upgrade": 13,       # whole old release, existing CLI link (reload)
    "answer": 7,         # reject changed permission before typing (inbox)
    "answers": 40,       # card allow, deny, reply, hook consent by effect (answer)
    "board": 4,          # one panel, one paste without Enter, and every agent in a saved session
    "actions": 12,       # approval, key, script input and cancellation (palette)
    "palette": 28,       # search, activation, hostile payloads (above)
    "projects": 11,      # save, reuse and rebuild splits (resume)
    "closeguard": 40,    # key confirmation, held keys, lapse, disable (card_clicks)
    "ending": 30,        # leftovers of a closed pane, detached work survives (closeguard)
    "close_actions": 45, # disappearing row, menu teardown and mixed close sequences (undo)
    "rail_windows": 45,  # one rail width shared by OS windows with different fonts (compact)
    "undo": 35,          # the same program back in the same place, every way it ends (ending)
    "exit_save": 4,      # quit before autosave settles (resume)
    "workflow_argv": 7,  # newline paths and stale owners (workflows)
    "focus": 7,          # history and reopen in original cwd (panes)
    "apps": 30,          # real TUIs, mouse, resize, alternate screen (panes)
}
FULL = {
    "drag": 26,          # reorder tabs with pointer (card_clicks drags panes)
    "changes": 21,       # baseline excludes pre-existing edits (fanout)
    "fanout": 6,         # parallel agents in independent worktrees (spawn)
    "click": 25,         # slow, shaky and middle clicks (pxbar)
    "cards": 51,         # 1–8 pane grid and border pixels during resize (above)
    "place": 9,          # same-name worktree disambiguation (titles)
    "resize": 29,        # fast pointer burst reflows every tab (native)
    "demo": 5,           # showcase fixtures actually open (install)
    "keys": 7,           # key overlay closes in one press, no stack (palette)
    "openref": 10,       # file:line click reaches editor (apps)
    "extras": 2,         # private screenshot PNG (openref)
    "timers": 61,        # timer-removal crash control, heartbeat (reload)
    "legacy_socket": 26, # old socket path and stale link pruning (socket)
    "prompts": 41,       # non-agent sudo, ssh and pacman (inbox)
    "titles": 41,        # hostile, restored and cleared tab titles (place)
    "panetitle": 25,     # active header weight, branch and rename (titles)
    "pane_ux": 11,       # native controls, persistent usage/agents (panes)
    "tabsnap": 6,        # external bar snapshot and client death (state)
    "join": 35,          # merged layout and rejected input (panes)
    "join_ui": 22,       # picker filtering and pointer safety (join)
    "float": 6,          # minimize, restore and return home (card_clicks)
    "themes": 8,         # live colours, persistence and reset (palette)
    "goto": 8,           # drill down and cd in origin (palette)
    "agents": 30,        # pinned logged-out first screens (state)
    # Zero in this run: the hosted image lacks Rex. Report skips explicitly.
    "rexattach": 0,      # second client resizes a live PTY (conformance)
    "rexclient": 0,      # reconnect after kitty dies (rexattach)
    "rexsessions": 0,    # undo, bookmark, same PID after close (resume)
    "rexremote": 0,      # a remote row opens on its own server (rexclient)
    "rexlost": 0,        # a silent line, and the way back (rexattach)
    "kept": 0,           # killed, closed, Rex restarted, gone, rebooted (rexclient)
    "ports": 0,          # forward lifecycle across namespaces (rexattach)
}
OPTIONAL = {"rexattach", "rexclient", "rexsessions", "rexremote", "rexlost", "kept", "ports"}
PICTURES = re.compile(r"\bkittymux_(?:paint|askpx|question|barpx|cardpx|findpx|cards|rail|pxbar|findview|topbar|tabhover)\b")
NEWEST = {"compact", "rail_windows", "close_actions", "card_clicks", "above", "ask", "menus", "again", "fuzz", "cost", "frames", "cards", "cards_ink", "windows", "toggle", "agents", "rest"}
SINCE_492 = {"start", "panetitle", "native", "demo", "openref", "extras"}


def shards(version, full):
    weights = PR | FULL if full else PR
    selected = set(weights)
    if version != VERSIONS[-1]:
        selected -= NEWEST
    if version == VERSIONS[0]:
        selected -= SINCE_492
    count = 5 if full else (4 if version == VERSIONS[-1] else 3)
    bins = [[] for _ in range(count)]
    for name in sorted(selected, key=lambda n: (-weights[n], n)):
        min(bins, key=lambda group: sum(weights[n] for n in group)).append(name)
    return bins


def matrix(full):
    return [{"kitty": version, "shard": i, "agents": "agents" in names,
             "cargo": bool(set(names) & {"compact", "rail_windows", "close_actions", "card_clicks", "cards", "cards_ink", "windows", "toggle", "above", "ask", "menus", "again", "fuzz", "cost", "frames", "start", "rest", "topbar", "painter"})}
            for version in (VERSIONS if full else ENDS)
            for i, names in enumerate(shards(version, full))]


def display(version, full, shard):
    actual = subprocess.check_output(["kitty", "--version"], text=True).split()[1]
    if version != actual:
        raise SystemExit(f"expected kitty {version}, got {actual}")
    for name in shards(version, full)[shard]:
        script = "test_install" if name == "install" else f"smoke_{name}"
        print(f"::group::{script}", flush=True)
        start = time.monotonic()
        result = subprocess.run(["flock", "-o", "/tmp/kirx-rigs.lock", "bash", f"tests/{script}.sh"],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        print(result.stdout, end="")
        print(f"::endgroup::\n{script} {time.monotonic()-start:.1f}s", flush=True)
        result.check_returncode()
        if any(line.startswith("SKIP:") for line in result.stdout.splitlines()):
            if name not in OPTIONAL:
                raise SystemExit(f"{script} unexpectedly skipped")
            print(f"::warning::{script} needs an external Rex installation")


def units(index):
    # Keep whole modules together (module fixtures and cleanup). Match discover's test*.py.
    names = sorted(p.stem for p in Path("tests").glob("test*.py"))
    mine = names[index::3]
    subprocess.run([sys.executable, "-m", "unittest", *[f"tests.{n}" for n in mine]], check=True)
    # Default (`auto`) draws with kirX's own painter once built. Run drawing tests once more with Cairo so both stay covered.
    drawing = [n for n in mine if PICTURES.search(Path("tests", n + ".py").read_text(encoding="utf-8"))]
    print("with Cairo painter:", *drawing, flush=True)
    subprocess.run([sys.executable, "-m", "unittest", *[f"tests.{n}" for n in drawing]], check=True, env=os.environ | {"KITTYMUX_PAINTER": "cairo"})


def local():
    subprocess.run(["gitleaks", "git", "--redact"], check=True)
    subprocess.run(["bash", "tools/ci-fast.sh", "lint"], check=True)
    subprocess.run(["bash", "tools/ci-fast.sh", "rust"], check=True)
    for i in range(3):
        units(i)
    os.environ["CI"] = "true"
    path = os.environ["PATH"]
    for version in ENDS:
        directory = os.environ.get("KITTY_" + version.replace(".", "_"))
        os.environ["PATH"] = f"{directory}:{path}" if directory else path
        for i in range(len(shards(version, False))):
            display(version, False, i)


if __name__ == "__main__":
    os.environ["REX_AUTOSTART"] = "0"
    match sys.argv[1:]:
        case ["matrix", event]:
            full = event != "pull_request"
            print("versions=" + json.dumps(VERSIONS if full else ENDS))
            print("jobs=" + json.dumps(matrix(full)))
        case ["unit", index]:
            units(int(index))
        case ["display", version, event, index]:
            display(version, event != "pull_request", int(index))
        case ["pr"]:
            local()
        case _:
            raise SystemExit("usage: python3 tools/ci.py pr")
