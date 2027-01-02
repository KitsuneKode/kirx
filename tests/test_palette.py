import os
import sys
import unicodedata
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_palette as P  # noqa: E402
import kittymux_theme as T  # noqa: E402
import kittymux_ui as U  # noqa: E402

TOKYO = {"background": 0x1a1b26, "foreground": 0xc0caf5, "active_border_color": 0xbb9af7,
         "color9": 0xf7768e, "color10": 0x9ece6a, "color11": 0xe0af68, "color12": 0x7aa2f7}
LATTE = {"background": 0xeff1f5, "foreground": 0x4c4f69, "active_border_color": 0x1e66f5,
         "color9": 0xd20f39, "color10": 0x40a02b, "color11": 0xdf8e1d, "color12": 0x1e66f5}


def wide(s):
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def _plain(line) -> str:
    return "".join(s.text for s in line)


def kit(colors=TOKYO, **kw):
    return U.Kit(T.from_colors(colors), **kw)


TABS = [{"os": 1, "id": 11, "title": "api", "cwd": "/home/u/code/api", "panes": 1, "state": "waiting"},
        {"os": 1, "id": 12, "title": "web", "cwd": "/home/u/code/web", "panes": 3, "state": "working"},
        {"os": 1, "id": 13, "title": "notes", "cwd": "/home/u/plain/notes", "panes": 1, "state": ""}]
ROWS = [{"kind": "event", "agent": "claude", "tone": "urgent", "text": "◆  claude  api — Do you want to proceed?   3m",
         "action": {"op": "jump", "pid": 100, "w": 7, "ack": "1a2b-3"}},
        {"kind": "event", "agent": "claude", "tone": "", "text": "✓  claude  docs — finished   9m", "action": {"op": "jump", "pid": 100, "w": 8}},
        {"kind": "running", "agent": "claude", "tone": "active", "text": "⠙  claude  web   ~/code/web   working", "action": {"op": "jump", "pid": 100, "w": 9}},
        {"kind": "closed", "agent": "codex", "tone": "", "text": "↺  codex  old   ~/code/old   closed 2h ago · 3 runs", "action": {"op": "reopen", "key": "codex:abc"}},
        {"kind": "new", "agent": "claude", "tone": "", "text": "+  new claude   tab · ~/code/api   ◔ 5h 99% used", "action": {"op": "spawn", "agent": "claude", "where": "tab"}},
        {"kind": "more", "agent": "", "tone": "", "text": "⋯  2 settled", "action": {"op": "all"}},
        {"kind": "utility", "agent": "", "tone": "", "text": "≋  Usage   provider quotas", "action": {"op": "usage"}}]


class BuildTests(unittest.TestCase):
    def test_groups_come_in_order_and_each_keeps_its_own_order(self):
        items = P.build(TABS, ROWS)
        groups = [it["group"] for it in items]
        self.assertEqual(groups, sorted(groups, key=P.GROUPS.index))
        self.assertEqual([it["group"] for it in items][:3], ["Needs you", "Inbox", "Tabs"])
        self.assertEqual([it["title"] for it in items if it["group"] == "Tabs"], ["api", "web", "notes"])

    def test_the_tab_you_are_in_comes_last_and_what_needs_you_first(self):
        tabs = [dict(TABS[1], current=True), TABS[2], TABS[0]]
        self.assertEqual([it["title"] for it in P.from_tabs(tabs)], ["api", "notes", "web"])

    def test_running_agents_and_the_show_more_row_are_not_listed_twice(self):
        titles = " | ".join(it["title"] for it in P.build(TABS, ROWS))
        self.assertNotIn("working", titles)
        self.assertNotIn("settled", titles)

    def test_the_rows_own_glyph_is_replaced_by_our_mark(self):
        needs = next(it for it in P.build(TABS, ROWS) if it["group"] == "Needs you")
        self.assertTrue(needs["title"] == "api" and needs["agent"] == "claude")
        self.assertEqual(needs["mark"], ("●", "warm"))
        self.assertEqual(needs["action"]["op"], "jump")

    def test_tabs_carry_their_state_and_pane_count(self):
        tabs = {it["title"]: it for it in P.from_tabs(TABS)}
        self.assertEqual(tabs["api"]["mark"][1], "warm")
        self.assertEqual(tabs["web"]["right"], "3 panes")
        self.assertEqual(tabs["notes"]["right"], "")
        self.assertEqual(tabs["notes"]["detail"], "notes")
        self.assertEqual(tabs["api"]["action"], {"op": "focus-tab", "tab": 11})

    def test_a_new_agent_row_keeps_its_headroom_hint(self):
        new = next(it for it in P.build([], ROWS) if it["action"].get("op") == "spawn")
        self.assertEqual((new["title"], new["detail"]), ("Claude Code", "99% used"))

    def test_features_finds_the_single_settings_action(self):
        matches = P.filter_items(P.actions(), "features")
        self.assertEqual([item["title"] for item in matches], ["Settings"])
        self.assertEqual(matches[0]["action"], {"op": "run", "id": "settings"})

    def test_every_fixed_action_is_listed_and_points_at_a_known_id(self):
        acts = [it for it in P.actions()]
        self.assertEqual({a["action"]["id"] for a in acts}, (set(P.ACTIONS) | set(P.KITTY_ACTIONS)) - {"newsession"})      # New session sits with the sessions
        for it in acts:
            self.assertEqual(it["group"], "Actions")
            self.assertTrue(it.get("icon"), it["title"])

    def test_action_keys_read_from_real_keymap_and_unbound_is_empty(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            conf = os.path.join(d, "kittymux-keys.conf")
            with open(conf, "w", encoding="utf-8") as f:
                f.write(
                    "map ctrl+alt+shift+g launch --type=overlay --title kittymux-agent-new --cwd=current /x/bin/mux-agent-new\n"
                    "map ctrl+shift+enter launch --location=vsplit --cwd=current\n"
                    "map ctrl+alt+x kitten /x/python/modal-kit.py activity\n"
                )
            keys = P.action_keys(d)
            self.assertEqual(keys.get("newagent"), "ctrl+alt+shift+g")
            self.assertEqual(keys.get("splitright"), "ctrl+shift+enter")
            self.assertEqual(keys.get("activity"), "ctrl+alt+x")       # follows the live conf, not a hardcoded string
            self.assertEqual(keys.get("float", ""), "")                # removed from conf -> shows nothing
            self.assertEqual(keys.get("settings", ""), "")             # unbound -> shows nothing
            acts = {a["action"]["id"]: a for a in P.actions(key_map=keys)}
            self.assertEqual(acts["activity"]["right"], "ctrl+alt+x")
            self.assertEqual(acts["float"]["right"], "")
            self.assertEqual(acts["settings"]["right"], "")

    def test_chord_label_formats_linux_shortcuts(self):
        self.assertEqual(P.chord_label("ctrl+alt+shift+g"), "Ctrl Alt Shift G")
        self.assertEqual(P.chord_label("ctrl+shift+enter"), "Ctrl Shift Enter")
        self.assertEqual(P.chord_label("ctrl+alt+shift+equal"), "Ctrl Alt Shift =")
        self.assertEqual(P.chord_label("ctrl+alt+g"), "Ctrl Alt G")
        self.assertEqual(P.chord_label("ctrl+alt+slash"), "Ctrl Alt /")
        self.assertEqual(P.chord_label("ctrl+alt+shift+backspace"), "Ctrl Alt Shift Bksp")
        self.assertEqual(P.chord_label(""), "")

    def test_waiting_tabs_promote_to_needs_you_with_project_and_no_duplicates(self):
        tabs = [
            {"id": 1, "title": "Write the migration tests", "cwd": "/code/api", "panes": 1, "state": "waiting", "agent": "codex", "marks": ["codex"], "current": False},
            {"id": 2, "title": "geometry.py", "cwd": "/code/kirx", "panes": 1, "state": "", "agent": "", "marks": ["neovim"], "current": True},
        ]
        shown = P.filter_items(P.build(tabs, [], key_map={}), "")
        groups = [it["group"] for it in shown]
        self.assertEqual(groups[0], "Needs you")
        self.assertEqual(shown[0]["title"], "Write the migration tests")
        self.assertEqual(shown[0]["project"], "api")
        self.assertEqual([it["title"] for it in shown if it["group"] == "Tabs"], ["geometry.py"])
        self.assertEqual([it["project"] for it in shown if it["group"] == "Tabs"], ["kirx"])
        self.assertEqual([it["title"] for it in shown if it["group"] == "Actions"],
                         ["New agent...", "Split right", "Float this pane", "Activity", "Settings"])

    def test_junk_input_never_raises(self):
        for tabs in (None, 5, [None, 1, "x", {}, {"id": True}, {"id": "7"}, {"id": 5, "title": None, "cwd": None, "panes": "x", "state": 3}]):
            P.from_tabs(tabs)
        for rows in (None, 5, [None, {}, {"kind": "event"}, {"kind": "event", "action": 5}, {"kind": "new", "action": {}, "text": None, "agent": 7}]):
            P.from_rows(rows)
        P.build(None, None)

    def test_hostile_text_is_cleaned(self):
        tabs = [{"id": 1, "title": "a\x1b]0;x\x07b", "cwd": "/x/\x1bdir", "panes": 1, "state": ""}]
        rows = [{"kind": "closed", "agent": "co\x1bdex", "text": "↺  co\x1bdex  ti\x00tle", "action": {"op": "reopen", "key": "k"}}]
        for it in P.build(tabs, rows):
            for field in ("title", "detail", "agent", "right"):
                for ch in ("\x1b", "\x07", "\x00"):
                    self.assertNotIn(ch, it[field])


class EffectiveKeysTests(unittest.TestCase):
    """The palette prints the chord kitty would act on, so it reads the config the way kitty does."""
    ACT, SET = "kitten /x/python/modal-kit.py activity", "kitten /x/python/modal-kit.py settings"

    def keys(self, kitty, ours="", **files):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            for name, text in {"kitty.conf": kitty, "kittymux-keys.conf": ours, **{k + ".conf": v for k, v in files.items()}}.items():
                os.makedirs(os.path.dirname(os.path.join(d, name)), exist_ok=True)
                with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                    f.write(text)
            return P.action_keys(d)

    def test_a_modes_own_key_is_not_a_shortcut(self):
        for opt in ("--mode custom", "--mode=custom", "--when-focus-on title:x"):
            self.assertEqual(self.keys(f"map {opt} ctrl+x {self.ACT}\n"), {}, opt)
        self.assertEqual(self.keys(f"map ctrl+x {self.ACT}\nmap --new-mode m --timeout 3.0 ctrl+x\n"), {})

    def test_kitty_mod_is_the_configs_not_the_files(self):
        ours = f"map kitty_mod+x {self.ACT}\n"
        self.assertEqual(self.keys("include kittymux-keys.conf\nkitty_mod super\n", ours), {"activity": "super+x"})

    def test_sequences_keep_every_step(self):
        got = self.keys(f"map ctrl+x>ctrl+a {self.ACT}\nmap ctrl+y>ctrl+a {self.SET}\n")
        self.assertEqual(got, {"activity": "ctrl+x>ctrl+a", "settings": "ctrl+y>ctrl+a"})
        self.assertEqual(P.chord_label(got["activity"]), "Ctrl X, Ctrl A")

    def test_the_last_definition_wins_across_files(self):
        ours = f"map ctrl+alt+x {self.ACT}\n"
        self.assertEqual(self.keys("include kittymux-keys.conf\nmap ctrl+alt+x no_op\n", ours), {})
        self.assertEqual(self.keys("map ctrl+alt+x no_op\ninclude kittymux-keys.conf\n", ours), {"activity": "ctrl+alt+x"})
        self.assertEqual(self.keys("include kittymux-keys.conf\nclear_all_shortcuts yes\n", ours), {})

    def test_a_chord_and_a_sequence_that_starts_with_it_keep_only_the_later_one(self):
        chord, seq = f"map ctrl+x {self.SET}\n", f"map ctrl+x>ctrl+a {self.ACT}\n"
        self.assertEqual(self.keys(seq + chord), {"settings": "ctrl+x"})
        self.assertEqual(self.keys(chord + seq), {"activity": "ctrl+x>ctrl+a"})
        self.assertEqual(self.keys(seq + "map ctrl+x>ctrl+b no_op\n"), {"activity": "ctrl+x>ctrl+a"})

    def test_tabs_separate_words_as_spaces_do(self):
        self.assertEqual(self.keys(f"map\tctrl+x\t{self.ACT}\n"), {"activity": "ctrl+x"})
        self.assertEqual(self.keys(f"map ctrl+x {self.ACT}\nmap\tctrl+x\tno_op\n"), {})

    def test_includes_expand_variables_and_deep_globs(self):
        from unittest.mock import patch
        off = {"nested/deep/override": "map ctrl+x no_op\n"}
        for include in ("include $KMX_TEST_DIR/deep/override.conf", "globinclude **/override.conf"):
            with patch.dict(os.environ, {"KMX_TEST_DIR": "nested"}):
                self.assertEqual(self.keys(f"map ctrl+x {self.ACT}\n{include}\n", **off), {}, include)

    def test_a_config_too_big_to_read_shows_no_shortcuts(self):
        from unittest.mock import patch
        import kittymux_keymap as K
        with patch.object(K, "CONFIG_BYTES", 400):
            self.assertEqual(self.keys(f"map ctrl+x {self.ACT}\n"), {"activity": "ctrl+x"})
            self.assertEqual(self.keys(f"map ctrl+x {self.ACT}\ninclude big.conf\n", big="# filler\n" * 100), {})


class EventTabTests(unittest.TestCase):
    TWINS = [{"id": 1, "title": "task", "cwd": "/code/api", "panes": 1, "state": "", "marks": ["codex"], "windows": [7], "pid": 50},
             {"id": 2, "title": "task", "cwd": "/code/web", "panes": 1, "state": "", "marks": ["neovim"], "windows": [8], "pid": 50}]

    def asked(self, tabs, **action):
        row = {"kind": "event", "agent": "codex", "tone": "urgent", "text": "!  codex task \u2014 Run them?", "action": {"op": "jump", **action}}
        items = P.build(tabs, [row], key_map={})
        return next(it for it in items if it["action"]["op"] == "jump"), {it["action"]["tab"]: it for it in items if it["action"]["op"] == "focus-tab"}

    def test_an_event_takes_the_project_and_logo_of_its_own_pane(self):
        ev, tabs = self.asked(self.TWINS, pid=50, w="7")
        self.assertEqual((ev["project"], tuple(ev["marks"])), ("api", ("codex",)))
        self.assertTrue(tabs[1]["extra"])
        self.assertFalse(tabs[2].get("extra"))                       # a tab that only shares the title is still listed

    def test_another_kittys_pane_or_a_shared_title_borrows_nothing(self):
        nameless = [{k: v for k, v in t.items() if k not in ("windows", "pid")} for t in self.TWINS]
        for ev, _tabs in (self.asked(self.TWINS, pid=51, w="7"), self.asked(nameless, pid=50, w="7")):
            self.assertFalse(ev.get("project"))
            self.assertFalse(ev.get("marks"))

    def test_a_promoted_tab_keeps_its_mark_in_text(self):
        tabs = [{"id": 1, "title": "task", "cwd": "/w", "panes": 2, "state": "waiting", "agent": "", "marks": [""]}]
        it = next(i for i in P.build(tabs, [], key_map={}) if i["title"] == "task")
        self.assertEqual(it["group"], "Needs you")
        k = kit()
        self.assertIn(it["mark"][0], _plain(P._mark(k, it, k.p.bar)))


class LsTests(unittest.TestCase):
    def ls(self):
        return [{"id": 1, "tabs": [
            {"id": 11, "title": "api", "is_focused": False, "active_window_history": [101], "windows": [
                {"id": 101, "cwd": "/home/u/code/api", "title": "t", "cmdline": ["zsh"], "foreground_processes": []}]},
            {"id": 12, "title": "", "windows": [
                {"id": 102, "cwd": "/w", "title": "fallback title", "cmdline": ["zsh"]}, {"id": 103, "cwd": "/w", "title": "b", "cmdline": ["kitten", "x/palette-kit.py"]}]},
            {"id": 13, "title": "ghost", "windows": [{"id": 104, "cwd": "/", "title": "x", "cmdline": ["kitty", "+runpy", "from kittens.runner import main"]}]}]},
            {"id": 2, "tabs": [{"id": 21, "title": "other window", "windows": [{"id": 201, "cwd": "/o", "title": "o", "cmdline": ["sh"]}]}]}]

    def test_every_tab_with_a_real_pane_is_listed_across_os_windows(self):
        tabs = P.tabs_from_ls(self.ls(), {}, 103, 0.0)
        self.assertEqual([(t["os"], t["id"]) for t in tabs], [(1, 11), (1, 12), (2, 21)])

    def test_the_overlay_is_not_a_pane_and_marks_its_own_tab_current(self):
        tabs = {t["id"]: t for t in P.tabs_from_ls(self.ls(), {}, 103, 0.0)}
        self.assertEqual(tabs[12]["panes"], 1)
        self.assertTrue(tabs[12]["current"])
        self.assertFalse(tabs[11]["current"])
        self.assertNotIn(13, tabs)                       # a tab that is only an overlay is not a destination

    def test_title_falls_back_to_the_active_pane_and_is_cleaned(self):
        tabs = {t["id"]: t for t in P.tabs_from_ls(self.ls(), {}, 0, 0.0)}
        self.assertEqual(tabs[12]["title"], "fallback title")
        self.assertEqual(tabs[11]["cwd"], "/home/u/code/api")

    def test_junk_never_raises(self):
        for data in (None, 5, [None, 1, {}, {"tabs": None}, {"id": 1, "tabs": [None, {}, {"id": "x", "windows": [{}]}, {"id": 3, "windows": [None, {"id": 1}]}]}]):
            P.tabs_from_ls(data, None, 0, 0.0)


class MatchTests(unittest.TestCase):
    def setUp(self):
        self.items = P.build(TABS, ROWS)

    def titles(self, q):
        return [it["title"] for it in P.filter_items(self.items, q)]

    def test_no_query_is_the_grouped_list_without_its_long_tail(self):
        shown = [it for it in self.items if not it.get("extra")]
        self.assertEqual(P.filter_items(self.items, ""), shown)
        self.assertEqual(P.filter_items(self.items, "   "), shown)

    def test_new_agent_and_reopen_wait_for_a_query_so_default_stays_needs_you_tabs_actions(self):
        names = ["claude", "codex", "devin", "cursor-agent", "opencode", "agy", "grok"]
        rows = []
        for n in names:
            for where in ("tab", "vsplit"):
                rows.append({"kind": "new", "agent": n, "tone": "", "text": f"+  new {n}   {where}", "action": {"op": "spawn", "agent": n, "where": where}})
        items = P.build([], rows)
        default = [it["agent"] for it in P.filter_items(items, "") if it["action"].get("op") == "spawn"]
        self.assertEqual(default, [])
        found = [it["action"] for it in P.filter_items(items, "grok")]
        self.assertEqual({a["where"] for a in found}, {"tab", "vsplit"})
        self.assertEqual(len(P.filter_items(items, "split")), len(names) + 2)  # per-agent splits, Split right and auto split

    def test_every_word_must_match_somewhere(self):
        self.assertEqual(self.titles("api"), [t for t in self.titles("api")])
        self.assertTrue(all("api" in (it["title"] + it["detail"] + it["group"]).lower() for it in P.filter_items(self.items, "api")))
        self.assertEqual(self.titles("zzz nothing"), [])
        self.assertEqual(self.titles("api zzz"), [])

    def test_a_title_that_starts_with_the_word_beats_one_that_only_contains_it(self):
        items = [P._item("Tabs", "my web app"), P._item("Tabs", "web"), P._item("Tabs", "cobweb")]
        self.assertEqual([it["title"] for it in P.filter_items(items, "web")], ["web", "my web app", "cobweb"])

    def test_the_title_beats_the_detail(self):
        items = [P._item("Tabs", "other", detail="api folder"), P._item("Tabs", "api")]
        self.assertEqual([it["title"] for it in P.filter_items(items, "api")], ["api", "other"])

    def test_matching_ignores_case_and_looks_at_the_group_and_agent_too(self):
        self.assertIn("Join this tab into another", self.titles("JOIN"))
        self.assertTrue(any(it["agent"] == "codex" for it in P.filter_items(self.items, "codex")))
        self.assertTrue(any(it["group"] == "Actions" for it in P.filter_items(self.items, "actions")))

    def test_ties_keep_the_grouped_order(self):
        items = [P._item("Tabs", "same"), P._item("Agents", "same"), P._item("Actions", "same")]
        self.assertEqual([it["group"] for it in P.filter_items(items, "same")], ["Tabs", "Agents", "Actions"])


class CursorTests(unittest.TestCase):
    def test_typing_and_editing_reset_the_pick(self):
        c = P.Cursor()
        c.count = 5
        c.move(3)
        self.assertEqual(c.index, 3)
        c.type("ap")
        self.assertEqual((c.query, c.index), ("ap", 0))
        c.move(2)
        c.backspace()
        self.assertEqual((c.query, c.index), ("a", 0))
        c.type("x")
        c.clear()
        self.assertEqual((c.query, c.index), ("", 0))

    def test_moving_clamps_and_an_empty_list_stays_at_zero(self):
        c = P.Cursor()
        c.count = 3
        c.move(99)
        self.assertEqual(c.index, 2)
        c.move(-99)
        self.assertEqual(c.index, 0)
        c.count = 0
        c.move(5)
        self.assertEqual(c.index, 0)

    def test_non_printable_input_and_huge_pastes_are_bounded(self):
        c = P.Cursor()
        c.type("a\x1b[Ab\x00c")
        self.assertNotIn("\x1b", c.query)
        self.assertNotIn("\x00", c.query)
        c.type("z" * 5000)
        self.assertLessEqual(len(c.query), 200)


class ValidateTests(unittest.TestCase):
    def test_every_action_the_palette_builds_is_accepted_unchanged(self):
        for it in P.build(TABS, ROWS):
            ok = P.validate_action(it["action"], known_agents=("claude", "codex"))
            self.assertIsNotNone(ok, it["action"])
            for k, v in ok.items():
                self.assertEqual(str(it["action"].get(k)) if k == "w" else it["action"].get(k), v)

    def test_port_actions_stay_inside_kitty_and_never_accept_a_url_or_endpoint(self):
        for op in ("port", "port-stop", "port-local"):
            a = dict(op=op, port=5173)
            if op != "port-local":
                a["window"] = 2
                for bad in (0, -1, "2", None, True):
                    self.assertIsNone(P.validate_action(dict(a, window=bad), in_kitty=True))
            self.assertIsNone(P.validate_action(a))
            self.assertEqual(P.validate_action(dict(a, url="file:///tmp/example", endpoint="other"), in_kitty=True), a)
            for bad in (0, -1, 65536, True, "5173", 1.5, None):
                self.assertIsNone(P.validate_action(dict(a, port=bad), in_kitty=True))

    def test_anything_else_is_refused(self):
        bad = [{"op": "setup", "name": "../x"}, {"op": "setup", "name": "lake", "approved": True},
               {"op": "save-setup", "argv": ["id"]}, {"op": "fork", "tree": True, "stamp": "bad"},
               {"op": "fork", "stamp": "a"*64, "tree": False, "argv": ["id"]},
               {"op": "project", "path": "/", "do": "run"}, {"op": "project", "path": "relative", "do": "open"},
               {"op": "project", "path": "/", "do": "save", "argv": ["sh"]}, {"op": "project", "path": "/", "do": "away"},
               None, 5, "x", [], {}, {"op": "rm"}, {"op": "focus-tab"}, {"op": "focus-tab", "tab": -1}, {"op": "focus-tab", "tab": True},
               {"op": "focus-tab", "tab": "7"}, {"op": "focus-tab", "tab": 2 ** 41}, {"op": "jump", "pid": 1, "w": "x"}, {"op": "jump", "w": 5},
               {"op": "reopen", "key": "../../etc"}, {"op": "reopen", "key": "a b"}, {"op": "reopen", "key": "claude:a..b"}, {"op": "reopen", "key": "/etc/passwd"}, {"op": "reopen", "key": "nocolon"}, {"op": "reopen", "key": 5}, {"op": "reopen", "key": "x" * 500},
               {"op": "spawn", "agent": "Claude;rm", "where": "tab"}, {"op": "spawn", "agent": "claude", "where": "elsewhere"},
               {"op": "spawn", "agent": "--help", "where": "tab"}, {"op": "run", "id": "rm -rf"}, {"op": "run"}, {"op": "run", "id": ["join"]},
               {"op": "kitty", "id": "evil"}, {"op": "kitty"}, {"op": "undo-close"}, {"op": "left-end"}, {"op": "left-end", "pid": 7}, {"op": "left-end", "start": 7},
               *({"op": "rex-event", "id": v} for v in (None, 5, "", "../x", "a b", ["a"])), {"op": "rex-event"}, {"op": "rex-connect"},
               *({"op": "rex-connect", "host": v} for v in ("local", None, 5, "", "ssh://studio", "host:x", "host:../x", ["local"])),
               *({"op": "undo-close", "id": v} for v in (0, -1, True, "4", 1.5, None, [4], 2 ** 41)),
               *({"op": "left-end", "pid": v, "start": 5} for v in (1, 0, -1, True, "7", 1.5, None, 2 ** 41)),
               *({"op": "left-end", "pid": 7, "start": v} for v in (-1, True, "5", 1.5, None, [5], 2 ** 41))]
        for obj in bad:
            self.assertIsNone(P.validate_action(obj), obj)
        end = {"op": "kept-end", "pid": 7, "start": 5, "block": "block:x"}
        for obj in (end, {"op": "kept-on"}, {"op": "kept-off"}):         # kitty's own card only, never a program in a pane
            self.assertIsNone(P.validate_action(obj), obj)
            self.assertEqual(P.validate_action({**obj, "argv": ["id"]}, in_kitty=True), obj)
        for obj in ({"op": "kept-end"}, {"op": "kept-idle"}, *({**end, "pid": v} for v in (1, 0, -1, True, "7", 1.5, None)),
                    *({**end, "start": v} for v in (True, "5", 1.5, None, [5])), *({**end, "block": v} for v in (None, 5, ["block:x"]))):
            self.assertIsNone(P.validate_action(obj, in_kitty=True), obj)
        for good in ({"op": "undo-close", "id": 1}, {"op": "left-end", "pid": 2, "start": 0}):
            self.assertEqual(P.validate_action({**good, "argv": ["id"]}), good)

    def test_spawn_only_starts_agents_that_are_installed(self):
        a = {"op": "spawn", "agent": "gemini", "where": "tab"}
        self.assertIsNotNone(P.validate_action(a))
        self.assertIsNone(P.validate_action(a, known_agents=("claude", "codex")))
        self.assertIsNotNone(P.validate_action(a, known_agents=("gemini",)))

    def test_extra_keys_are_dropped_not_passed_through(self):
        out = P.validate_action({"op": "focus-tab", "tab": 3, "cmd": "rm -rf ~", "argv": ["x"]})
        self.assertEqual(out, {"op": "focus-tab", "tab": 3})
        out = P.validate_action({"op": "jump", "pid": 1, "w": 2, "ack": "ab-1", "evil": 1})
        self.assertEqual(out, {"op": "jump", "pid": 1, "w": "2", "ack": "ab-1"})
        self.assertNotIn("ack", P.validate_action({"op": "jump", "pid": 1, "w": 2, "ack": "no spaces; allowed"}))

    def test_every_fixed_action_has_a_kittymux_argv_that_is_a_known_verb(self):
        verbs = {"board", "find", "join", "notify", "sessions", "settings", "headers", "modal", "focus", "float", "quick", "rex"}
        self.assertEqual(P.ACTIONS["newsession"][2], ["sessions", "start"])
        # the look switches (Rex keeps every setting in its palette) may only flip a switch, never turn on one with a risk
        self.assertEqual(P.ACTIONS["trail"][2], ["settings", "toggle", "trail"])
        self.assertEqual(P.ACTIONS["headers"][2], ["headers", "cycle"])
        for key, (_title, _hint, argv) in P.ACTIONS.items():
            self.assertIn(argv[0], verbs, key)
            self.assertTrue(all(isinstance(a, str) and not a.startswith("-") for a in argv), key)


class ViewTests(unittest.TestCase):
    def items(self, extra=0):
        return P.build(TABS + [{"os": 1, "id": 100 + i, "title": f"tab {i}", "cwd": f"/x/{i}", "panes": 1, "state": ""} for i in range(extra)], ROWS)

    def test_every_line_is_exactly_as_wide_as_the_panel(self):
        for colors in (TOKYO, LATTE):
            for kw in ({}, {"cells": wide, "rounded": False}):
                k = kit(colors, **kw)
                for cols in (8, 20, 40, 64, 100):
                    for query in ("", "api", "zzz", "join"):
                        for rows in (1, 3, 8, 30):
                            v = P.view(self.items(4), query, 0, 0, cols, rows, k)
                            self.assertEqual(len(v.lines), rows)
                            for line in v.lines:
                                self.assertEqual(U.line_cells(line, k.cells), cols, (cols, query, rows))

    def test_the_grouped_list_has_headers_and_a_search_does_not(self):
        k = kit()
        grouped = "\n".join(_plain(x) for x in P.view(self.items(), "", 0, 0, 60, 30, k).lines)
        lines = [ln.strip() for ln in grouped.splitlines()]
        for g in ("Needs you", "Tabs", "Actions"):
            self.assertIn(g, lines)
        for hidden in ("Inbox", "Reopen", "New agent"):
            self.assertNotIn(hidden, lines)
        flat = "\n".join(_plain(x) for x in P.view(self.items(), "api", 0, 0, 60, 30, k).lines)
        self.assertNotIn("Needs you", flat.split("api")[0])

    def test_hits_map_rows_back_to_items_in_order_and_the_pick_is_marked(self):
        k = kit()
        v = P.view(self.items(), "", 3, 0, 60, 60, k)                      # room for every row: the hits are the whole list
        self.assertEqual([i for _y, i in v.hits], list(range(v.count)), v.hits)
        y = next(y for y, i in v.hits if i == 3)
        filled = [n for n, line in enumerate(v.lines) if line and all(sp.bg not in (k.p.bar, None) for sp in line)]
        self.assertEqual(filled, [y])                                      # one row on a lighter surface, no second mark

    def test_typed_letters_are_lit_and_shortcuts_are_formatted(self):
        k = kit()
        items = P.build(TABS, ROWS, key_map={"join": "ctrl+alt+shift+j"})
        v = P.view(items, "join", 0, 0, 60, 10, k)
        row = v.lines[v.hits[0][0]]
        self.assertTrue(any(sp.text.lower() == "join" and sp.bold for sp in row))
        self.assertIn("Ctrl Alt Shift J", _plain(row))

    def test_scrolling_keeps_the_pick_visible_with_its_group_header(self):
        k = kit()
        items = self.items(40)
        for index in (0, 5, 20, 45, len(P.filter_items(items, "")) - 1):
            v = P.view(items, "", index, 0, 60, 8, k)
            self.assertIn(index, [i for _y, i in v.hits])
            again = P.view(items, "", index, v.scroll, 60, 8, k)
            self.assertEqual(again.scroll, v.scroll)

    def test_nothing_matching_says_so(self):
        v = P.view(self.items(), "zzzz", 0, 0, 60, 6, kit())
        self.assertEqual(v.count, 0)
        self.assertEqual(v.hits, [])

    def test_an_empty_world_is_just_the_fixed_actions(self):
        v = P.view(P.build([], []), "", 0, 0, 60, 10, kit())
        self.assertEqual([i["title"] for i in P.filter_items(P.build([], []), "")],
                         ["New agent...", "Split right", "Float this pane", "Activity", "Settings"])
        self.assertEqual(v.count, len(P.ALWAYS))

    def test_junk_arguments_never_raise(self):
        k = kit()
        for index in (-5, 999, None if False else 0):
            for scroll in (-9, 99):
                P.view(self.items(), "", index, scroll, 1, 1, k)
                P.view([], "x", index, scroll, 8, 0, k)


class OverlayTitleTests(unittest.TestCase):
    def test_the_tab_under_the_palette_keeps_its_panes_title(self):
        """Grok on the trial branch: kitty names a tab after its active window, which is the palette while it is open."""
        ls = [{"id": 1, "tabs": [{"id": 3, "title": "palette", "windows": [
            {"id": 5, "title": "nvim notes.md", "cmdline": ["nvim"], "cwd": "/w"},
            {"id": 9, "title": "palette", "cmdline": ["kitten", "/x/palette-kit.py"], "cwd": "/w"}]}]}]
        tabs = P.tabs_from_ls(ls, {}, 9, 0.0)
        self.assertEqual(tabs[0]["title"], "nvim notes.md")


class SessionTests(unittest.TestCase):
    """Rex's session picker, in the palette: the sessions this kitty has open, the current one marked, and New session."""

    def test_sessions_come_from_ls_with_their_tab_counts_and_the_current_one(self):
        ls = [{"tabs": [{"windows": [{"id": 5, "session_name": "quiet-harbor"}]},
                        {"windows": [{"id": 6, "session_name": "quiet-harbor"}]},
                        {"windows": [{"id": 7, "session_name": "amber-ridge"}]}]}]
        got = P.sessions_from_ls(ls, 7)
        self.assertEqual(got, [{"name": "amber-ridge", "tabs": 1, "current": True}, {"name": "quiet-harbor", "tabs": 2, "current": False}])
        items = [it for it in P.build([], [], got) if it["group"] == "Sessions"]
        self.assertEqual([it["title"] for it in items], ["amber-ridge", "quiet-harbor", "New session"])
        self.assertEqual(items[1]["action"], {"op": "session", "name": "quiet-harbor"})
        self.assertEqual(items[2]["action"], {"op": "run", "id": "newsession"})

    def test_the_current_session_is_the_one_of_your_window_even_in_a_mixed_tab(self):
        ls = [{"tabs": [{"windows": [{"id": 5, "session_name": "b-work"}, {"id": 6, "session_name": "a-moved"}]}]}]
        got = P.sessions_from_ls(ls, 5)
        self.assertEqual([x["name"] for x in got if x["current"]], ["b-work"])     # not the alphabetically first one

    def test_outside_any_named_session_none_is_the_current_one(self):
        ls = [{"tabs": [{"windows": [{"id": 5}]}, {"windows": [{"id": 6, "session_name": "calm-canyon"}]}]}]
        got = P.sessions_from_ls(ls, 5)
        self.assertEqual(got, [{"name": "calm-canyon", "tabs": 1, "current": False}])
        items = [it for it in P.build([], [], got) if it["group"] == "Sessions"]
        self.assertEqual([it["title"] for it in items], ["calm-canyon", "New session"])

    def test_a_session_action_is_validated(self):
        self.assertEqual(P.validate_action({"op": "session", "name": "quiet-harbor"}), {"op": "session", "name": "quiet-harbor"})
        for bad in ("", "../etc", "x" * 80, "a;rm -rf /", "-flag"):
            self.assertIsNone(P.validate_action({"op": "session", "name": bad}), bad)

    def test_without_sessions_there_is_no_group(self):
        self.assertFalse(any(it["group"] == "Sessions" for it in P.build([], [])))


class MiddleTests(unittest.TestCase):
    def test_a_long_folder_keeps_both_ends(self):
        out = P.middle("t3-f159fd72-983b1ea757bb0654", P.DETAIL_MAX)
        self.assertEqual(len(out), P.DETAIL_MAX)
        self.assertTrue(out.startswith("t3-f159") and out.endswith("0654") and "…" in out)
        self.assertEqual(P.middle("api", P.DETAIL_MAX), "api")


class GapTests(unittest.TestCase):
    """The card version of the palette puts a blank line between groups; the line count it is sized by agrees with the view."""

    def test_groups_are_spaced_and_the_count_matches(self):
        import kittymux_ui as U
        import kittymux_theme as TH
        kit = U.Kit(TH.from_colors({}), cells=len)
        items = P.build([{"id": 1, "title": "main", "cwd": "/a", "panes": 1}], [])
        n = P.list_lines(items, "", gap=True)
        v = P.view(items, "", 0, 0, 60, n, kit, gap=True)
        self.assertEqual(len(v.lines), n)
        texts = ["".join(s.text for s in line).strip() for line in v.lines]
        i = texts.index("Actions")
        self.assertEqual(texts[i - 1], "")                     # a blank line before every group but the first
        self.assertNotEqual(texts[0], "")
        self.assertEqual(P.list_lines(items, "main"), len(P.filter_items(items, "main")))


class RexPaletteTests(unittest.TestCase):
    def test_running_row_keeps_state_and_age_with_a_long_folder(self):
        row = dict(name="calm-otter", program="python3.14", folder="/demo/long-project-path/project",
                   state="waiting", age="32m", session_id="", window_id="", block_id="")
        items = P.running_items([row])
        self.assertEqual(P.filter_items(items, "long-project-path"), items)
        for cols in (46, 60):
            view = P.view(items, "", 0, 0, cols, 3, kit())
            line = _plain(view.lines[view.hits[0][0]])
            for label in ("calm-otter", "python3.14", "waiting", "32m"):
                self.assertIn(label, line)
        self.assertIn("project", line)


    def test_grouped_hosts_shortcuts_and_filter_or_create(self):
        from kittymux_rex import Host, Session
        session = "session:0a1b2c3d-0000-4000-8000-000000000001"
        remote = "host:0a1b2c3d-0000-4000-8000-000000000002"
        hosts = (Host("local", "laptop", (Session(session, "calm-otter", 2, 3, "waiting"),)),
                 Host(remote, "studio", (Session(session, "build", 1, 1, "working"),)))
        items = P.build([], [], [], hosts)
        one = P.shortcut_item(P.filter_items(items, ""), "", "1")
        self.assertEqual(one["action"], {"op": "rex-session", "host": "local", "id": session})
        self.assertEqual(one["detail"], "2 windows · 3 blocks")
        self.assertEqual(P.shortcut_item(items, "", "2")["action"]["host"], remote)
        self.assertIsNone(P.shortcut_item(items, "build", "1"))
        self.assertEqual(P.filter_items(items, "studio")[0]["title"], "build")
        self.assertEqual(P.filter_items(items, "garden")[0]["action"], {"op": "rex-create", "name": "garden"})
        self.assertFalse(P.filter_items(items, "--help"))
        rendered = P.view(items, "", 0, 0, 64, 40, kit())
        self.assertEqual(P.list_lines(items, "", gap=False), len(rendered.hits) + 4)
        self.assertIn("Rex · studio", "".join(s.text for line in rendered.lines for s in line))

    def test_rejects_short_rex_ids_and_arbitrary_endpoints(self):
        session = "session:0a1b2c3d-0000-4000-8000-000000000001"
        for action in [
            {"op": "rex-session", "host": "unix:///tmp/elsewhere", "id": session},
            {"op": "rex-session", "host": "local", "id": "calm-otter"},
            {"op": "rex-session", "host": "local", "id": session + "\n"},
            {"op": "rex-create", "name": "--help"},
        ]:
            self.assertIsNone(P.validate_action(action))


class TabLogosTests(unittest.TestCase):
    def test_sheets_come_in_the_sidebars_order(self):
        import kittymux_palette as P
        wins = [{"id": i, "title": c, "cmdline": [c], "is_active": c == "git", "foreground_processes": [{"cmdline": [c]}]}
                for i, c in enumerate(("zsh", "git", "nvim", "claude"), 1)]
        tab, = P.tabs_from_ls([{"id": 1, "tabs": [{"id": 5, "title": "t", "active_window_history": [2], "windows": wins}]}], {}, 2, 0.0)
        self.assertEqual(tuple(tab["marks"]), ("git", "claude", "neovim", ""))


if __name__ == "__main__":
    unittest.main()


class TabNameTests(unittest.TestCase):
    def test_home_shell_and_real_task_match_sidebar_names(self):
        import tempfile
        from unittest.mock import patch
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = patch.dict("os.environ", {"HOME": home.name})
        env.start()
        self.addCleanup(env.stop)
        git = patch("kittymux_git.info", return_value=None)      # even a temporary folder can be inside a checkout
        git.start()
        self.addCleanup(git.stop)
        def row(program, title):
            win = dict(id=1, cmdline=[program], title=title, cwd=home.name,
                       foreground_processes=[dict(cmdline=[program])])
            tab = dict(id=2, title=title, windows=[win])
            return P.from_tabs(P.tabs_from_ls([dict(tabs=[tab])], {}, 1, 0))[0]
        for name, title, expected in (("zsh", "~", "zsh"), ("zsh", "notes", "notes"),
                                      ("claude", "Claude Code", "Claude"),
                                      ("codex", "✳ **Fix login**.", "Fix login")):
            with self.subTest(name=name, title=title):
                item = row(name, title)
                self.assertEqual((item["title"], item["detail"]), (expected, "home"))

    def test_a_program_is_never_read_from_its_arguments(self):
        for cmd, title, expected in ((["git", "commit", "-m", "vim"], "", "git"), (["git", "diff", "--", "src/nvim"], "", "git"),
                                     (["sudo", "nvim", "a"], "", "nvim"), (["python3", "app.py"], "", "python"),
                                     (["git", "commit", "-m", "vim"], "Release notes", "Release notes")):
            win = dict(id=1, title=title, cwd="/code/api", foreground_processes=[dict(cmdline=cmd)])
            tab, = P.tabs_from_ls([dict(tabs=[dict(id=2, title=title, windows=[win])])], {}, 1, 0)
            with self.subTest(cmd=cmd, title=title):
                self.assertEqual(tab["title"], expected)

    def test_attached_shell_does_not_show_a_generated_window_number(self):
        cmd = ["python3", "/bin/kirx", "rex", "attach", "-S", "/tmp/example.sock", "--", "block:example"]
        win = dict(id=1, title="shell", cwd="/code/api", foreground_processes=[dict(cmdline=cmd)])
        tab = dict(id=2, title="Window 00000001", windows=[win])
        item, = P.tabs_from_ls([dict(tabs=[tab])], {}, 1, 0)
        self.assertEqual(item["title"], "shell")

    def test_an_attention_event_uses_the_live_name_after_a_rename(self):
        event = dict(kind="event", agent="codex", tone="urgent", text="codex Old name — Run?",
                     action={"op": "jump", "w": "2", "pid": 12})
        item = P.build([dict(id=1, pid=12, windows=[2], title="New name")], [event])[0]
        self.assertEqual((item["title"], item["detail"]), ("New name", "Run?"))
