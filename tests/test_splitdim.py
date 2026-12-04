"""Split focus (kittymux dim): the panes you are not in step back only while the window is focused and only when there is more
than one pane. kitty's `inactive_text_alpha` (the trial's first try) also faded a pane alone in its tab and kept siblings faded
in a window you had left."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "python"))
import kittymux_layout as L  # noqa: E402

SHADERS = os.path.join(ROOT, "assets", "shaders")


def _pipeline():
    with open(os.path.join(SHADERS, "kittymux-splitdim.pipeline"), encoding="utf-8") as f:
        return [" ".join(re.sub(r"\s#.*", "", ln).split()) for ln in f if ln.strip() and not ln.lstrip().startswith("#")]


class Pipeline(unittest.TestCase):
    def test_it_runs_only_while_the_window_has_focus(self):
        lines = _pipeline()
        self.assertIn("animation_start os-window-focus-in", lines)
        self.assertIn("animation_stop os-window-focus-out", lines)   # without a stop it would end after cursor_stop_blinking_after

    def test_it_is_static(self):
        self.assertIn("animation_step 0", _pipeline())

    def test_the_shader_leaves_one_pane_and_the_tab_bar_alone(self):
        with open(os.path.join(SHADERS, "kittymux-splitdim.slang"), encoding="utf-8") as f:
            src = f.read()
        self.assertIn("if (!any(shared)) return color;", src)
        self.assertIn("central_area", src)

    def test_the_geninclude_emits_it_only_behind_the_switch(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertNotIn("splitdim", L.gated_conf((0, 50, 0), d, slangc=True))
            open(os.path.join(d, L.DIM_FLAG), "w").close()
            self.assertIn(L.SPLITDIM_PIPELINE, L.gated_conf((0, 50, 0), d, slangc=True))
            self.assertNotIn("splitdim", L.gated_conf((0, 50, 0), d, slangc=False))
            self.assertNotIn("splitdim", L.gated_conf((0, 49, 1), d, slangc=True))

    @unittest.skipUnless(shutil.which("kitty") and L.have_slangc(), "needs kitty and slangc")
    def test_kitty_compiles_it(self):
        with tempfile.TemporaryDirectory() as cache:
            code = ("import os,sys\nfrom kitty.shaders import slang\np=sys.argv[1]\n"
                    "pl=slang.parse_pipeline_definition(open(p).read().splitlines(),os.path.basename(p),os.path.dirname(p))\n"
                    "slang.build_custom_shader_pipeline_glsl(pl,sys.argv[2])\n")
            r = subprocess.run(["kitty", "+runpy", code, L.SPLITDIM_PIPELINE, cache], capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
