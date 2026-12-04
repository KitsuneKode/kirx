import kmx_tmp  # noqa: F401  (temp dirs made here are removed at exit)
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_agents as A  # noqa: E402


class ResetCountdownTests(unittest.TestCase):
    def test_a_limited_tab_with_a_known_reset_counts_down_to_it(self):
        self.assertEqual(A.state_age("limited", 0.0, 1000.0, reset_at=1000 + 12 * 60 + 5, wall=1000), "\u21bb12m")
        self.assertEqual(A.state_age("limited", 0.0, 1000.0, reset_at=1000 + 3 * 3600 + 100, wall=1000), "\u21bb3h")
        self.assertEqual(A.state_age("limited", 0.0, 1000.0, reset_at=1000 + 20, wall=1000), "\u21bb1m")      # never "0m": it is about to lift
        # a countdown rounds to the nearest unit: 1h59m left is "2h" (the agent's own "resets in 2h" beside it), 1h20m is "1h"
        self.assertEqual(A.state_age("limited", 0.0, 1000.0, reset_at=1000 + 7140, wall=1000), "\u21bb2h")
        self.assertEqual(A.state_age("limited", 0.0, 1000.0, reset_at=1000 + 4800, wall=1000), "\u21bb1h")
        self.assertEqual(A.state_age("limited", 0.0, 1000.0, reset_at=1000 + 3590, wall=1000), "\u21bb1h")

    def test_without_a_reset_or_once_it_has_passed_it_is_how_long_ago_as_before(self):
        self.assertEqual(A.state_age("limited", 100.0, 100.0 + 600), "10m")
        self.assertEqual(A.state_age("limited", 100.0, 100.0 + 600, reset_at=None, wall=5), "10m")
        self.assertEqual(A.state_age("limited", 100.0, 100.0 + 600, reset_at=3, wall=5), "10m")
        self.assertEqual(A.state_age("limited", 100.0, 100.0 + 600, reset_at="x", wall=5), "10m")

    def test_other_states_ignore_a_reset(self):
        self.assertEqual(A.state_age("waiting", 100.0, 100.0 + 600, reset_at=10**10, wall=5), "10m")


class AgentTests(unittest.TestCase):
    def test_finds_agent_by_basename(self):
        self.assertEqual(A.agent_in(["/usr/bin/node", "/home/u/.local/bin/claude"]), "claude")

    def test_none_for_shell(self):
        self.assertIsNone(A.agent_in(["zsh"]))

    def test_case_insensitive(self):
        self.assertEqual(A.agent_in(["/opt/Codex"]), "codex")

    def test_brands_are_rgb_ints(self):
        for name, agent in A.AGENTS.items():
            self.assertTrue(0 <= agent.brand <= 0xFFFFFF, name)
            self.assertTrue(agent.glyph, name)


class ResolveStatusTests(unittest.TestCase):
    NOW = 1000.0

    def test_no_agent_is_blank_even_with_status(self):
        self.assertEqual(A.resolve_status({"status": "working"}, False, self.NOW), "")

    def test_explicit_beats_fresh_title(self):
        self.assertEqual(A.resolve_status({"status": "waiting", "ts_title": self.NOW - 1}, True, self.NOW), "waiting")

    def test_explicit_done_and_idle(self):
        self.assertEqual(A.resolve_status({"status": "done"}, True, self.NOW), "done")
        self.assertEqual(A.resolve_status({"status": "idle"}, True, self.NOW), "idle")

    def test_a_fresh_error_verdict_is_error(self):
        self.assertEqual(A.resolve_status({"state": "error", "ts_scan": self.NOW}, True, self.NOW), "error")
        self.assertEqual(A.fresh_verdict({"state": "error", "ts_scan": self.NOW}, self.NOW), "error")

    def test_unknown_explicit_falls_back(self):
        self.assertEqual(A.resolve_status({"status": "bogus", "ts_title": self.NOW - 1}, True, self.NOW), "working")

    def test_missing_entry_is_idle_not_working(self):
        self.assertEqual(A.resolve_status(None, True, self.NOW), "idle")      # no evidence, no claim

    def test_quiet_title_is_never_waiting(self):
        self.assertEqual(A.resolve_status({"ts_title": self.NOW - 16}, True, self.NOW), "idle")
        self.assertEqual(A.resolve_status({"ts_title": self.NOW - 600}, True, self.NOW), "idle")

    def test_fresh_title_is_working(self):
        self.assertEqual(A.resolve_status({"ts_title": self.NOW - 3}, True, self.NOW), "working")

    def test_zero_title_ts_is_idle(self):
        self.assertEqual(A.resolve_status({"ts_title": 0}, True, self.NOW), "idle")

    def test_fresh_scanner_verdict_beats_hooks_and_titles(self):
        e = {"state": "working", "ts_scan": self.NOW - 1, "status": "waiting", "ts_title": self.NOW - 99}
        self.assertEqual(A.resolve_status(e, True, self.NOW), "working")

    def test_stale_scanner_verdict_is_ignored(self):
        e = {"state": "working", "ts_scan": self.NOW - 60, "status": "waiting"}
        self.assertEqual(A.resolve_status(e, True, self.NOW), "waiting")      # degrade to the hook

    def test_limited_is_a_state_and_needs_you(self):
        e = {"state": "limited", "ts_scan": self.NOW}
        self.assertEqual(A.resolve_status(e, True, self.NOW), "limited")
        self.assertIn("limited", A.NEEDS_YOU)
        self.assertIn("waiting", A.NEEDS_YOU)
        self.assertNotIn("working", A.NEEDS_YOU)

    def test_scanner_verdict_without_agent_is_blank(self):
        self.assertEqual(A.resolve_status({"state": "working", "ts_scan": self.NOW}, False, self.NOW), "")


class MergeScanTests(unittest.TestCase):
    def test_merges_verdicts_into_hook_entries(self):
        panes = {"7": {"status": "waiting", "msg": "x"}}
        scan = {"7": {"state": "working", "reason": "", "ts_scan": 5.0, "ts_state": 4.0},
                "9": {"state": "idle", "ts_scan": 5.0}}
        out = A.merge_scan(panes, scan)
        self.assertEqual(out["7"]["status"], "waiting")
        self.assertEqual(out["7"]["state"], "working")
        self.assertEqual(out["9"]["state"], "idle")
        self.assertNotIn("state", panes["7"])                                  # inputs untouched

    def test_garbage_is_ignored(self):
        self.assertEqual(A.merge_scan(None, None), {})
        self.assertEqual(A.merge_scan({"1": "junk"}, {"2": 5}), {})

    def test_load_panes_reads_sibling_scan_file(self):
        import json, tempfile
        d = tempfile.mkdtemp()
        json.dump({"3": {"status": "done"}}, open(os.path.join(d, "panes-42.json"), "w"))
        json.dump({"3": {"state": "idle", "ts_scan": 1.0}}, open(os.path.join(d, "scan-42.json"), "w"))
        out = A.load_panes(os.path.join(d, "panes-42.json"))
        self.assertEqual((out["3"]["status"], out["3"]["state"]), ("done", "idle"))
        self.assertEqual(A.load_panes(os.path.join(d, "panes-nope.json")), {})


class AgentTableTests(unittest.TestCase):
    def test_antigravity_is_recognised_by_both_names(self):
        self.assertEqual(A.agent_in(["/home/u/.local/bin/agy"]), "agy")
        self.assertEqual(A.agent_in(["node", "/opt/antigravity/bin/antigravity"]), "antigravity")
        self.assertEqual(A.agent_in(["/opt/kittymux/bin/mux-pty", "--", "claude"]), "claude")
        self.assertEqual(A.agent_in(["mux-pty", "--", "droid"]), "droid")          # strict names only match as the command
        self.assertIsNone(A.agent_in(["mux-pty", "--"]))
        self.assertEqual(A.AGENTS["agy"], A.AGENTS["antigravity"])

    def test_every_agent_with_a_pua_glyph_is_in_the_icon_font(self):
        import re
        src = open(os.path.join(os.path.dirname(__file__), "..", "tools", "build-icons.py"), encoding="utf-8").read()
        count = len(re.findall(r"\(0x10EA[0-9A-F]{2}, ", src))
        bmp = {ord(a.glyph) for a in A.AGENTS.values() if len(a.glyph) == 1 and 0xE0D8 <= ord(a.glyph) <= 0xE1FF}
        self.assertTrue(bmp)
        self.assertLessEqual(max(bmp) - 0xE0D8, count - 1)                    # every glyph has an icon behind it


class PickerStateTests(unittest.TestCase):
    def test_error_is_kept_and_idle_is_not(self):
        self.assertEqual(A.picker_state("error"), "error")
        self.assertEqual(A.picker_state("waiting"), "waiting")
        self.assertEqual(A.picker_state("idle"), "")
        self.assertEqual(A.picker_state(""), "")


class MsgTests(unittest.TestCase):
    def test_msg_only_for_waiting_limited_and_done(self):
        e = {"msg": "needs approval"}
        self.assertEqual(A.resolve_msg(e, "waiting"), "needs approval")
        self.assertEqual(A.resolve_msg(e, "done"), "needs approval")
        self.assertEqual(A.resolve_msg(e, "limited"), "needs approval")
        self.assertEqual(A.resolve_msg({"reason": "build failed"}, "error"), "build failed")
        self.assertEqual(A.resolve_msg({"msg": "hook says", "reason": "build failed"}, "error"), "build failed")
        self.assertEqual(A.resolve_msg(e, "working"), "")
        self.assertEqual(A.resolve_msg(e, ""), "")

    def test_missing(self):
        self.assertEqual(A.resolve_msg(None, "waiting"), "")

    def test_screen_reason_fills_in_when_no_hook_message(self):
        e = {"reason": "Do you want to proceed?"}
        self.assertEqual(A.resolve_msg(e, "waiting"), "Do you want to proceed?")
        self.assertEqual(A.resolve_msg(e, "done"), "")                         # a finished agent has no open question
        self.assertEqual(A.resolve_msg({"msg": "hook says", "reason": "screen says"}, "waiting"), "hook says")

    def test_state_glyphs_distinct(self):
        self.assertEqual(len(set(A.STATE_GLYPH.values())), len(A.STATE_GLYPH))


class SpinnerTests(unittest.TestCase):
    def test_working_animates_through_all_frames(self):
        frames = {A.state_glyph("working", t / A.SPINNER_FPS) for t in range(len(A.SPINNER))}
        self.assertEqual(frames, set(A.SPINNER))

    def test_frame_is_a_pure_function_of_time(self):
        self.assertEqual(A.state_glyph("working", 3.14), A.state_glyph("working", 3.14))

    def test_static_states(self):
        self.assertEqual({A.state_glyph("working", t / A.SPINNER_FPS, animate=False) for t in range(40)}, {A.SPINNER[0]})   # motion off: one still frame
        self.assertEqual(A.state_glyph("waiting"), "!")
        self.assertEqual(A.state_glyph("done"), "✓")
        self.assertEqual(A.state_glyph("error"), "✕")
        self.assertEqual(A.state_glyph("unread"), "•")
        self.assertEqual(A.state_glyph(""), "")
        self.assertEqual(A.state_glyph("idle"), "")

    def test_spinner_is_a_turning_circle_not_dots(self):
        # braille dots read as a menu button at the row's end (kittymux-ui skill)
        self.assertEqual(A.SPINNER, "◐◓◑◒")
        self.assertFalse(any(0x2800 <= ord(c) <= 0x28FF for c in A.SPINNER))


class ToolTests(unittest.TestCase):
    def test_plain_shell_has_no_glyph(self):
        self.assertIsNone(A.tool_in([["zsh"], ["-zsh"]]))

    def test_editor_wins_over_node_child(self):
        self.assertEqual(A.tool_in([["node", "x.js"], ["nvim", "a.py"]]), "nvim")

    def test_only_program_counts_not_arguments(self):
        self.assertEqual(A.tool_in([["git", "commit", "-m", "vim"]]), "git")
        self.assertIsNone(A.tool_in([["zsh", "-c", "echo nvim"]]))

    def test_wrapper_separator(self):
        self.assertEqual(A.tool_in([["zsh", "/x/trmw", "--profile", "font", "--", "nvim", "f"]]), "nvim")

    def test_env_sudo_wrappers(self):
        self.assertEqual(A.tool_in([["sudo", "-E", "htop"]]) or A.tool_in([["sudo", "htop"]]), "htop")
        self.assertEqual(A.tool_in([["env", "docker", "ps"]]), "docker")

    def test_full_paths_and_case(self):
        self.assertEqual(A.tool_in([["/usr/bin/SSH", "host"]]), "ssh")

    def test_all_glyphs_are_single_codepoints_in_nerd_ranges(self):
        for name, glyph in A.TOOLS.items():
            self.assertEqual(len(glyph), 1, name)
            cp = ord(glyph)
            self.assertTrue(0xE000 <= cp <= 0xF8FF or 0xF0000 <= cp <= 0xFFFFD, f"{name} U+{cp:X}")

    def test_agents_and_tools_dont_collide(self):
        self.assertFalse(set(A.TOOLS) & set(A.AGENTS))


class SanitizeTests(unittest.TestCase):
    def test_control_and_escape_sequences_neutralised(self):
        evil = "ok\x1b[2J\x1b]0;pwned\x07\x9b31m\r\nnext\x00"
        out = A.sanitize_text(evil)
        self.assertFalse(any(ord(c) < 32 or ord(c) == 127 or 0x80 <= ord(c) < 0xA0 for c in out))
        self.assertIn("ok", out)

    def test_bounded_and_single_line(self):
        self.assertEqual(len(A.sanitize_text("x" * 500)), 120)
        self.assertNotIn("\n", A.sanitize_text("a\nb\tc"))

    def test_resolve_msg_applies_it(self):
        self.assertEqual(A.resolve_msg({"msg": "hi\x1b[31m"}, "waiting"), "hi [31m")

    def test_printable_unicode_survives(self):
        self.assertEqual(A.sanitize_text("Approve: rm -rf node_modules? ✓ 日本"), "Approve: rm -rf node_modules? ✓ 日本")


class TabVerdictTests(unittest.TestCase):
    NOW = 1000.0

    def panes(self, **states):
        return {wid: {"state": st, "ts_scan": self.NOW - 1.0} for wid, st in states.items()}

    def test_a_question_in_a_background_split_lights_the_tab(self):
        panes = self.panes(**{"1": "idle", "2": "waiting"})
        self.assertEqual(A.tab_verdict(panes, [1, 2], 1, True, self.NOW), ("waiting", "2"))

    def test_most_important_state_wins(self):
        panes = self.panes(**{"1": "working", "2": "done", "3": "limited"})
        self.assertEqual(A.tab_verdict(panes, [1, 2, 3], 1, True, self.NOW), ("limited", "3"))

    def test_active_pane_wins_ties(self):
        panes = self.panes(**{"1": "waiting", "2": "waiting"})
        self.assertEqual(A.tab_verdict(panes, [2, 1], 1, True, self.NOW), ("waiting", "1"))

    def test_stale_background_verdicts_are_ignored(self):
        panes = {"1": {"state": "idle", "ts_scan": self.NOW - 1}, "2": {"state": "waiting", "ts_scan": self.NOW - 60}}
        self.assertEqual(A.tab_verdict(panes, [1, 2], 1, True, self.NOW)[0], "idle")

    def test_active_shell_with_agent_elsewhere_shows_the_agent(self):
        panes = self.panes(**{"2": "working"})
        self.assertEqual(A.tab_verdict(panes, [1, 2], 1, False, self.NOW), ("working", "2"))

    def test_no_agents_means_no_state(self):
        self.assertEqual(A.tab_verdict({}, [1, 2], 1, False, self.NOW), ("", ""))


class MascotGlyphTests(unittest.TestCase):
    def test_the_glyph_is_in_the_icon_font(self):
        try:
            from fontTools.ttLib import TTFont
        except ImportError:
            self.skipTest("fontTools is not installed")
        cmap = TTFont(os.path.join(os.path.dirname(__file__), "..", "assets", "kittymux-icons.ttf")).getBestCmap()
        self.assertIn(ord(A.MASCOT_GLYPH), cmap)

    def test_only_a_kitty_that_started_after_the_font_was_installed_draws_it(self):
        import tempfile
        f = tempfile.NamedTemporaryFile(delete=False)
        f.close()
        mtime = os.stat(f.name).st_mtime
        self.assertTrue(A.glyph_font_loaded(f.name, mtime + 100))        # kitty started after the install
        self.assertFalse(A.glyph_font_loaded(f.name, mtime - 100))       # installed while kitty was running: still a box
        self.assertTrue(A.glyph_font_loaded(f.name, mtime - 1.5))         # /proc start times are only accurate to ~1 s
        self.assertFalse(A.glyph_font_loaded(f.name + ".missing", mtime))
        os.unlink(f.name)

    def test_a_reinstall_of_the_same_font_does_not_hide_the_glyph_a_changed_font_does(self):
        """Every `kittymux upgrade` used to rewrite the font and bump its timestamp: the mascot vanished from every running kitty although nothing changed."""
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".ttf", delete=False) as f:
            f.write(b"font-with-the-mascot")
        os.utime(f.name, (1000, 1000))
        start, remembered = 5000.0, {}                                      # the kitty started at 5000, after the install
        self.assertTrue(A.glyph_font_loaded(f.name, start, remembered))     # first look: remembered
        with open(f.name, "wb") as g:
            g.write(b"font-with-the-mascot")                                 # re-installed, identical bytes…
        os.utime(f.name, (9000, 9000))                                       # …and a newer timestamp
        self.assertFalse(A.glyph_font_loaded(f.name, start))                 # the timestamp rule alone would say "not loaded"
        self.assertTrue(A.glyph_font_loaded(f.name, start, remembered))      # the fingerprint says nothing changed
        with open(f.name, "wb") as g:
            g.write(b"font-with-a-NEW-glyph")
        os.utime(f.name, (9500, 9500))
        self.assertFalse(A.glyph_font_loaded(f.name, start, remembered))     # new glyphs: held back until this kitty restarts
        # first sight AFTER the file changed (a kitty from before the fix): unknown, so hidden rather than a box
        self.assertFalse(A.glyph_font_loaded(f.name, start, {}))
        os.unlink(f.name)
        self.assertFalse(A.glyph_font_loaded(f.name, start, remembered))     # missing file

    def test_font_fingerprint(self):
        import tempfile
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b"abc")
        self.assertTrue(A.font_fingerprint(f.name).startswith("3:"))
        self.assertIsNone(A.font_fingerprint(f.name + ".missing"))
        os.unlink(f.name)


class StateAgeTests(unittest.TestCase):
    def test_compact_age(self):
        self.assertEqual([A.compact_age(x) for x in (None, "x", 0, 59.9, 60, 300, 3599, 3600, 7300, 172799, 172800)], ["", "", "", "", "1m", "5m", "59m", "1h", "2h", "47h", "2d"])

    def test_only_states_where_it_matters_and_only_after_a_minute(self):
        age = lambda state, d: A.state_age(state, 100.0, 100.0 + d)          # noqa: E731
        self.assertEqual([age("waiting", 30), age("waiting", 90), age("working", 3700), age("done", 200), age("limited", 86400 * 3)], ["", "1m", "1h", "3m", "3d"])
        self.assertEqual([age("idle", 9999), age("", 9999)], ["", ""])
        self.assertEqual([A.state_age("waiting", None, 5), A.state_age("waiting", "x", 5), A.state_age("waiting", 100.0, 50.0)], ["", "", ""])      # unknown / garbage / clock went backwards


class IdentifyTests(unittest.TestCase):
    def test_agent_beats_tool_and_shell_is_neither(self):
        win = lambda *cmds: {"foreground_processes": [{"cmdline": c} for c in cmds]}
        self.assertEqual(A.identify(win(["node", "/x/claude"], ["git", "status"])), ("claude", None))
        self.assertEqual(A.identify(win(["nvim", "a.py"])), (None, "nvim"))
        self.assertEqual(A.identify(win(["zsh"])), (None, None))
        self.assertEqual(A.identify({}), (None, None))


class PaneChipTests(unittest.TestCase):
    NOW = 500.0

    def entry(self, agent, state, age=1.0):
        return {"agent": agent, "state": state, "ts_scan": self.NOW - age}

    def test_agent_panes_in_window_order_with_their_state(self):
        panes = {"1": self.entry("claude", "working"), "2": self.entry("codex", "waiting"), "3": {}}
        self.assertEqual(A.pane_chips(panes, [1, 2, 3], self.NOW), [("claude", "working"), ("codex", "waiting")])

    def test_shells_stale_and_unknown_agents_are_left_out(self):
        panes = {"1": {"state": "", "agent": None, "ts_scan": self.NOW - 1}, "2": self.entry("codex", "idle", age=60),
                 "3": self.entry("nonesuch", "working")}
        self.assertEqual(A.pane_chips(panes, [1, 2, 3], self.NOW), [])

    def test_limit(self):
        panes = {str(i): self.entry("claude", "idle") for i in range(9)}
        self.assertEqual(len(A.pane_chips(panes, range(9), self.NOW, limit=3)), 3)

    def test_merge_scan_carries_the_agent(self):
        merged = A.merge_scan({"1": {"msg": "x"}}, {"1": {"state": "idle", "agent": "claude", "ts_scan": 1.0}})
        self.assertEqual(merged["1"]["agent"], "claude")


class TitlePrefixTests(unittest.TestCase):
    def test_status_icons_in_front_of_a_title_are_dropped(self):
        for raw, want in (("⛬ New Session", "New Session"), ("⠋ Thinking", "Thinking"), ("✳ Claude Code", "Claude Code"),
                          ("plain title", "plain title"), ("", "")):
            self.assertEqual(A.strip_title_prefix(raw), want)


class AgentPrefixTests(unittest.TestCase):
    def test_the_logo_already_says_it(self):
        for raw, agent, want in (("devin: Full codebase audit", "devin", "Full codebase audit"),
                                 ("Codex: Audit Rust backend", "codex", "Audit Rust backend"),
                                 ("Claude Code - fix lint", "claude", "fix lint"),
                                 ("antigravity: refactor", "agy", "refactor"),
                                 ("Factory Droid: New Session", "droid", "New Session")):
            self.assertEqual(A.strip_agent_prefix(raw, agent), want)

    def test_a_title_that_is_only_the_agents_product_name_says_nothing_about_the_conversation(self):
        """A freshly resumed (or title-less) agent sets its window title to its own name: ten of them would be ten tabs called "Claude Code"."""
        for title, agent in (("Claude Code", "claude"), ("claude", "claude"), ("  CLAUDE   code ", "claude"), ("Codex", "codex"), ("Codex CLI", "codex"),
                             ("devin", "devin"), ("Antigravity", "agy"), ("Cursor Agent", "cursor-agent"), ("Factory Droid", "droid"), ("OpenCode CLI", "opencode")):
            self.assertTrue(A.is_default_title(title, agent), (title, agent))
        for title, agent in (("Claude Code: refactor auth", "claude"), ("Fix login bug", "claude"), ("claude-notes", "claude"), ("", "claude"),
                             ("Codex", "claude"), ("Claude Code", None), ("Claude Code review", "claude")):
            self.assertFalse(A.is_default_title(title, agent), (title, agent))

    def test_left_alone_when_there_is_nothing_else_or_it_is_not_a_prefix(self):
        self.assertEqual(A.strip_agent_prefix("devin:", "devin"), "devin:")
        self.assertEqual(A.strip_agent_prefix("devin", "devin"), "devin")
        self.assertEqual(A.strip_agent_prefix("devops: deploy", "devin"), "devops: deploy")
        self.assertEqual(A.strip_agent_prefix("fix: devin crash", "devin"), "fix: devin crash")
        self.assertEqual(A.strip_agent_prefix("anything", None), "anything")


class StrictNamesTests(unittest.TestCase):
    def test_short_common_names_only_match_where_a_command_goes(self):
        self.assertEqual(A.agent_in(["kilo"]), "kilo")
        self.assertEqual(A.agent_in(["/home/u/.local/bin/droid", "--resume"]), "droid")
        self.assertEqual(A.agent_in(["node", "/usr/lib/node_modules/@factory/cli/bin/droid"]), "droid")
        self.assertEqual(A.agent_in(["bash", "/opt/vibe"]), "vibe")
        for argv in (["nvim", "vibe"], ["cat", "goose"], ["ls", "kimi"], ["node", "server.js", "kilo"], ["man", "droid"]):
            self.assertIsNone(A.agent_in(argv), argv)

    def test_kiro_cli_is_known_by_its_binary_and_never_by_a_path_that_ends_in_kiro(self):
        self.assertEqual(A.agent_in(["/home/u/.local/bin/kiro-cli", "chat"]), "kiro-cli")
        self.assertIsNone(A.agent_in(["vim", "notes/kiro"]))
        self.assertEqual(A.product_label("kiro-cli"), "Kiro CLI")
        self.assertEqual(A.brand_of("kiro-cli"), "kiro")

    def test_every_known_agent_has_a_distinct_glyph_or_a_plain_symbol(self):
        glyphs = [a.glyph for n, a in A.AGENTS.items() if n not in ("agy", "antigravity", "cursor", "cursor-agent", "kiro")]
        self.assertEqual(len(glyphs), len(set(glyphs)))


if __name__ == "__main__":
    unittest.main()


class RunningLabelTests(unittest.TestCase):
    """A split's pane row says what runs in it (wave 3.1: two rows both said the repo, "website")."""

    @staticmethod
    def win(*cmdlines):
        return {"foreground_processes": [{"pid": 100 + i, "cmdline": list(c)} for i, c in enumerate(cmdlines)]}

    def test_an_agent_is_its_product_name(self):
        self.assertEqual(A.running_label(self.win(["node", "/usr/lib/node_modules/@openai/codex/bin/codex"])), "Codex")
        self.assertEqual(A.running_label(self.win(["claude", "--resume"])), "Claude Code")
        self.assertEqual(A.running_label(self.win(["opencode"])), "OpenCode")

    def test_a_command_is_its_program_and_first_word(self):
        self.assertEqual(A.running_label(self.win(["-zsh"], ["pnpm", "dev"])), "pnpm dev")
        self.assertEqual(A.running_label(self.win(["/usr/bin/nvim", "README.md"])), "nvim README.md")
        self.assertEqual(A.running_label(self.win(["npm", "run", "--silent", "dev"])), "npm run")

    def test_wrappers_and_relays_are_skipped(self):
        self.assertEqual(A.running_label(self.win(["sudo", "pacman", "-Syu"])), "pacman")
        self.assertEqual(A.running_label(self.win(["mux-pty", "--", "htop"])), "htop")

    def test_a_bare_shell_is_the_shell(self):
        self.assertEqual(A.running_label(self.win(["-zsh"])), "zsh")
        self.assertEqual(A.running_label(self.win(["/bin/bash", "--login"])), "bash")

    def test_nothing_known_is_empty(self):
        self.assertEqual(A.running_label({}), "")
        self.assertEqual(A.running_label(self.win([])), "")

    def test_a_wrappers_own_options_are_not_the_program(self):
        self.assertEqual(A.running_label(self.win(["sudo", "-u", "root", "htop"])), "htop")
        self.assertEqual(A.running_label(self.win(["env", "FOO=1", "-u", "BAR", "pnpm", "dev"])), "pnpm dev")
        self.assertEqual(A.running_label(self.win(["nohup", "make", "build"])), "make build")

    def test_a_programs_own_double_dash_stays_its_own(self):
        self.assertEqual(A.running_label(self.win(["git", "log", "--", "README.md"])), "git log")
        self.assertEqual(A.running_label(self.win(["sudo", "--", "htop"])), "htop")

    def test_no_operand_that_could_be_a_secret_or_code_is_shown(self):
        """A pane label is drawn in the panel: an inline script, an assignment or a credential-shaped word never is."""
        token = "sbp_" + "x" * 24
        self.assertEqual(A.running_label(self.win(["python3", "-c", "token='" + "y" * 8 + "'; print(1)"])), "python3")
        self.assertEqual(A.running_label(self.win(["curl", token])), "curl")
        self.assertEqual(A.running_label(self.win(["mytool", "KEY=" + "z" * 12])), "mytool")
        self.assertEqual(A.running_label(self.win(["deploy", "a1b2c3d4e5f6a7b8c9d0"])), "deploy")
        self.assertEqual(A.running_label(self.win(["npm", "run", "dev"])), "npm run")

    def test_a_long_argument_is_shortened_to_its_name(self):
        self.assertEqual(A.running_label(self.win(["python3", "/home/x/very/deep/tools/serve.py", "--port", "8000"])), "python3 serve.py")
