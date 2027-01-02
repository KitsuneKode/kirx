"""The pictures both painters draw, for the comparison (tests/paint_compare.py) and the timings (tests/bench_paint.py)."""
import os
import sys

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


def card(theme, scale, query="", **kw):
    import kittymux_cardpx
    return kittymux_cardpx.render(items(), query, 2, 0, palette(theme), int(900 * scale), int(640 * scale), scale,
                                  placeholder="Search or run a command", palette=True, **kw)


def find(theme, scale, **kw):
    import kittymux_findpx
    rows = [("web", "claude", "", "", "", False), ("", "", "const ", "price", " = 12 // of 青空 rocket 🚀", True), ("", "", "the ", "price", " of a seat", False)]
    return kittymux_findpx.render(palette(theme), int(900 * scale), int(640 * scale), scale, "price", 2, "2 of 14", rows, 0x9A6700, 0x3A3420, **kw)


class Ink:
    """The header strips as the cards mode draws them: coverage, one byte a pixel."""
    def __init__(self, scale, n=0):
        import kittymux_barpx as B
        import kittymux_cards
        import kittymux_paint as dp
        pal, strip = palette("dark"), round(22 * scale)
        surf = dp.Coverage(4 * (round(240 * scale) // 4), len(SCRIPTS) * strip)
        cr = dp.Canvas(surf)
        pt = dp.Painter(cr, scale, pal)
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


SCENES = {"sidebar": sidebar, "rail": rail, "card": card, "find": find}
