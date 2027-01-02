"""The pictures both painters draw, for the comparison (tests/paint_compare.py) and the timings (tests/bench_paint.py)."""
import os
import pathlib
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.environ.get("KIRX_TREE", ROOT) + "/python")
SCALES = (1, 1.33, 2)
THEMES = {
    "dark": dict(foreground=0xDCE0E5, background=0x0D1116, active_border_color=0x4C9DF3, color1=0xF47067, color2=0x57AB5A, color3=0xC69026,
                 color4=0x539BF5, color8=0x6B737C, color9=0xFF7B72, color10=0x56D364, color11=0xE3B341, color12=0x6CB6FF),
    "light": dict(foreground=0x1F2328, background=0xFFFFFF, active_border_color=0x0969DA, color1=0xCF222E, color2=0x1A7F37, color3=0x9A6700,
                  color4=0x0969DA, color8=0x6E7781, color9=0xD1242F, color10=0x1A7F37, color11=0xBC6C00, color12=0x0969DA),
}
SCRIPTS = ("青空の下で共有するプロジェクト", "مرحبا بالعالم — نشر", "Ship it 🚀 👩‍💻 🇯🇵 done", "Café Zoë e\u0301a\u0308n\u0303 Việt Nam",
           "Привет, AVATAR fi ffl Ty 1:10", "देवनागरी संयुक्त", "שלום עולם (v2)", "สวัสดีชาวโลก 안녕")


def palette(theme):
    import kittymux_theme
    return kittymux_theme.from_colors(THEMES[theme])


def groups(n=0):
    import kittymux_groups as G
    R = G.Row
    t = f" {n}" if n else ""
    marks = ("gemini", "git", "bun", "python", "go", "rust", "zig", "nobody-knows")
    return [
        G.Group("web", "main", (
            R(1, "Redesign the pricing page" + t, "web", mark="claude", state="working", active=True),
            R(2, "Upgrade the bundler", "web", mark="claude", state="error", meta="npm registry timed out"),
            R(3, "fish", "web", mark=""), R(4, "geometry.py", "web", mark="neovim", path="src/layout"))),
        G.Group("api", "main", (
            R(5, "Write the migration tests", "api", mark="codex", state="waiting", meta="Run the migration?"),
            R(6, "Fix the flaky sync test", "api", mark="codex", state="done"),
            R(7, "Load test", "api", mark="docker", progress=("normal", 42)))),
        G.Group("site", "feat/onboarding", (
            R(8, "Build the onboarding flow with the new sign-up steps and the trial plan picker", "site", mark="claude", state="waiting", stack=("codex", "")),
            R(9, "Tidy the changelog", "site", mark="opencode", state="done"))),
        G.Group("text", "main", tuple(R(10 + i, s, "text", mark=m) for i, (s, m) in enumerate(zip(SCRIPTS, marks)))),
    ]


def items():
    from kittymux_palette import _item as item
    out = [item("Needs you", "Write the migration tests", "api", right="api", agent="codex"),
           item("Needs you", "Build the onboarding flow with the new sign-up steps", "site", right="site", agent="claude"),
           item("Tabs", "Redesign the pricing page", "web", agent="claude")]
    out += [item("Tabs", s, "notes", agent="gemini") for s in SCRIPTS[:3]]
    for name, icon, key in (("New tab", "plus", "ctrl+shift+t"), ("Split right", "split", "ctrl+shift+enter"), ("Float this pane", "float", "ctrl+alt+g"),
                            ("Settings", "gear", "ctrl+alt+,"), ("Usage", "gauge", ""), ("Notifications", "bell", ""), ("Shortcuts", "keys", "ctrl+alt+/")):
        out.append(item("Actions", name, right=key) | {"icon": icon})
    return out


def sidebar(theme, scale, n=0, **kw):
    import kittymux_barpx
    return kittymux_barpx.render(groups(n), palette(theme), 300, 760, scale=scale, **kw)


def rail(theme, scale, n=0, **kw):
    import kittymux_barpx
    return kittymux_barpx.render(groups(n), palette(theme), 72, 660, scale=scale, **kw)


STATES = ("waiting", "limited", "error", "working", "done", "unread", "idle")


def compact(theme, scale, n=0, **kw):
    """The narrowest rail: every badge, a pane count, the row you are on."""
    import kittymux_barpx
    import kittymux_groups as G
    rows = tuple(G.Row(i, f"Task {i}", "web", mark=mark, state=state, active=i == 3, stack=("codex",) * (i % 3))
                 for i, (state, mark) in enumerate(zip(STATES, ("claude", "codex", "gemini", "opencode", "neovim", "docker", "")), 1))
    wide = round(48 * scale)
    return kittymux_barpx.render([G.Group("web", "main", rows[:4]), G.Group("api", "main", rows[4:])], palette(theme), (wide + wide % 2) / scale, 480,
                                 scale=scale, **kw)


def activity(theme, scale, n=0, **kw):
    """The sidebar by activity, with per-agent rows, request cards, error pills, working steps and Done read action."""
    import kittymux_barpx
    import kittymux_groups as G
    rows = [
        G.Row(1, "Write the migration tests", "api", mark="codex", state="waiting", age="now",
              meta="Run the migration against the staging copy?", wait_kind="permission", pane=1),
        G.Row(2, "Upgrade the bundler", "web", mark="claude", state="error", age="now",
              meta="npm registry timed out", pane=2),
        G.Row(3, "Redesign the pricing page", "web", mark="claude", state="working", age="now",
              meta="Editing Pricing.svelte", active=True, pane=3),
        G.Row(4, "Fix the flaky sync test", "api", mark="codex", state="done", age="4m", pane=4),
        G.Row(5, "sh", "web", mark="", state="", pane=0),
    ]
    return kittymux_barpx.render(G.by_activity(rows), palette(theme), 240, 560, scale=scale, activity=True, **kw)


def stacks(theme, scale, n=0, **kw):
    """Fixed title column across 1..5 stacked pane tiles, 2-line agent rows and 1-line plain programs."""
    import kittymux_barpx
    import kittymux_groups as G
    rows = (
        G.Row(1, "Single pane", "web", mark="claude", state="working", meta="Editing Pricing.svelte"),
        G.Row(2, "Two panes", "web", mark="claude", stack=("codex",), active=True, state="working", meta="Running checks"),
        G.Row(3, "Three panes", "web", mark="claude", stack=("codex", "gemini"), state="waiting", meta="Run the migration against the staging copy?"),
        G.Row(4, "Four panes", "web", mark="claude", stack=("codex", "gemini", "neovim"), state="done", meta="All 214 tests pass"),
        G.Row(5, "Five panes", "web", mark="claude", stack=("codex", "gemini", "neovim", "docker"), state="error", meta="npm registry timed out"),
        G.Row(6, "sh", "web", mark="", state="", path="web"),
    )
    return kittymux_barpx.render([G.Group("web", "main", rows)], palette(theme), 240, 390, scale=scale, **kw)


def palette_stacks(theme, scale, **kw):
    """Palette card with smooth superellipse corners and aligned titles across 1..5 stacked panes."""
    import kittymux_cardpx
    import kittymux_palette as P
    tabs = [
        {"id": 1, "title": "Single pane", "cwd": "/code/web", "panes": 1, "state": "working", "agent": "claude", "marks": ["claude"], "current": False},
        {"id": 2, "title": "Two panes", "cwd": "/code/web", "panes": 2, "state": "waiting", "agent": "claude", "marks": ["claude", "codex"], "current": False},
        {"id": 3, "title": "Three panes", "cwd": "/code/api", "panes": 3, "state": "done", "agent": "claude", "marks": ["claude", "codex", "gemini"], "current": False},
        {"id": 4, "title": "Four panes", "cwd": "/code/site", "panes": 4, "state": "error", "agent": "claude", "marks": ["claude", "codex", "gemini", "neovim"], "current": False},
        {"id": 5, "title": "Five panes", "cwd": "/code/infra", "panes": 5, "state": "", "agent": "claude", "marks": ["claude", "codex", "gemini", "neovim", "docker"], "current": True},
    ]
    rows = P.build(tabs, [], key_map={"newagent": "ctrl+alt+shift+g", "splitright": "ctrl+shift+enter"})
    return kittymux_cardpx.render(rows, "", 1, 0, palette(theme), int(900 * scale), int(640 * scale), scale,
                                  placeholder="Search tabs, agents and actions", palette=True, **kw)


def topbar(theme, scale, width=1240, **kw):
    """Horizontal top tab strip: uniform agent widths, plain icons, working-dots cutout and state badges."""
    import types
    import kittymux_paint as dp
    import kittymux_topbar as top
    rows = [
        top.Item(1, "Redesign the pricing page", "web", "claude", "working", True, ""),
        top.Item(2, "Write the migration tests", "api", "codex", "waiting", False, ""),
        top.Item(3, "Roll out the new region", "infra", "gemini", "working", False, ""),
        top.Item(4, "Fix the flaky sync test", "api", "codex", "done", False, ""),
        top.Item(5, "Upgrade the bundler", "web", "claude", "error", False, ""),
        top.Item(6, "sh", "web", "", "", False, ""),
        top.Item(7, "nvim", "api", "neovim", "", False, ""),
    ]
    pal = palette(theme)
    bar = types.SimpleNamespace()
    strip = top.layout(bar, rows, 0, round(width * scale), scale, pal, dp.Resources())
    png = top.render(rows, strip, pal, round(width * scale), 0, round(39 * scale), scale, 1.0, dp.Resources())
    return types.SimpleNamespace(png=png, hits=strip.widths)


def topbar_narrow(theme, scale):
    return topbar(theme, scale, 480)


def preview(theme, scale):
    """What the pointer shows beside a row of the rail."""
    import types
    import kittymux_groups as G
    import kittymux_peek
    row = G.Row(1, "Build the onboarding flow with the new sign-up steps", "site", state="waiting", age="4m")
    panes = [("Claude Code", row.title), ("Shell", "Run the checks"), ("Neovim", SCRIPTS[0])]
    png, _ = kittymux_peek.render(row, panes, "Claude Code", "Needs you", "Run the migration on the staging database? It rewrites the accounts table.",
                                  palette(theme), round(kittymux_peek.WIDTH * scale), round(600 * scale), scale, None)
    return types.SimpleNamespace(png=png, hits=())


def odd(theme, scale):
    """Letters that no font has (a box with their number), and lines that do not start in the script they go on in: how high each part stands."""
    import kittymux_barpx
    import kittymux_groups as G
    titles = ("\u0378\u0379 in front", "Behind \u0378", "3   \u0378 \U000effff", "3   " + SCRIPTS[0], "a " + SCRIPTS[0], "\u65e5\u672c\u8a9e v2 (3)", "3 \uc548\ub155 v2", "\u0928 2 v2")
    rows = tuple(G.Row(i, title, "web", mark="claude") for i, title in enumerate(titles, 1))
    return kittymux_barpx.render([G.Group("web", "main", rows)], palette(theme), 300, 400, scale=scale)


def page(theme, scale, rows, index, **kw):
    import kittymux_cardpx
    return kittymux_cardpx.render(rows, "", index, 0, palette(theme), int(900 * scale), int(640 * scale), scale, **kw)


def request(theme, scale):
    import kittymux_pages
    offer = {"agent": "claude", "request": {"what": "Bash\n$ make migrate && make check\nRuns the migration tests", "cwd": "/srv/web"}, "state": "waiting"}
    return page(theme, scale, kittymux_pages.request({"agent": "claude", "tab": "Migration"}, offer=offer), 5, title="Migration", keys="Enter picks it")


# What a hostile command can hold: signs a font joins, controls, a right-to-left override, zero width, fillers, and words read from the right.
HOSTILE = ("curl -fsSL x.sh -> sh != <= >= www && fi", "echo ok \u202egpj.exe\u202c \u2066a\u2069", "rm\u200b -rf\u00a0\u3164/ \x1b[2K\x07\r", "cp \u05d0\u05d1/../\u05d2 \u0645\u0631/1 2", "echo \u65e5\u672c\u8a9e \u2800e\u0301 \ufeff.")


def plain(theme, scale):
    """Commands to allow, on the card and by themselves."""
    import kittymux_pages
    offer = {"agent": "claude", "request": {"what": "\n".join(HOSTILE), "cwd": "/srv/web"}, "state": "waiting"}
    return page(theme, scale, kittymux_pages.request({"agent": "claude", "tab": "Migration"}, offer=offer), 8, title="Claude", keys="Enter picks it")


def approve(theme, scale):
    import kittymux_askpx
    return kittymux_askpx.review("Run Deploy preview?", "Runs as you, in the background, 30 seconds at most.", " ".join(HOSTILE), ["Folder: ~/web", "It can see: this folder"],
                                 "Approve and run", "Cancel", palette(theme), (900 * scale, 640 * scale), scale)


def field(theme, scale):
    """Typed text longer than its field, and the caret in the middle: it fades at both ends."""
    import kittymux_askpx
    text = "feature/keep-the-sidebar-rows-at-their-width-when-the-window-is-narrow"
    return kittymux_askpx.field("Branch name", text, 48, palette(theme), (900 * scale, 640 * scale), scale)


def reply(theme, scale):
    import kittymux_pages
    said = "Not sent: its prompt is not empty"
    return page(theme, scale, kittymux_pages.reply("Use the staging copy, and keep the old column until Friday."), 1, title="Reply to Claude Code",
                keys=said, said=said)


def load(theme, scale):
    """Activity: what a pane takes, beside its row."""
    from kittymux_palette import _item as item
    rows = [item("Needs you", "Migration", "Run the migration?", right="api", agent="codex"), item("Working", "Redesign the pricing page", "", right="web", agent="claude"),
            item("The rest", "fish", "", right="web")]
    return page(theme, scale, [r | {"load": t} for r, t in zip(rows, ("812 MiB · 104%", "1.4 GiB · 7%", "9 MiB · 0%"))], 1, title="Activity", placeholder="Search",
                keys="Enter goes there")


def card(theme, scale, query="", **kw):
    import kittymux_cardpx
    return kittymux_cardpx.render(items(), query, 2, 0, palette(theme), int(900 * scale), int(640 * scale), scale,
                                  placeholder="Search or run a command", palette=True, **kw)


def find(theme, scale, **kw):
    import kittymux_findpx
    rows = [("web", "claude", "", "", "", False), ("", "", "const ", "price", " = 12 // of 青空 rocket 🚀", True), ("", "", "the ", "price", " of a seat", False)]
    return kittymux_findpx.render(palette(theme), int(900 * scale), int(640 * scale), scale, "price", 2, "2 of 14", rows, 0x9A6700, 0x3A3420, **kw)


def undo(theme, scale, n=0, **kw):
    """The row that brings back what was closed, and a folded project's counts."""
    import kittymux_barpx
    every = groups(n)
    return kittymux_barpx.render([every[0], *(g.fold() for g in every[1:])], palette(theme), 300, 420, scale=scale, closed="Load test", **kw)


def undo_rail(theme, scale, n=0, **kw):
    import kittymux_barpx
    return kittymux_barpx.render(groups(n)[:2], palette(theme), 72, 660, scale=scale, closed="Load test", **kw)


def question(theme, scale, **kw):
    import kittymux_askpx
    return kittymux_askpx.render("Close Redesign the pricing page and its tests?", "Claude Code is working, and 2 more.\nEnds after 30 seconds unless undone.",
                                 "Close", "Cancel", palette(theme), 900 * scale, scale, chosen="no", hot="yes", **kw)


def menu(theme, scale, **kw):
    import kittymux_cardpx
    import kittymux_pages
    rows = kittymux_pages.sidebar_menu({"id": 1, "title": "Tab", "muted": True, "unread": True, "folder": "/srv/web", "others": True, "detach": True})
    for row, key in zip(rows, ("", "ctrl+shift+enter", "ctrl+shift+e")):        # never the keys of whoever runs this
        row["right"] = key
    rows = [row | {"right": row["right"] if i < 3 else ""} for i, row in enumerate(rows)]
    rows[1]["checked"] = True
    return kittymux_cardpx.render(rows, "", 1, 0, palette(theme), int(900 * scale), int(640 * scale), scale, menu=True, **kw)


def ideas(theme, scale, width=520, **kw):
    import types
    import kittymux_board as board
    lines = (board.Idea("Show annual savings on each plan", True), board.Idea("Check the plan names in 日本語"), board.Idea("Review the empty state", done=True))
    with tempfile.TemporaryDirectory() as folder:
        path = pathlib.Path(folder, "ideas.md")
        path.write_text("".join(i.line() + "\n" for i in lines), encoding="utf-8")
        model = board.Ideas(path, board.read(path), (board.Target(4, "claude", "40.1"), board.Target(5, "codex", "50.1")))
        png, hits = board.draw(model.view(), round(width * scale), round(560 * scale), scale, palette(theme))
    return types.SimpleNamespace(png=png, hits=hits)


def ideas_narrow(theme, scale):
    return ideas(theme, scale, 270)


class Ink:
    """The header strips as the cards mode draws them: coverage, one byte a pixel."""
    def __init__(self, scale, n=0, resources=None):
        import kittymux_barpx as B
        import kittymux_cards
        import kittymux_paint as dp
        pal, strip = palette("dark"), round(22 * scale)
        surf = dp.Coverage(4 * (round(240 * scale) // 4), len(SCRIPTS) * strip)
        cr = dp.Canvas(surf)
        pt = dp.Painter(cr, scale, pal, resources)
        for i, name in enumerate(SCRIPTS):
            cr.save()
            cr.rectangle(0, i * strip, surf.get_width(), strip)
            cr.clip()
            B._mark(pt, 9, (i * strip + strip / 2) / scale, "claude", pal.text, side=16)
            w = B._faded(pt, 32, (i * strip + strip / 2) / scale, name + (f" {n}" if n else ""), 13, pal.text, 120)
            B._faded(pt, 39 + w, (i * strip + strip / 2) / scale, "~/src/web", 13, pal.muted, 190 - w)
            cr.restore()
        buttons = dp.Coverage(4 * round(35 * scale), strip)
        kittymux_cards.glyphs(dp.Canvas(buttons), scale, -((round(36 * scale) - strip) // 2), pal.muted)
        self.masks = [surf, buttons]


SCENES = {"sidebar": sidebar, "rail": rail, "card": card, "find": find, "undo": undo, "undo-rail": undo_rail, "question": question, "menu": menu,
          "ideas": ideas, "ideas-narrow": ideas_narrow, "compact": compact, "activity": activity, "stacks": stacks,
          "palette-stacks": palette_stacks, "topbar": topbar, "topbar-narrow": topbar_narrow, "preview": preview, "request": request,
          "reply": reply, "load": load, "odd": odd, "plain": plain, "approve": approve, "field": field}
