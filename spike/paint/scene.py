"""The one sidebar and the one palette card both painters draw: `python3 scene.py OUTDIR [times]`. KIRX_PAINT=rust picks the new painter."""
import gc, json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.environ.get("KMX_TREE") or os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT + "/python")

def memory():
    try: return {k: int(v.split()[0]) for k, _, v in (l.partition(":") for l in open("/proc/self/smaps_rollup")) if v.strip().endswith("kB")}
    except OSError: return {}

def pal(theme):
    import kittymux_theme as th
    if theme == "light":
        c = dict(foreground=0x1F2328, background=0xFFFFFF, active_border_color=0x0969DA, color1=0xCF222E, color2=0x1A7F37, color3=0x9A6700, color4=0x0969DA, color8=0x6E7781, color9=0xD1242F, color10=0x1A7F37, color11=0xBC6C00, color12=0x0969DA)
    else:
        c = dict(foreground=0xDCE0E5, background=0x0D1116, active_border_color=0x4C9DF3, color1=0xF47067, color2=0x57AB5A, color3=0xC69026, color4=0x539BF5, color8=0x6B737C, color9=0xFF7B72, color10=0x56D364, color11=0xE3B341, color12=0x6CB6FF)
    return th.from_colors(c)

def groups(n=0):
    import kittymux_groups as G
    R = G.Row
    D = lambda name, rows, branch: G.Group(name, branch, tuple(rows))
    t = f" {n}" if n else ""
    return [
        D("web", [R(1, "Redesign the pricing page" + t, "web", mark="claude", state="working", active=True), R(2, "Upgrade the bundler", "web", mark="claude", state="error", meta="npm registry timed out"),
                  R(3, "fish", "web", mark=""), R(4, "geometry.py", "web", mark="neovim", path="src/layout")], branch="main"),
        D("api", [R(5, "Write the migration tests", "api", mark="codex", state="waiting", meta="Run the migration?"), R(6, "Fix the flaky sync test", "api", mark="codex", state="done"),
                  R(7, "Load test", "api", mark="docker", progress=("normal", 42))], branch="main"),
        D("site", [R(8, "Build the onboarding flow with the new sign-up steps and the trial plan picker", "site", mark="claude", state="waiting", stack=("codex", "")), R(9, "Tidy the changelog", "site", mark="opencode", state="done")], branch="feat/onboarding"),
        D("text", [R(10, "青空の下で共有するプロジェクト", "text", mark="gemini"), R(11, "مرحبا بالعالم — نشر", "text", mark="git"), R(12, "Ship it 🚀 👩‍💻 🇯🇵 done", "text", mark="bun"),
                   R(13, "Café Zoë Crème e\u0301a\u0308n\u0303 Việt Nam", "text", mark="python"), R(14, "Привет, AVATAR fi ffl Ty 1:10", "text", mark="go"), R(15, "देवनागरी संयुक्त", "text", mark="rust")], branch="main"),
    ]

def items():
    import kittymux_palette as P
    I = P._item
    out = [I("Needs you", "Write the migration tests", "api", right="api", agent="codex"), I("Needs you", "Build the onboarding flow with the new sign-up steps", "site", right="site", agent="claude"),
           I("Tabs", "Redesign the pricing page", "web", agent="claude"), I("Tabs", "青空の下で共有する設計ノート", "notes", agent="gemini"), I("Tabs", "مرحبا بالعالم", "docs", agent="codex"), I("Tabs", "Ship it 🚀 👩‍💻", "web", agent="claude")]
    for name, icon, key in (("New tab", "plus", "ctrl+shift+t"), ("Split right", "split", "ctrl+shift+enter"), ("Float this pane", "float", "ctrl+alt+g"), ("Settings", "gear", "ctrl+alt+,"), ("Usage", "gauge", ""), ("Notifications", "bell", ""), ("Shortcuts", "keys", "ctrl+alt+/")):
        out.append(I("Actions", name, right=key) | {"icon": icon})
    return out

def sidebar(theme, scale, n=0, resources=None, encode=None):
    import kittymux_barpx as B
    return B.render(groups(n), pal(theme), 300, 660, scale=scale, resources=resources, **({"encode": encode} if encode else {}))

def card(theme, scale, query="", n=0, resources=None):
    import kittymux_cardpx as C
    return C.render(items(), query, 2, 0, pal(theme), int(900 * scale), int(640 * scale), scale, placeholder="Search or run a command", palette=True, resources=resources)

if __name__ == "__main__":
    out = sys.argv[1]; os.makedirs(out, exist_ok=True); name = "rust" if os.environ.get("KIRX_PAINT") == "rust" else "cairo"
    m0, t0 = memory(), time.perf_counter()
    import kittymux_paint
    t1, m1 = time.perf_counter(), memory()
    import kittymux_barpx as B, kittymux_cardpx
    t2 = time.perf_counter(); first = sidebar("dark", 1.33); t3 = time.perf_counter(); m2 = memory()
    c = card("dark", 1.33); t4 = time.perf_counter()
    for theme in ("dark", "light"):
        for s in (1, 1.33, 2):
            open(f"{out}/bar-{theme}-{s}-{name}.png", "wb").write(sidebar(theme, s).png); open(f"{out}/card-{theme}-{s}-{name}.png", "wb").write(card(theme, s).png)
    m3 = memory()
    import ctypes
    sys.path.insert(0, ROOT + "/python"); res = kittymux_paint.Resources()
    def med(f, n=40):
        v = []
        for i in range(n):
            t = time.perf_counter(); f(i); v.append((time.perf_counter() - t) * 1000)
        v = sorted(v[5:]); return [round(v[len(v) // 2], 2), round(v[int(len(v) * .95)], 2)]
    raw = lambda surf, opaque: b""
    enc = ctypes.CDLL(os.environ.get("CARDS_ENCODE", ROOT + "/native/target/release/libcards_encode.so")).encode if name == "cairo" else None
    def png(surf, opaque):
        if enc is None: return B._png(surf, opaque)
        surf.flush(); w, h = surf.get_width(), surf.get_height(); buf = ctypes.create_string_buffer(w * h * 4 + h + 4096)
        enc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t]; enc.restype = ctypes.c_size_t
        return ctypes.string_at(buf, enc(ctypes.addressof(ctypes.c_char.from_buffer(surf.get_data())), w, h, buf, len(buf)))
    def compiled_card(i):
        keep, B._png = B._png, (lambda surf, opaque=False: png(surf, opaque)) if enc else B._png
        try: return card("dark", 1.33, resources=res)
        finally: B._png = keep
    print(json.dumps({"painter": name, "import_ms": round((t1 - t0) * 1000, 1), "layout_import_ms": round((t2 - t1) * 1000, 1), "first_bar_ms": round((t3 - t2) * 1000, 1), "first_card_ms": round((t4 - t3) * 1000, 1),
        "warm_bar_paint_ms": med(lambda i: sidebar("dark", 1.33, i % 3, res, raw)), "warm_bar_with_png_ms": med(lambda i: sidebar("dark", 1.33, i % 3, res, png)), "warm_card_with_png_ms": med(compiled_card),
        "kB_import": {k: m1[k] - m0[k] for k in ("Rss", "Pss", "Private_Dirty")}, "kB_after_bar": {k: m2[k] - m0[k] for k in ("Rss", "Pss", "Private_Dirty")}, "kB_after_all": {k: m3[k] - m0[k] for k in ("Rss", "Pss", "Private_Dirty")}}, indent=1))
    sys.stdout.flush(); os._exit(0)
