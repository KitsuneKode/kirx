import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "python"))


def load_keys_module():
    import kittymux_keysheet
    return kittymux_keysheet


def render_tpl(leader="ctrl+space"):
    text = open(os.path.join(ROOT, "kittymux-leader.conf.tpl"), encoding="utf-8").read()
    text = text.replace("@KITTYMUX_HOME@", "/opt/kittymux").replace("@KITTYMUX_LEADER@", leader)
    f = tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False)
    f.write(text)
    f.close()
    return f.name


class LeaderParseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_keys_module()
        cls.conf = render_tpl("ctrl+a")

    @classmethod
    def tearDownClass(cls):
        os.unlink(cls.conf)

    def test_leader_key_detected(self):
        leader, groups = self.mod.parse_leader(self.conf)
        self.assertEqual(leader, "ctrl+a")
        self.assertGreaterEqual(len(groups), 4)

    def test_every_mapping_has_a_description(self):
        _, groups = self.mod.parse_leader(self.conf)
        for group in groups:
            for key, desc in group:
                self.assertNotEqual(desc, "?", f"leader key {key!r} has no description comment")

    def test_key_names_are_humanized(self):
        _, groups = self.mod.parse_leader(self.conf)
        keys = {k for g in groups for k, _ in g}
        for want in ("h", "\\", "-", "=", "X", "P", ";", "?"):
            self.assertIn(want, keys)
        self.assertNotIn("backslash", keys)

    def test_digit_run_collapsed(self):
        _, groups = self.mod.parse_leader(self.conf)
        rows = [r for g in groups for r in g]
        self.assertIn(("1…9", "jump to tab N"), rows)
        self.assertFalse([r for r in rows if r[1] == "jump to tab 5"])

    def test_missing_file_is_empty_not_crash(self):
        leader, groups = self.mod.parse_leader("/nonexistent/leader.conf")
        self.assertEqual(groups, [])

def render_keys_conf():
    text = open(os.path.join(ROOT, "kittymux-keys.conf.tpl"), encoding="utf-8").read().replace("@KITTYMUX_HOME@", "/opt/kittymux")
    f = tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False)
    f.write(text)
    f.close()
    return f.name


class OverlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_keys_module()
        cls.conf = render_keys_conf()
        cls.sections = cls.mod.parse_conf(cls.conf) + cls.mod.extra_groups()

    @classmethod
    def tearDownClass(cls):
        os.unlink(cls.conf)

    def test_pane_and_tab_number_chords_are_described_by_what_they_do(self):
        rows = {}
        for n, rs in self.sections:
            for k, d in rs:
                rows[k] = (n, d)
        self.assertEqual(rows["ctrl+alt+1…9"], ("PANES", "go to pane"))
        self.assertNotIn("ctrl+alt+shift+1…9", rows)
        self.assertEqual(rows["alt+1…9"][0], "TABS")
        self.assertEqual(rows["alt+0"], ("TABS", "go to the last tab"))
        self.assertEqual(rows["ctrl+alt+0"][0], "PANES")
        self.assertIn("last pane", rows["ctrl+alt+0"][1])
        self.assertEqual(self.mod._humanize("nth_window 3"), "go to pane 4")

    def test_everything_kittymux_does_is_listed(self):
        text = " ".join(f"{n} {k} {d}" for n, rows in self.sections for k, d in rows)
        for want in ("SIDEBAR", "SCROLLBACK", "KITTY", "show or hide the sidebar", "right-click", "ctrl+alt+1", "ctrl+alt+e"):
            self.assertIn(want, text)

    def test_toggle_binding_closes_the_overlay_instead_of_stacking_another(self):
        tpl = open(os.path.join(ROOT, "kittymux-keys.conf.tpl"), encoding="utf-8").read()
        self.assertIn("map --when-focus-on 'cmdline:palette-kit.py and var:kittymux_modal_kind=keys' ctrl+alt+slash close_window", tpl)


class TemplateTests(unittest.TestCase):
    def test_one_shortcut_per_tab_action_and_session_picker(self):
        import kittymux_keymap as K
        maps = {K.chord_key(k): a for k, a in K.maps_in(os.path.join(ROOT, "kittymux-keys.conf.tpl"))}
        for key in ("left", "right", "up", "down", "w", "n"):
            with self.subTest(key=key):
                self.assertNotIn(K.chord_key("ctrl+alt+shift+" + key), maps)
        self.assertEqual(maps["ctrl+shift+,"], "move_tab_backward")
        self.assertEqual(maps["ctrl+shift+."], "move_tab_forward")
        self.assertIn("close-kit.py tab ctrl+shift+q", maps["ctrl+shift+q"])
        self.assertIn("mux-sessionizer", maps["ctrl+shift+space"])

    def test_a_linked_config_gives_its_shortcuts_too(self):
        import tempfile
        import kittymux_keymap as K
        with tempfile.TemporaryDirectory() as d:
            link = os.path.join(d, "kittymux-keys.conf")
            os.symlink(os.path.join(ROOT, "kittymux-keys.conf.tpl"), link)
            self.assertEqual(K.maps_in(link), K.maps_in(os.path.realpath(link)))
            self.assertTrue(K.maps_in(link))

    def test_projects_shortcuts_share_the_card_and_toggle(self):
        import kittymux_palette as P
        from pathlib import Path
        keys = Path(ROOT, "kittymux-keys.conf.tpl")
        leader = Path(ROOT, "kittymux-leader.conf.tpl").read_text()
        action = "kitten @KITTYMUX_HOME@/python/modal-kit.py projects"
        self.assertIn("map --mode leader shift+p " + action, leader)
        self.assertIn("map ctrl+alt+shift+p " + action, keys.read_text())
        self.assertIn("map --when-focus-on 'cmdline:palette-kit.py and var:kittymux_modal_kind=projects' ctrl+alt+shift+p close_window", keys.read_text())
        actions = P.actions(key_map=P.action_keys(fallback_tpl=str(keys)))
        projects = next(a for a in actions if a["action"]["id"] == "projects")
        self.assertEqual(projects["right"], "ctrl+alt+shift+p")

    def test_no_unrendered_placeholders_besides_known(self):
        text = open(os.path.join(ROOT, "kittymux-leader.conf.tpl"), encoding="utf-8").read()
        import re
        self.assertEqual(set(re.findall(r"@[A-Z_]+@", text)), {"@KITTYMUX_HOME@", "@KITTYMUX_LEADER@"})

    def test_uses_documented_kitty_syntax(self):
        text = open(os.path.join(ROOT, "kittymux-leader.conf.tpl"), encoding="utf-8").read()
        self.assertIn("map --new-mode leader --on-action end --on-unknown end", text)
        self.assertTrue(all(l.startswith(("map --mode leader ", "map --new-mode leader ", "#")) or not l.strip()
                            for l in text.splitlines()))



class OverlayCloseBindTests(unittest.TestCase):
    """Pressing an overlay's chord a second time must close it (or at least not stack another): every `--type=overlay` bind and every `kitten` bind needs
    a `--when-focus-on` twin on the same chord that runs `close_window`."""

    EXEMPT = {"ctrl+alt+b": "barview-kit.py has no window", "ctrl+alt+shift+b": "barview-kit.py has no window",
              "ctrl+alt+backslash": "barview-kit.py has no window",
              # the close guard is a no-UI kitten (it runs inside kitty, opens nothing): a second press is the answer to its question
              "ctrl+alt+q": "close-kit.py has no window", "ctrl+shift+w": "close-kit.py has no window",
              "ctrl+shift+q": "close-kit.py has no window",
              # tab navigation is a no-UI kitten too: it switches tabs and opens nothing
              "ctrl+tab": "tabnav-kit.py has no window", "ctrl+shift+tab": "tabnav-kit.py has no window",
              # back / forward / reopen are no-UI kittens: they move focus or open a pane, never an overlay
              "ctrl+alt+shift+comma": "focus-kit.py has no window", "ctrl+alt+shift+period": "focus-kit.py has no window",
              "ctrl+alt+shift+backspace": "focus-kit.py has no window",
              # floats are no-UI kittens too: they move a pane to its own OS window, never an overlay
              "ctrl+alt+shift+equal": "float-kit.py has no window", "ctrl+alt+shift+minus": "float-kit.py has no window"}

    def binds(self):
        tpl = open(os.path.join(ROOT, "kittymux-keys.conf.tpl"), encoding="utf-8").read()
        opens, closes = {}, set()
        for line in tpl.splitlines():
            parts = line.split(None, 3)
            if len(parts) >= 3 and parts[0] == "map" and parts[1] != "--when-focus-on" and parts[1] != "--new-mode" and parts[1] != "--mode":
                action = line.split(None, 2)[2]
                if action.startswith("launch --type=overlay") or action.startswith("kitten "):
                    opens[parts[1]] = action
            elif len(parts) >= 4 and parts[0] == "map" and parts[1] == "--when-focus-on" and line.rstrip().endswith("close_window"):
                closes.add(line.split()[-2])  # a quoted match can contain spaces
        return opens, closes

    def test_every_overlay_chord_has_a_close_twin(self):
        opens, closes = self.binds()
        missing = sorted(chord for chord in opens if chord not in closes and chord not in self.EXEMPT)
        self.assertEqual(missing, [], "these open an overlay but a second press would stack another: add `map --when-focus-on title:<t> <chord> close_window` and a --title")

    def test_the_exemptions_still_exist(self):
        opens, closes = self.binds()
        for chord in self.EXEMPT:
            self.assertIn(chord, opens)
            self.assertNotIn(chord, closes)


if __name__ == "__main__":
    unittest.main()
