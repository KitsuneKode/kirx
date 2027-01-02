"""The one place pictures are drawn through (kittymux_paint) and the two painters under it. Every other picture test runs with whichever
painter KITTYMUX_PAINTER names; CI runs them with both."""
import ctypes
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tokenize
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
PY = HERE.parent / "python"
LIB = HERE.parent / "native/target/release/libkirx_paint.so"
sys.path.insert(0, str(PY))
import kittymux_switches as SW  # noqa: E402
try:
    import kittymux_paint as dp
    import kittymux_theme as th
except (ImportError, ValueError):
    dp = None
from pictures import read_png  # noqa: E402

ASKED = os.environ.get("KITTYMUX_PAINTER", "")
CI = os.environ.get("CI") == "true"


def python(code, painter="", tree=PY, **env):
    """Run `code` in a fresh Python, where the painter is chosen anew. (exit code, output)"""
    with tempfile.TemporaryDirectory() as state:
        full = {k: v for k, v in os.environ.items() if not k.startswith("KITTYMUX_")} | {"KITTYMUX_STATE": state, "PYTHONPATH": str(tree), "PYTHONDONTWRITEBYTECODE": "1"}
        full |= ({"KITTYMUX_PAINTER": painter} if painter else {}) | env
        done = subprocess.run([sys.executable, "-c", code], env=full, capture_output=True, text=True, timeout=60)
    return done.returncode, (done.stdout + done.stderr).strip()


class Seam(unittest.TestCase):
    def test_only_one_module_names_cairo_and_only_the_seam_imports_a_painter(self):
        for path in [*PY.glob("*.py"), *(PY / "kirx_cli").glob("*.py")]:
            with open(path, "rb") as f:
                names = {t.string for t in tokenize.tokenize(f.readline) if t.type == tokenize.NAME}
            if path.name != "kittymux_paintcairo.py":
                self.assertFalse(names & {"cairo", "Pango", "PangoCairo", "Rsvg"} - ({"cairo"} if path.name == "kittymux_paint.py" else set()), path.name)
            if path.name != "kittymux_paint.py":
                self.assertFalse(names & {"kittymux_paintcairo", "kittymux_paintrust"}, path.name)

    def test_both_painters_have_the_same_names(self):
        def public(name):
            text = (PY / name).read_text(encoding="utf-8")
            return {n: re.sub(r":[^,)]*|\s", "", args) for n, args in re.findall(r"^def ([a-z]\w*)\((.*?)\)", text, re.M)}
        rust, cairo = public("kittymux_paintrust.py"), public("kittymux_paintcairo.py")
        self.assertEqual(set(rust) | {"canvas", "release"}, set(cairo) | {"canvas"})        # only Cairo holds fonts that kitty minds
        for name in ("line", "size", "show", "mark", "draw_mark", "mark_cover", "surface", "coverage"):
            self.assertEqual(rust[name].count(","), cairo[name].count(","), name)


@unittest.skipUnless(dp, "no painter here")
class Painting(unittest.TestCase):
    def setUp(self):
        self.pal = th.from_colors({"background": 0x0D1116, "foreground": 0xDCE0E5})

    def test_the_painter_asked_for_is_the_one_that_drew(self):
        """A missing library falls back to Cairo, and then the whole second run of these tests would prove nothing."""
        if ASKED in ("rust", "cairo"):
            self.assertEqual((dp.PAINTER, dp.WHY), (ASKED, ""))
        elif LIB.is_file():
            self.assertEqual((dp.PAINTER, dp.WHY), ("rust", ""))

    def test_pixels_can_be_written_and_come_back(self):
        surf = dp.Surface(5, 3)
        data, stride = surf.get_data(), surf.get_stride()
        self.assertEqual((surf.get_width(), surf.get_height(), len(data)), (5, 3, 3 * stride))
        data[stride + 4:stride + 8] = bytes((10, 20, 30, 255))
        surf.mark_dirty()
        out = io.BytesIO()
        surf.write_to_png(out)
        back = read_png(out.getvalue())
        self.assertEqual(bytes(back.get_data()), bytes(surf.get_data()))
        # and what is written there is drawn with
        other = dp.Surface(5, 3)
        cr = dp.Canvas(other)
        cr.set_source_surface(surf, 0, 0)
        cr.paint()
        self.assertEqual(bytes(other.get_data()), bytes(surf.get_data()))

    def test_coverage_has_one_byte_a_pixel(self):
        mask = dp.Coverage(7, 4)
        cr = dp.Canvas(mask)
        cr.set_source_rgba(1, 1, 1, .5)
        cr.rectangle(2, 1, 3, 2)
        cr.fill()
        data, stride = mask.get_data(), mask.get_stride()
        self.assertEqual(stride, 8)
        self.assertEqual([[x for x in range(7) if data[y * stride + x]] for y in range(4)], [[], [2, 3, 4], [2, 3, 4], []])
        self.assertIn(data[stride + 2], (127, 128))

    def test_a_canvas_says_what_it_draws_on(self):
        """The header's marks and the slim rail are placed from the picture's own width."""
        for surf in (dp.Surface(96, 5), dp.Coverage(64, 4)):
            cr = dp.Canvas(surf)
            cr.scale(1.33, 1.33)
            self.assertEqual((cr.get_target().get_width(), cr.get_target().get_height()), (surf.get_width(), surf.get_height()))

    def test_only_shipped_artwork_is_parsed(self):
        from kittymux_logos import mark_data
        for folder in ("icons", "logos"):
            for path in (HERE.parent / "assets" / folder).glob("*.svg"):
                self.assertEqual(mark_data(path), path.read_bytes())
        pt = dp.Painter(dp.Canvas(dp.Surface(40, 40)), 1, self.pal)
        with patch.object(dp._back.kittymux_logos, "_marks", return_value={}):
            self.assertFalse(pt.icon("claude", 0, 0, 20, 0xffffff))
            self.assertIs(pt._tile_surface("claude"), pt._tile_surface("shell"))

    def test_a_character_no_font_has_shows_a_box(self):
        surf = dp.Surface(60, 40)
        pt = dp.Painter(dp.Canvas(surf), 1.0, self.pal)
        pt.text(4, 20, "\u0378", 13, 0xFFFFFF)
        surf.flush()
        data, stride = surf.get_data(), surf.get_stride()
        ink = [(x, y) for y in range(40) for x in range(60) if data[y * stride + x * 4 + 3] > 100]
        wide, high = (max(p[i] for p in ink) - min(p[i] for p in ink) + 1 for i in (0, 1))
        self.assertGreaterEqual(len(ink), 40)
        self.assertTrue(8 <= wide <= 20 and 10 <= high <= 20, (wide, high))

    def test_a_command_is_drawn_sign_by_sign(self):
        zeros = dp.Painter(dp.Canvas(dp.Surface(1, 1)), 1, th.from_colors({})).text_w("0" * 100, 20, family=dp.MONO_FONT)
        size = 20 * 1199 / zeros                     # a sign is just under 12 pixels wide in any font, so that signs set one by one fall on the same pixels

        def drawn(*parts, plain=True):
            surf = dp.Surface(420, 40)
            pt, x = dp.Painter(dp.Canvas(surf), 1, th.from_colors({})), 4
            for part in parts:
                x += pt.text(x, 20, part, size, 0xFFFFFF, family=dp.MONO_FONT, plain=plain)
            surf.flush()
            return bytes(surf.get_data())
        for joined in ("->", "!=", "==", "www", "<=>"):
            worst = max(abs(a - b) for a, b in zip(drawn(joined), drawn(*joined)))
            self.assertLess(worst, 64, joined)

    def test_a_command_hides_nothing_and_keeps_its_order(self):
        """What a right-to-left override, a zero width space or a control does to a title, it cannot do to a command: the picture is the one of its written-out name."""
        def drawn(text, plain):
            surf = dp.Surface(900, 30)
            width = dp.Painter(dp.Canvas(surf), 1, th.from_colors({})).text(4, 15, text, 13, 0xFFFFFF, family=dp.MONO_FONT, plain=plain)
            surf.flush()
            return width, bytes(surf.get_data())
        for code in (0x202E, 0x2066, 0x200B, 0x200D, 0xFEFF, 0x3164, 0x2800, 0xFE0F, 0xA0, 0x07, 0x0A, 0x1B, 0x7F, 0x2028, 0xE0041):
            hidden, written = f"rm {chr(code)}gpj.exe", f"rm ⟨U+{code:04X}⟩gpj.exe"
            self.assertEqual(drawn(hidden, True), drawn(written, True), hex(code))
            self.assertNotEqual(drawn(hidden, True), drawn("rm gpj.exe", True), hex(code))
        # The signs between two words read from the right stay between them, in the order they run: "1" left of "2", not the other way round.
        one, two, rest = "\u05d0/1", "/\u05d1", "/2\u05d2"     # a letter in each: signs after it are in its font
        self.assertAlmostEqual(drawn(one + two + rest, True)[0], sum(drawn(part, True)[0] for part in (one, two, rest)), delta=3)
        self.assertNotEqual(drawn("\u05d0/1/\u05d1", True)[1], drawn("\u05d0/1/\u05d1", False)[1])

    def test_a_command_wider_than_its_room_gets_smaller(self):
        surf = dp.Surface(400, 30)
        pt = dp.Painter(dp.Canvas(surf), 1, th.from_colors({}))
        for text, room in (("x" * 60, 200), ("short", 200), ("\u65e5" * 40, 300)):
            try:
                self.assertLessEqual(pt.whole(4, 15, text, 13, 0xFFFFFF, room, family=dp.MONO_FONT), room)
            except dp.Error:                          # no font here has the letter: the command is asked in text
                self.assertFalse(text.isascii())
        with patch.object(pt, "text_w", return_value=900), self.assertRaises(dp.Error):        # letters that do not get smaller
            pt.whole(4, 15, "short", 13, 0xFFFFFF, 200, family=dp.MONO_FONT)

    def test_titles_from_anywhere_draw(self):
        surf = dp.Surface(300, 30)
        pt = dp.Painter(dp.Canvas(surf), 1.33, self.pal)
        for text in ("", " ", "\0\x1b[31m\x07", "a\nb\r\tc", "\ud83d broken", "\u202eabc\u2066", "e" + "\u0301" * 300, "x" * 5000, "\u200d\ufe0f", "🏳️‍🌈👩‍👩‍👧‍👦"):
            for room in (None, 0, 40):
                with self.subTest(text=text[:12], room=room):
                    self.assertGreaterEqual(pt.text(2, 15, text.encode(errors="replace").decode() if dp.PAINTER == "cairo" else text, 12, 0xFFFFFF, width=room), 0)


    def test_a_fade_moves_with_its_text(self):
        """Find draws its results on a canvas that is moved by the card's shadow."""
        def drawn(moved):
            surf = dp.Surface(140, 30)
            cr = dp.Canvas(surf)
            cr.translate(moved, 0)
            pt = dp.Painter(cr, 1, self.pal, dp.Resources())
            x = 40 - moved
            pt.show(pt.layout("a long name that runs out", 12), x, 5, 0xFFFFFF, fade=(x + 10, x + 50))
            surf.flush()
            return bytes(surf.get_data())
        self.assertTrue(any(drawn(0)))
        self.assertEqual(drawn(0), drawn(20))


class Choice(unittest.TestCase):
    def test_the_setting(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(SW.painter(d, {}), ("auto", "default"))
            SW.set_painter(d, "rust")
            self.assertEqual(SW.painter(d, {}), ("rust", "file"))
            self.assertEqual(SW.painter(d, {"KITTYMUX_PAINTER": "Cairo "}), ("cairo", "env"))
            self.assertEqual(SW.painter(d, {"KITTYMUX_PAINTER": "crayons"}), ("rust", "file"))
            with self.assertRaises(ValueError):
                SW.set_painter(d, "crayons")
            SW.set_painter(d, "auto")
            SW.set_painter(d, "auto")
            self.assertEqual(os.listdir(d), [])
            Path(d, "painter").write_bytes(b"\xff\xfe\0")
            self.assertEqual(SW.painter(d, {}), ("auto", "default"))

    def test_which_painter_is_taken(self):
        """`auto` uses Rust when its library is built, else Cairo, else text; `cairo` never falls back to Rust."""
        report = "import kittymux_paint as p; print(p.PAINTER, '|', p.WHY)"
        maps_check = (
            "import sys, kittymux_paint as p; "
            "bad_mods = [m for m in sys.modules if m == 'cairo' or m == 'gi' or m.startswith('gi.')]; "
            "maps = open('/proc/self/maps').read().lower(); "
            "bad_maps = [k for k in ('_cairo', 'pycairo', 'libcairo', 'libpango', 'librsvg', 'libgirepository', '_gi.cpython') if k in maps]; "
            "assert p.PAINTER == 'rust' and not bad_mods and not bad_maps, (p.PAINTER, bad_mods, bad_maps); "
            "assert 'libkirx_paint' in maps, 'native painter not mapped'; "
            "print('clean')"
        )
        gone = "import sys; sys.modules['cairo'] = None; "
        unbuilt = "import sys, types, pathlib; import importlib.util as u; s = u.find_spec('kittymux_paintrust'); real = pathlib.Path.is_file; " \
                  "pathlib.Path.is_file = lambda p: p.name != 'libkirx_paint.so' and real(p); "
        has_cairo, has_rust = python(report, "cairo")[0] == 0, LIB.is_file()
        if CI:
            self.assertTrue(has_cairo and has_rust, "CI has both")
        if has_rust:
            self.assertEqual(python(report), (0, "rust |"))
            self.assertEqual(python(report, "rust"), (0, "rust |"))
            self.assertEqual(python(maps_check), (0, "clean"))
            self.assertEqual(python(gone + report), (0, "rust |"))
        if has_cairo:
            self.assertEqual(python(report, "cairo"), (0, "cairo |"))
            for mode in ("", "rust"):
                code, out = python(unbuilt + report, mode)
                self.assertEqual(code, 0, out)
                self.assertRegex(out, r"^cairo \| .*libkirx_paint\.so is not there$")
        code, out = python(gone + report, "cairo")
        self.assertIn("ImportError", out)
        code, out = python(gone + unbuilt + report)
        self.assertEqual(code, 1)
        self.assertRegex(out, r"ImportError: .*is not there.*; .*cairo")


@unittest.skipUnless(LIB.is_file() or CI, "kirX's painter is not built")
class Library(unittest.TestCase):
    """What happens to a kitty whose library is missing, broken, from another version or replaced while it runs."""
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        root = Path(self.dir.name)
        (root / "python").mkdir()
        for path in PY.glob("kittymux_*.py"):
            shutil.copy(path, root / "python")
        (root / "assets").symlink_to(HERE.parent / "assets")
        self.lib = root / "native/target/release/libkirx_paint.so"
        self.lib.parent.mkdir(parents=True)
        shutil.copy(LIB, self.lib)
        self.tree = root / "python"

    def compile(self, code):
        cc = shutil.which("cc")
        if not cc:
            self.skipTest("no C compiler")
        out = self.lib.with_name("other.so")
        subprocess.run([cc, "-shared", "-fPIC", "-xc", "-o", out, "-"], input=code.encode(), check=True)
        return out

    def test_a_library_that_is_not_right_is_refused_with_the_reason(self):
        code = "import kittymux_paintrust"
        self.assertEqual(python(code, tree=self.tree), (0, ""))
        self.compile("unsigned kp_abi(void) { return 77; }").replace(self.lib)
        self.assertRegex(python(code, tree=self.tree)[1], r"ImportError: .*is from another version of kirX \(77, not \d+\)$")
        self.compile("int nothing;").replace(self.lib)
        self.assertRegex(python(code, tree=self.tree)[1], r"ImportError: .*cannot be loaded: .*kp_abi")
        self.lib.write_bytes(b"\x7fELF and then nothing")
        self.assertRegex(python(code, tree=self.tree)[1], r"ImportError: .*cannot be loaded")
        self.lib.unlink()
        self.assertRegex(python(code, tree=self.tree)[1], r"ImportError: .*is not there$")

    def test_incomplete_and_foreign_libraries_never_reach_the_loader(self):
        import kittymux_sharedlib
        data = bytearray(self.lib.read_bytes())
        with patch.object(ctypes, "CDLL") as load:
            for cut in (63, len(data) // 2, len(data) - 1):
                self.lib.write_bytes(data[:cut])
                with self.assertRaisesRegex(OSError, "short"):
                    kittymux_sharedlib.load(self.lib)
            data[18:20] = bytes(2)
            self.lib.write_bytes(data)
            with self.assertRaisesRegex(OSError, "architecture"):
                kittymux_sharedlib.load(self.lib)
            load.assert_not_called()

    def test_missing_font_reason(self):
        conf = self.tree / "empty.xml"
        conf.write_text("<fontconfig/>")
        self.assertIn("fontconfig knows no usable font", python("import kittymux_paintrust", tree=self.tree, FONTCONFIG_FILE=str(conf))[1])

    def test_a_rule_for_small_letters_reaches_the_digits_in_a_box(self):
        """DejaVu, which Ubuntu installs, turns hinting off under 7.5 pixels: asked at the size of a title, fontconfig does not say so."""
        drawn = []
        for under in (7.5, 99):       # the digits in these titles are 5, 6 and 7 pixels high, so both rules are about them
            conf = self.tree / f"{under}.xml"
            conf.write_text(f"""<fontconfig><include>/etc/fonts/fonts.conf</include><match target="font"><test name="pixelsize" compare="less"><double>{under}</double>
                </test><edit name="hinting" mode="assign"><bool>false</bool></edit></match></fontconfig>""")
            drawn.append(python("""
import zlib, kittymux_paintrust as r
for size in (11, 12, 13, 14, 15):
    s = r.surface(40, 40)
    lo = r.line(None, "\u0378", size, 400, "sans-serif", None, False, False)
    r.show(r.canvas(s), lo, 4, 4, (1, 1, 1))
    print(size, r.size(None, lo), zlib.crc32(s.get_data()))
""", tree=self.tree, FONTCONFIG_FILE=str(conf)))
        self.assertEqual(drawn[0][0], 0, drawn)
        self.assertEqual(*drawn)

    def test_old_encoder_cannot_hide_the_painter(self):
        self.lib.with_name("libcards_encode.so").touch()
        self.assertEqual(python("import kittymux_cards as c; assert c.available()", tree=self.tree), (0, ""))

    def test_all_interface_fonts_and_languages_fit(self):
        self.assertEqual(python("""
import kittymux_paint as p, kittymux_barpx as b
for family in (b.UI, p.UI_FONT, p.MONO_FONT):
    for weight in (400, 500, 600):
        for text in ("a", "かな", "한국", "مرحبا", "שלום", "देव", "ไทย", "漢", "\u0378"):
            p._back.line(None, text, 13, weight, family, None, False, False)
""", "rust", self.tree), (0, ""))

    def test_refused_picture_allocation(self):
        self.assertEqual(python("""
import os, resource, kittymux_paintrust as r
vm = int(open("/proc/self/statm").read().split()[0]) * os.sysconf("SC_PAGE_SIZE")
resource.setrlimit(resource.RLIMIT_AS, (vm + (2 << 20), resource.getrlimit(resource.RLIMIT_AS)[1]))
try: r.surface(3000, 1000)
except r.PaintError as e: assert "memory" in str(e)
else: raise AssertionError("allocation unexpectedly succeeded")
assert r.surface(8, 8)
""", tree=self.tree), (0, ""))

    def test_a_running_kitty_picks_up_a_new_build_and_survives_a_bad_one(self):
        bad = self.compile("unsigned kp_abi(void) { return 77; }")
        out = python(f"""
import importlib, os, shutil, sys
sys.modules["cairo"] = None
import kittymux_paint as p, kittymux_reload as r, kittymux_theme as th, kittymux_barpx as B, kittymux_groups as G
def draw():
    return B.render(G.group([G.Row(1, "Task", "web", mark="claude", active=True)]), th.from_colors(dict(background=0, foreground=0xffffff)), width=240, height=140).png
def handle(): return p._back._lib._handle
lib, first, picture = {str(self.lib)!r}, handle(), draw()
old = p._back.line(None, "kept", 13, 400, "sans-serif", None, False, False)
assert r.reload_all()["failed"] == {{}}
assert handle() == first, "the same file is loaded once"
shutil.copy(lib, lib + ".new"); os.replace(lib + ".new", lib)
assert r.reload_all()["failed"] == {{}}
assert handle() != first, "a new build is a new library"
assert draw() == picture
second = handle()
del old                                       # back to the library that made it
os.replace({str(bad)!r}, lib)
report = r.reload_all()
assert "another version" in report["failed"]["kittymux_paintrust"], report
assert handle() == second and draw() == picture, "the library it has goes on drawing"
print("fine")
""", tree=self.tree)
        self.assertEqual(out, (0, "fine"))

    def test_a_new_build_that_finds_no_fonts_does_not_replace_the_one_that_draws(self):
        names = sorted(set(re.findall(r'"(kp_\w+|encode)"', (PY / "kittymux_paintrust.py").read_text(encoding="utf-8"))) - {"kp_line"})
        empty = self.compile("".join(f"int {n}(void) {{ return 0; }}" for n in names)
                             + f"unsigned kp_abi(void) {{ return {self.abi()}; }} void *kp_line(void) {{ return 0; }}")
        out = python(f"""
import os, sys
sys.modules["cairo"] = None
import kittymux_paint as p, kittymux_reload as r
first = p._back._lib._handle
os.replace({str(empty)!r}, {str(self.lib)!r})
for _ in range(2):                            # the second one finds whatever the first one left behind
    report = r.reload_all()
    assert "no fonts" in report["failed"]["kittymux_paintrust"], report
    assert p._back._lib._handle == first and p.PAINTER == "rust"
    assert p._back.line(None, "kept", 13, 400, "sans-serif", None, False, False).size[0] > 5
print("fine")
""", tree=self.tree)
        self.assertEqual(out, (0, "fine"))

    def abi(self):
        return re.search(r"^ABI = (\d+)", (PY / "kittymux_paintrust.py").read_text(encoding="utf-8"), re.M)[1]

    def test_cairo_asked_for_by_name_in_a_kitty_without_it_is_text_until_it_is_taken_back(self):
        """`kirx settings painter cairo` has no second choice. Keeping the old module would keep the Rust picture, and say nothing."""
        out = python("""
import os, sys
sys.modules["cairo"] = None
import kittymux_paint, kittymux_barpx, kittymux_cardpx, kittymux_reload as r, kittymux_pxbar
bar = sys.modules["kittymux_pxbar"]
def text():
    for name in ("kittymux_paint", "kittymux_barpx", "kittymux_cardpx"):
        try: __import__(name)
        except ImportError: continue
        return False
    return True
assert not text()
os.environ["KITTYMUX_PAINTER"] = "cairo"
for _ in range(2):
    report = r.reload_all()
    assert text(), report
assert sys.modules["kittymux_pxbar"] is bar, "what only asks for a picture stays"
os.environ["KITTYMUX_PAINTER"] = "rust"
assert not r.reload_all()["failed"] and not text()
print("fine")
""", tree=self.tree)
        self.assertEqual(out, (0, "fine"))

    def test_what_it_refuses_is_a_python_error(self):
        code = """
import kittymux_paintrust as r
def refused(f, *a):
    try: f(*a)
    except r.PaintError as e: return str(e)
    raise SystemExit(f"{f} took {a}")
assert "70000 x 2" in refused(r.surface, 70000, 2)
assert refused(r.surface, 9000, 9000)
assert refused(r.line, None, "a", float("nan"), 400, "sans-serif", None, False, False)
s = r.surface(9, 9); c = r.canvas(s)
c.set_source_surface(s); assert refused(c.paint)
c.move_to(0, float("nan")); c.line_to(3, 3); assert refused(c.fill)
c.new_path(); c.move_to(1, 1); c.line_to(7, 7); c.stroke()
assert any(s.get_data()), "it goes on drawing after a refusal"
print("fine")
"""
        self.assertEqual(python(code, tree=self.tree), (0, "fine"))


class Compared(unittest.TestCase):
    def test_exact_text_widths_agree_and_callers_keep_integer_boxes(self):
        code = """
import kittymux_paint as dp, kittymux_tabhover as th, kittymux_cardpx as cp, kittymux_theme as theme
pal = theme.from_colors({"background": 0x0D1116, "foreground": 0xDCE0E5})
for scale in (1.0, 1.33):
    surf = dp.Surface(200, 60)
    pt = dp.Painter(dp.Canvas(surf), scale, pal)
    lines, w, h = th._label(pt, "Redesign the pricing page", 180 * scale)
    assert isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0, (w, h)
    mw = cp.menu_width([{"title": "Rename…", "right": "ctrl+shift+e", "group": "Actions", "detail": "", "checked": False}], scale, pal, None)
    assert isinstance(mw, int) and mw >= cp.MIN_CARD_W, mw
    for text in ("infra", "web", "api", "site", "Esc Close"):
        sw, sh = pt.size(pt.layout(text, 11.5, family=dp.UI_FONT, tnum=True))
        assert isinstance(sw, (int, float)) and isinstance(sh, int) and sw > 0 and sh > 0
print("ok")
"""
        for painter in ("cairo", "rust"):
            rc, out = python(code, painter)
            if rc != 0 and not CI and ("no painter" in out or "cannot be loaded" in out or "is not there" in out):
                self.skipTest(out)
            self.assertEqual((rc, out), (0, "ok"), painter)

    def test_both_painters_draw_the_same(self):
        try:
            import numpy  # noqa: F401
        except ImportError:
            if CI:
                raise
            self.skipTest("no numpy")
        done = subprocess.run([sys.executable, str(HERE / "paint_compare.py")], capture_output=True, text=True, timeout=110)
        if "SKIP" in done.stderr + done.stdout and not CI:
            self.skipTest(done.stderr.strip())
        self.assertEqual(done.returncode, 0, "\n" + "\n".join(x for x in (done.stdout + done.stderr).splitlines() if not x.startswith("ok")))


if __name__ == "__main__":
    unittest.main()
