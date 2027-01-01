"""The repository's own picture tests, drawn by the Rust painter: python3 spike/paint/tests_rust.py [names]"""
import os, sys, types, unittest
os.environ["KIRX_PAINT"] = "rust"; os.environ.setdefault("KIRX_PAINT_LIB", "/var/tmp/kirx-t/paint-target/release/libkirx_paint.so")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); os.chdir(ROOT); sys.path[:0] = [ROOT, ROOT + "/python", ROOT + "/tests"]
import cairo as real      # only to decode PNGs in the tests
import kittymux_paintrs as R
R.Surface.create_from_png = staticmethod(real.ImageSurface.create_from_png)
m = types.ModuleType("cairo"); m.__dict__.update(vars(R.cairo)); sys.modules["cairo"] = m
names = sys.argv[1:] or ["test_barpx", "test_cardpx", "test_atlas", "test_tiles", "test_rings", "test_icon_fit", "test_find", "test_cards", "test_cards_encode", "test_bar_rows"]
unittest.main(module=None, argv=["x", *names], verbosity=0)
