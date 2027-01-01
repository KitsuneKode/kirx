"""Vertical bar header: focused session name and host line room for attention badges."""
import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

PYTHON = Path(__file__).resolve().parents[1] / "python"
sys.path.insert(0, str(PYTHON))


class RecordingScreen:
    def __init__(self, cols: int = 28):
        self.columns = cols
        self.lines = 40
        self.cursor = types.SimpleNamespace(x=0, y=0, bg=0, fg=0, bold=False)
        self.drawn: list[tuple[int, int, str]] = []
        self.fgs: list[tuple[str, int]] = []

    def draw(self, text: str) -> None:
        self.drawn.append((self.cursor.y, self.cursor.x, text))
        self.fgs.append((text, self.cursor.fg))
        self.cursor.x += len(text)


def load_tab_bar():
    boss = types.SimpleNamespace(window_id_map={}, os_window_map={})
    fdt = types.ModuleType("kitty.fast_data_types")
    fdt.__dict__.update(
        Screen=RecordingScreen,
        get_boss=lambda: boss,
        get_options=lambda: types.SimpleNamespace(),
        wcswidth=len,
    )
    tbar = types.ModuleType("kitty.tab_bar")
    tbar.__dict__.update(DrawData=object, ExtraData=object, TabBarData=object, as_rgb=lambda x: x)
    utils = types.ModuleType("kitty.utils")
    utils.color_as_int = lambda x: x
    stubs = {
        "kitty.fast_data_types": fdt,
        "kitty.tab_bar": tbar,
        "kitty.utils": utils,
    }
    spec = importlib.util.spec_from_file_location("tab_bar_under_test", PYTHON / "tab_bar.py")
    mod = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, stubs), patch.dict(os.environ, KITTY_CONFIG_DIRECTORY=str(PYTHON), KITTYMUX_STATE="/tmp/kmx-tab-bar-test"), \
         patch.object(spec.loader, "exec_module", wraps=spec.loader.exec_module):
        with patch("kittymux_scan.restart", create=True), patch("kittymux_barsize.install", create=True):
            spec.loader.exec_module(mod)
    return mod, boss


class BarDumpTests(unittest.TestCase):
    def test_close_split_replaces_cached_program_before_the_next_frame(self):
        bar, boss = load_tab_bar()
        child = types.SimpleNamespace(current_cwd="/work", foreground_processes=[{"cmdline": ["sh"]}])
        tab = types.SimpleNamespace(active_window=types.SimpleNamespace(id=2, child=child))
        boss.tab_for_id = lambda _: tab
        with patch.object(bar.time, "monotonic", return_value=10):
            self.assertEqual(bar._active_window_info(1)[1], [["sh"]])
            child = types.SimpleNamespace(current_cwd="/web", foreground_processes=[{"cmdline": ["python3"]}])
            pane = types.SimpleNamespace(id=1, child=child)
            tab.active_window = pane
            self.assertEqual(bar._active_window_info(1)[:2], ("/web", [["python3"]]))
            tab.active_window = types.SimpleNamespace(id=3, overlay_parent=pane)
            self.assertEqual(bar._active_window_info(1)[:2], ("/web", [["python3"]]))

    def test_reader_keeps_complete_snapshot_across_redraw(self):
        bar, _ = load_tab_bar()
        with tempfile.TemporaryDirectory() as state, patch.dict(os.environ, KITTYMUX_STATE=state):
            bar._BAR_DUMP = True
            bar._dump_row(1, emphasised=False)
            path = Path(state, "bar-dump.json")
            with path.open() as reader:
                bar._dump_row(1, emphasised=True)
                self.assertIs(json.load(reader)["1"]["emphasised"], False)
            self.assertIs(json.loads(path.read_text())["1"]["emphasised"], True)


class HeaderSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tb, cls.boss = load_tab_bar()

    def test_the_header_names_the_focused_session_not_tab_one(self):
        tab = types.SimpleNamespace(
            tab_id=1,
            session_name="session-alpha",
            active_session_name="session-beta",
        )
        with patch.object(self.tb, "_state_counts", return_value={"waiting": 1}):
            screen = RecordingScreen(28)
            pal = types.SimpleNamespace(
                bar=1, text=2, faint=3, waiting=4, alert=5, done=6, working=4, limited=5,
                bg=7, accent=8, surface_hi=9, muted=10,
            )
            self.tb._draw_header(screen, 0, 2, 28, tab, pal, 1, False)
        line0 = "".join(t for y, _x, t in screen.drawn if y == 0)
        self.assertIn("session-beta", line0)
        self.assertNotIn("session-alpha", line0)

    def _draw(self, tab, counts=None, cols=28, compact=False):
        with patch.object(self.tb, "_state_counts", return_value=counts or {}):
            screen = RecordingScreen(cols)
            pal = types.SimpleNamespace(
                bar=1, text=2, faint=3, waiting=4, alert=5, done=6, working=4, limited=5,
                bg=7, accent=8, surface_hi=9, muted=10,
            )
            self.tb._draw_header(screen, 0, 2, cols, tab, pal, 1, compact)
        return screen

    def test_without_a_session_the_header_is_only_the_button(self):
        screen = self._draw(types.SimpleNamespace(tab_id=1, session_name="", active_session_name=""), counts={"waiting": 1})
        self.assertEqual("".join(t for _y, _x, t in screen.drawn).strip(), self.tb._COLLAPSE)

    def test_the_rail_says_how_many_need_you_and_nothing_about_what_finished(self):
        tab = types.SimpleNamespace(tab_id=1, session_name="work", active_session_name="work")
        screen = self._draw(tab, counts={"waiting": 1, "done": 2}, cols=10, compact=True)
        self.assertEqual("".join(t for y, _x, t in screen.drawn if y == 1).strip(), "● 1")
        self.assertIn(("● 1", self.tb._rgb(4)), screen.fgs)

class RowTests(unittest.TestCase):
    """The text sidebar draws the drawn sidebar's row (_px_row): a heading, a mark, a title and at most one state mark."""
    COLS = 30

    @classmethod
    def setUpClass(cls):
        cls.tb, _ = load_tab_bar()

    def draw(self, index=2, prev=None, project="alpha", lines=5, **row):
        import kittymux_groups
        import kittymux_theme
        row = kittymux_groups.Row(**{"tab_id": 1, "title": "Write the tests", "project": project, **row})
        pal = kittymux_theme.from_colors({"background": 0x101010, "foreground": 0xE0E0E0})
        screen = RecordingScreen(self.COLS)
        data = types.SimpleNamespace(os_window_id=1, max_tab_title_lines=lines)
        extra = types.SimpleNamespace(prev_tab=prev, next_tab=None, for_layout=False)
        tb = self.tb
        with patch.object(tb, "_px_row", return_value=row), patch.object(tb, "_native_edge", return_value=True), \
             patch.object(tb, "_active_window_info", return_value=("/w/" + project, [], None)), patch.object(tb, "_kb_mode", return_value=""), \
             patch.object(tb, "_facts", side_effect=lambda cwd: types.SimpleNamespace(project=cwd.rsplit("/", 1)[1])), \
             patch.object(tb, "_draw_header"), patch.object(tb, "_rgb", side_effect=lambda c: c):
            tb._draw_vertical(data, screen, types.SimpleNamespace(tab_id=1), index, extra, pal)
        out = {}
        for y, _x, text in screen.drawn:
            if text.strip():
                out.setdefault(y, []).append(text.strip())
        return [out[y] for y in sorted(out)], screen, pal

    def test_a_quiet_tab_is_a_mark_and_a_title(self):
        lines, _screen, _pal = self.draw(prev=types.SimpleNamespace(tab_id=9))
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0][1:], ["Write the tests"])

    def test_the_project_is_named_only_where_it_changes(self):
        self.assertEqual(self.draw(index=1)[0][0], ["alpha"])
        with patch.object(self.tb, "_heading", return_value=""):
            self.assertNotIn(["alpha"], self.draw()[0])
        with patch.object(self.tb, "_active_window_info", return_value=("/w/beta", [], None)), \
             patch.object(self.tb, "_facts", return_value=types.SimpleNamespace(project="beta")):
            prev = types.SimpleNamespace(tab_id=9)
            self.assertEqual(self.tb._heading(2, "alpha", prev), "alpha")
            self.assertEqual(self.tb._heading(2, "beta", prev), "")

    def test_only_a_question_or_a_failure_takes_a_second_line(self):
        prev = types.SimpleNamespace(tab_id=9)
        lines, screen, pal = self.draw(prev=prev, state="waiting", meta="Run the migration?", meta_tone="waiting")
        self.assertEqual(lines[-1], ["Run the migration?"])
        self.assertIn(("●", pal.waiting), screen.fgs)
        self.assertEqual(self.draw(prev=prev, state="error", meta="npm timed out", meta_tone="alert")[0][-1], ["npm timed out"])
        self.assertEqual(len(self.draw(prev=prev, state="working", meta="Editing a file", meta_tone="working")[0]), 1)

    def test_a_muted_agent_asks_for_nothing(self):
        lines, screen, pal = self.draw(prev=types.SimpleNamespace(tab_id=9), state="waiting", meta="Run it?", meta_tone="waiting", muted=True)
        self.assertEqual(len(lines), 1)
        self.assertNotIn(pal.waiting, [fg for _t, fg in screen.fgs])

    def test_what_an_agent_asks_comes_before_the_heading_when_rows_are_short(self):
        lines, _screen, _pal = self.draw(index=1, lines=3, state="waiting", meta="Run it?", meta_tone="waiting")
        self.assertIn(["Run it?"], lines)
        self.assertNotIn(["alpha"], lines)


class AgentNameTests(unittest.TestCase):
    """A row whose agent has not named its task shows the product's own name (2026-11-13: Antigravity read "Agy")."""
    @classmethod
    def setUpClass(cls):
        cls.tb, _ = load_tab_bar()

    def test_agents_are_called_by_their_product_names(self):
        n = self.tb._agent_label
        self.assertEqual(n("agy"), "Antigravity")
        self.assertEqual(n("cursor-agent"), "Cursor Agent")
        self.assertEqual(n("opencode"), "OpenCode")
        self.assertEqual(n("claude"), "Claude")                # the bar's short name stays where it has one
        self.assertEqual(n("codex"), "Codex")


class RailLeadTests(unittest.TestCase):
    def test_focus_does_not_change_the_rail_lead(self):
        tb, boss = load_tab_bar()
        panes = [types.SimpleNamespace(id=i, child=types.SimpleNamespace(argv=[cmd]))
                 for i, cmd in enumerate(("nvim", "codex", "claude"), 1)]

        class Tab(list):
            name = ""

        t = Tab(panes)
        boss.tab_for_id = lambda _: t
        for w in panes:
            t.active_window = w
            self.assertIs(tb._rail_lead(1), panes[1])


class HiddenAttention(unittest.TestCase):
    def test_tab_keeps_attention_when_a_minimised_agent_has_no_row(self):
        import time
        tb, boss = load_tab_bar()
        active = types.SimpleNamespace(id=3, overlay_parent=None)
        hidden = types.SimpleNamespace(id=4, _kirx_min="split")
        boss.tab_for_id = lambda tid: types.SimpleNamespace(active_window=active, windows=[active, hidden])
        panes = {"4": {"state": "waiting", "wid": "4", "ts_scan": time.monotonic()}}
        with patch.object(tb, "_panes_state", return_value=panes), patch.object(tb, "_active_window_info", return_value=("", [], "")):
            self.assertEqual(tb._tab_verdict(1)[0], "waiting")


if __name__ == "__main__":
    unittest.main()
