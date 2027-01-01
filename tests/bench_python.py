"""Synthetic next-port survey. Run with a release build of cards-encode and Cairo."""
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from unittest.mock import patch
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from types import SimpleNamespace

from bench_hooks import ROOT, fixture


def bench(name, fn, runs=100):
    values = []
    for i in range(runs + 3):
        t = perf_counter_ns()
        fn()
        if i >= 3:
            values.append((perf_counter_ns() - t) / 1e6)
    print(f"{name:32s} n={runs:3d} median {median(values):8.3f} ms", flush=True)


def survey(tmp):
    env = fixture(tmp)
    os.environ.update(env)
    for args in ("--version", f"target kitty:{os.getpid()}:1", "inbox --json", "activity --json", "sessions history --json",
                 "settings list", "hooks"):
        def run():
            p = subprocess.run([ROOT / "bin/kirx", *args.split()], env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=5)
            assert p.returncode == 0, (args.split()[0], p.returncode)
        bench("target by address" if args.startswith("target") else args, run, 30)

    sys.path.insert(0, str(ROOT / "python"))
    import kittymux_barpx as bar
    import kittymux_cardpx as card
    import kittymux_cards as atlas
    from kittymux_atlas import plan
    import kittymux_find as find
    import kittymux_groups as groups
    import kittymux_mcp as mcp
    import kittymux_paint as paint
    import kittymux_palette as palette
    import kittymux_state as state
    import kittymux_tabsnap as tabs
    from test_barpx import pal

    bench("MCP tabs, warm", lambda: mcp.tabs(Path(tmp)))
    rows = [groups.Row(i, f"Task {i}", "web", active=i == 1, state="working", mark="codex") for i in range(1, 9)]
    bench("group 8 rows", lambda: groups.group(rows))
    model, theme, resources = groups.group(rows), pal(), paint.Resources()
    surfaces = []

    def capture(surface, opaque):
        surfaces[:] = [surface]
        return b""

    bench("sidebar paint 280 x 900", lambda: bar.render(model, theme, 280, 900, resources=resources, encode=capture))
    bench("sidebar opaque PNG", lambda: bar._png(surfaces[0], True))
    panes = [(i, (280, i * 250, 1080, i * 250 + 250), i == 1, "Shell", "web", "") for i in range(4)]
    packing = plan(280, 900, 1120, 1, 1, len(panes))
    scene = (1, packing, panes, theme.bg, 1, 1120, theme.accent)
    if atlas.available():
        bench("4 headers + native atlas", lambda: atlas.encode(surfaces[0], scene, theme, resources, 1120, 1, {}))
        with patch.object(atlas, "encoder", lambda: lambda *args: 1):
            bench("4 headers without compression", lambda: atlas.encode(surfaces[0], scene, theme, resources, 1120, 1, {}))
    items = palette.from_tabs([dict(id=i, title=f"Editor {i}", project="web", marks=["codex"]) for i in range(16)])
    def draw_card():
        return card.render(items, "", 0, 0, theme, 1080, 900, 1, resources=resources, palette=True)

    bench("palette paint and PNG", draw_card)
    with patch.object(bar, "_png", lambda surface: capture(surface, False)):
        bench("palette paint only", draw_card)
    bench("palette transparent PNG", lambda: bar._png(surfaces[0]))
    screen = "Checking the files before proceeding.\n" * 39 + "• Working (2s • esc to interrupt)"
    bench("8 screen classifications", lambda: [state.classify_screen(screen) for _ in rows])
    bench("8 state decisions", lambda: [state.resolve({}, "codex", "working", 100, False) for _ in rows])
    specs = [dict(os_window_id=1, tabs=[dict(tab_id=i, title=f"Task {i}", windows=[dict(window_id=i, active=True)])
                                       for i in range(1, 9)])]
    bench("8 tabs unchanged publish", lambda: tabs.publish(tmp, os.getpid(), specs, 100.0))

    class Line(str):
        def last_char_has_wrapped_flag(self):
            return False

    line = Line("example build log " * 5)
    history = SimpleNamespace(count=20_000, line=lambda i: line)
    screen = SimpleNamespace(is_main_linebuf=lambda: True, historybuf=history, lines=40, columns=100,
                             scrolled_by=0, line=history.line)
    win = SimpleNamespace(id=1, tab_id=1, screen=screen)
    bench("Find capture 20k rows", lambda: find.Page(win), 30)
    page = find.Page(win)
    bench("Find absent query", lambda: find.search([page], "missing"))


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        survey(tmp)
