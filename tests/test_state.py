import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_state as S  # noqa: E402

DEVIN_THINKING = """\
  Read last 25 lines in ./packages/providers/test/resolve-gate.test.ts

  Thinking · 37m 8s (esc twice to interrupt)
──────────────────────────────────────── 1 queued
○ also let me know how can we actually improve this
❯ Press Enter to send queued messages now
SWE-2 Max                               Context: 99k / 262k tokens (37%)
"""
CLAUDE_PERMISSION = """\
 Bash command
   rm -rf node_modules
 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and don't ask again for rm commands
   3. No, and tell Claude what to do differently (esc)
"""
CLAUDE_WORKING = "✻ Cogitating… (12s · ↓ 1.2k tokens · esc to interrupt)\n"
CLAUDE_WORKING_NEW = ("· Undulating… (6m 52s · ↓ 35.8k tokens)\n  ⎿  Tip: Use /btw to ask a quick side question\n"
                      "──────────\n❯\n──────────\n  [me@host repo:main] [Sonnet 5.5]\n  ⏵⏵ auto mode on (shift+tab to cycle)\n")
CODEX_WORKING = "• Working (3s • esc to interrupt)\n"
CODEX_APPROVAL = "Would you like to run the following command?\nPress enter to confirm or esc to cancel\n"
LIMIT = "Claude usage limit reached. Your limit will reset at 5pm.\n"
DEVIN_IDLE_AFTER_CODEX_LOG = """\
 │   > • Working (1s • esc to interrupt)
 └ Exited with code 0
 Done — 9:23 PM tonight, continue to sweep only, 2 minutes after their 9:21 PM reset.
 Log: ~/.local/state/codex-continue/run.log .
❭ rihgt
 ✱ Canceled. What should Devin do?
─ ~/Projects/cli-tools/sweep ──────────── (bypass permissions on) ─
❭ Ask Devin to build features, fix bugs, or work on your code
──────────────────────────────────────────────────────────────────
SWE-2 Max                               ctrl+v to paste image in clipboard
"""
DEVIN_WORKING_COMPOSER = """\
  Read last 25 lines in ./a.ts
─ ~/Projects/x ──────────── (bypass permissions on) ─
❭ Guide Devin while it works
──────────────────────────────────────────────────────
SWE-2 Max
"""
IDLE_PROMPT = "╭──────╮\n│ > Try \"fix lint errors\" │\n╰──────╯\n  ? for shortcuts\n"


def marker(text):
    return S.classify_screen(text)[0]


DAY = 1_790_000_000 - (1_790_000_000 % 86400)          # a UTC midnight; tz offset 0 in these tests


def at(h, m=0):
    return DAY + h * 3600 + m * 60


class LimitResetTests(unittest.TestCase):
    CODEX = "You've hit your usage limit. Upgrade to Pro, visit https://chatgpt.com/codex/settings/usage to purchase more credits or try again at 9:21 PM."

    def test_a_clock_time_just_passed_is_the_reset_that_already_happened_not_tomorrow(self):
        self.assertEqual(S.limit_reset(self.CODEX, at(21, 30)), at(21, 21))

    def test_a_clock_time_ahead_is_today(self):
        self.assertEqual(S.limit_reset(self.CODEX, at(21, 0)), at(21, 21))

    def test_the_nearest_occurrence_wins_across_midnight(self):
        self.assertEqual(S.limit_reset(self.CODEX, DAY + 86400 + 2 * 3600), at(21, 21))          # 02:00: last evening, not tonight
        self.assertEqual(S.limit_reset("Your limit will reset at 1am", at(23, 30)), DAY + 86400 + 3600)

    def test_a_relative_time(self):
        self.assertEqual(S.limit_reset("Usage limit reached. Resets in 2h 30m", at(10)), at(10) + 9000)

    def test_the_bottom_most_message_wins(self):
        text = "limit reached, try again at 5:00 PM\n...retried...\nlimit reached, try again at 9:21 PM"
        self.assertEqual(S.limit_reset(text, at(21, 0)), at(21, 21))

    def test_a_message_wrapped_over_lines_still_parses(self):
        self.assertEqual(S.limit_reset("purchase more credits or try again\nat 9:21 PM.", at(21, 0)), at(21, 21))

    def test_no_hint_no_answer_and_nonsense_never_raises(self):
        for text in ("", None, "usage limit reached", "resets at 25pm", "try again at 13:99 PM", "x" * 100000):
            self.assertIsNone(S.limit_reset(text, at(10)))

    def test_the_local_offset_is_applied(self):
        self.assertEqual(S.limit_reset("try again at 9:21 PM", at(19, 30), 2 * 3600), at(19, 21))      # UTC+2: 9:21 PM local is 19:21 UTC


class ClassifyTests(unittest.TestCase):
    def test_devin_thinking_is_working_not_waiting(self):      # the bug in the screenshot
        self.assertEqual(marker(DEVIN_THINKING), "working")

    def test_a_busy_marker_quoted_above_devins_idle_composer_is_stale_not_work(self):
        # pane 31 of a real session: Devin printed a Codex log ("Working (1s • esc to interrupt)") and then finished;
        # its composer reads "Ask Devin to build features" only when it is idle
        self.assertEqual(marker(DEVIN_IDLE_AFTER_CODEX_LOG), "")

    def test_devin_that_really_works_still_reads_as_working(self):
        self.assertEqual(marker(DEVIN_WORKING_COMPOSER), "working")
        self.assertEqual(marker(DEVIN_THINKING), "working")
        # a spinner drawn BELOW the idle composer text is live work (the order on screen is what counts)
        self.assertEqual(marker("❭ Ask Devin to build features\n  Thinking · 3s (esc twice to interrupt)\n"), "working")

    def test_the_idle_composer_does_not_hide_a_limit_or_a_prompt_above_it(self):
        self.assertEqual(marker("You've hit your usage limit. Try again at 9:21 PM.\n❭ Ask Devin to build features, fix bugs\n"), "limited")
        self.assertEqual(marker("Do you want to proceed?\n❯ 1. Yes\n❭ Ask Devin to build features\n"), "waiting")

    def test_permission_prompt_is_waiting(self):
        self.assertEqual(marker(CLAUDE_PERMISSION), "waiting")
        self.assertEqual(marker(CODEX_APPROVAL), "waiting")
        self.assertEqual(marker("Overwrite file? (y/n)"), "waiting")

    def test_working_markers(self):
        for text in (CLAUDE_WORKING, CLAUDE_WORKING_NEW, "✻ Pondering… (2h 3m 1s)", CODEX_WORKING, "(esc to cancel, 5s)", "ctrl+c to stop"):
            self.assertEqual(marker(text), "working", text)

    def test_limit_outranks_everything(self):
        self.assertEqual(marker(CLAUDE_WORKING + LIMIT), "limited")
        self.assertEqual(marker("You've hit your usage limit."), "limited")
        self.assertEqual(marker("Resource has been exhausted (e.g. check quota)."), "limited")

    def test_droid_without_a_subscription_is_limited(self):
        self.assertEqual(marker("No active subscription found.\nSubscribe to start using Droid.\n> \n"), "limited")

    def test_waiting_outranks_working(self):
        self.assertEqual(marker(CLAUDE_PERMISSION + CLAUDE_WORKING), "waiting")

    def test_prose_above_a_live_spinner_is_not_a_prompt_or_a_limit(self):
        # the agent's own reply mentions a prompt / a limit while it keeps working: nothing for you to do
        self.assertEqual(marker("Do you want to proceed? (y/n) is what the script asks.\n" + CLAUDE_WORKING), "working")
        self.assertEqual(marker(LIMIT + CLAUDE_WORKING), "working")

    def test_a_real_dialog_wins_even_with_a_spinner_drawn_below(self):
        self.assertEqual(marker(CLAUDE_PERMISSION + CLAUDE_WORKING), "waiting")
        self.assertEqual(marker(CODEX_APPROVAL + CODEX_WORKING), "waiting")

    def test_idle_prompt_and_empty(self):
        self.assertEqual(marker(IDLE_PROMPT), "")
        self.assertEqual(marker(""), "")
        self.assertEqual(marker(None), "")

    def test_only_the_bottom_of_the_screen_counts(self):
        old_output = "Do you want to proceed?\n" + "\n".join(f"line {i}" for i in range(40)) + "\n"
        self.assertEqual(marker(old_output), "")                # scrolled-away text is not a live prompt

    def test_returns_the_matching_line(self):
        self.assertIn("Do you want to proceed", S.classify_screen(CLAUDE_PERMISSION)[1])

    def test_elapsed_time_in_prose_is_not_a_spinner(self):
        for text in ("I waited (3s) for it", "see the docs… (section 4)", "Done in 6m 52s", "ok (12s)"):
            self.assertEqual(marker(text), "", text)

    def test_ordinary_prose_is_not_a_marker(self):
        self.assertEqual(marker("I'll allow the user to approve changes later and retry."), "")


class ResolveTests(unittest.TestCase):
    def setUp(self):
        self.e = {}
        self.t = 100.0

    def r(self, agent="claude", mk="", dt=0.0, focused=False, **entry):
        self.t += dt
        self.e.update(entry)
        return S.resolve(self.e, agent, mk, self.t, focused)

    def test_not_an_agent(self):
        self.assertEqual(S.resolve({}, None, "working", 1.0, False), "")

    def test_quiet_title_is_never_waiting(self):               # old heuristic: quiet title ⇒ waiting
        self.assertEqual(self.r("devin", "", ts_title=1.0), "idle")
        self.assertEqual(self.r("aider", "", ts_title=1.0), "idle")

    def test_screen_working_then_finish_is_unseen_done_until_focused(self):
        self.assertEqual(self.r(mk="working"), "working")
        self.assertEqual(self.r(mk="", dt=0.5), "working")      # repaint gap is debounced
        self.assertEqual(self.r(mk="", dt=2.0), "done")         # finished while unfocused
        self.assertEqual(self.r(mk="", dt=5.0), "done")         # …and it stays until seen
        self.assertEqual(self.r(mk="", dt=1.0, focused=True), "idle")
        self.assertEqual(self.r(mk="", dt=1.0), "idle")         # cleared for good

    def test_finishing_while_focused_is_idle(self):
        self.r(mk="working", focused=True)
        self.assertEqual(self.r(mk="", dt=3.0, focused=True), "idle")

    def test_new_work_clears_unseen_done(self):
        self.r(mk="working")
        self.r(mk="", dt=3.0)
        self.assertEqual(self.r(mk="working", dt=1.0), "working")
        self.assertFalse(self.e["unseen"])

    def test_prompt_and_limit(self):
        self.assertEqual(self.r(mk="waiting"), "waiting")
        self.assertEqual(self.r(mk="limited", dt=0.5), "limited")

    def test_stale_hook_waiting_is_overridden_by_visible_work(self):
        # user approved in the TUI; Claude fires no hook until the turn ends
        self.assertEqual(self.r(mk="working", status="waiting", ts_status=90.0), "working")

    def test_hook_waiting_stands_when_it_is_a_request_and_nothing_contradicts_it(self):
        self.assertEqual(self.r(mk="", status="waiting", ts_status=90.0, msg="Approve: rm -rf x?"), "waiting")
        self.assertEqual(self.r(mk="", status="waiting", ts_status=90.0,
                                msg="Claude needs your permission to use Bash"), "waiting")

    def test_idle_notification_is_not_a_request(self):
        # focused: you are looking at it, so nothing to flag
        self.assertEqual(
            self.r(mk="", status="waiting", ts_status=90.0, msg="Claude is waiting for your input", focused=True),
            "idle")

    def test_idle_notification_after_finishing_is_an_unseen_completion_not_a_bang(self):
        # Stop hook → done; ~60 s later Claude's idle Notification flips the hook to "waiting"
        self.assertEqual(self.r(mk="", status="done", ts_status=80.0), "done")
        self.assertEqual(
            self.r(mk="", status="waiting", ts_status=140.0, msg="Claude is waiting for your input", dt=60.0), "done")

    def test_a_stale_hook_never_creates_a_completion(self):
        # leftover `waiting`/`done` from an earlier agent in this window, hours old
        self.assertEqual(S.resolve({"status": "waiting", "ts_status": 1.0, "msg": ""}, "codex", "", 50000.0, False), "idle")
        self.assertEqual(S.resolve({"status": "done", "ts_status": 1.0}, "codex", "", 50000.0, False), "idle")

    def test_an_old_hook_request_is_not_held_forever(self):
        e = {"status": "waiting", "msg": "Approve: rm -rf x?", "ts_status": 100.0}
        self.assertEqual(S.resolve(dict(e), "claude", "", 200.0, False), "waiting")
        self.assertEqual(S.resolve(dict(e), "claude", "", 100.0 + 400, False), "idle")

    def test_devin_is_working_whenever_its_input_says_guide_it_while_it_works(self):
        busy = "└ Exited with code 0\n─ ~/p ──────\n❭ Guide Devin while it works\n──────\nSWE-2 Max\n"
        idle = "─ ~/p ──────\n❭ Ask Devin to build features, fix bugs, or work on your code\n──────\nSWE-2 Max\n2 subagents · ↓ select\n"
        self.assertEqual(marker(busy), "working")          # no "Thinking ·" line at this instant
        self.assertEqual(marker(idle), "")

    def test_codex_status_lines_without_an_esc_hint_still_count_as_work(self):
        for text in ("• Reviewing approval request (3s)\n", "• Working (1m 10s • esc to interrupt)\n",
                     "◦ Searching the web (12s • esc to interrupt)\n", "• Running tests (2m 3s)\n"):
            self.assertEqual(marker(text), "working", text)
        for text in ("• Ran cargo test (2s)\n", "Reviewing the diff for you.\n", "• Explored\n", "Done (2s)\n"):
            self.assertEqual(marker(text), "", text)

    def test_waiting_hook_without_a_message_is_not_a_request(self):
        self.assertEqual(self.r(mk="", status="waiting", ts_status=90.0, msg="", focused=True), "idle")
        self.assertEqual(self.r(mk="", status="waiting", ts_status=95.0, msg=""), "idle")   # already looked at: no second "done"

    def test_hook_announced_turn_ends_only_with_the_stop_hook(self):
        # UserPromptSubmit fired: a quiet screen between tool calls (or an Esc interrupt) is not "finished"
        self.assertEqual(self.r(mk="working", status="working", ts_status=100.0), "working")
        self.assertEqual(self.r(mk="", dt=5.0), "idle")                         # gap longer than the debounce
        self.assertEqual(self.r(mk="working", dt=1.0), "working")               # tool done, it carries on
        self.assertEqual(self.r(mk="", dt=5.0), "idle")
        self.assertEqual(self.r(mk="", dt=2.0, status="done", ts_status=113.0), "done")   # the Stop hook says so

    def test_interrupted_hook_turn_never_becomes_done(self):
        self.assertEqual(self.r(mk="working", status="working", ts_status=100.0), "working")
        for _ in range(4):
            self.assertEqual(self.r(mk="", dt=60.0), "idle")                    # no Stop hook ever arrives
        # and the next turn without a hook is judged by the screen again
        self.r(mk="working", dt=1.0)
        self.assertEqual(self.r(mk="", dt=3.0), "done")

    def test_answered_permission_request_is_not_a_completion(self):
        self.r(mk="working", status="working", ts_status=90.0)                  # UserPromptSubmit
        self.assertEqual(self.r(mk="waiting", dt=10.0, status="waiting", ts_status=100.0,
                                msg="Claude needs your permission to use Bash"), "waiting")
        self.assertEqual(self.r(mk="working", dt=2.0), "working")               # you approved; it runs
        self.assertEqual(self.r(mk="", dt=3.0), "idle")    # a quiet moment, the request hook is still fresh

    def test_idle_notification_after_an_acknowledged_stop_is_not_a_second_completion(self):
        self.r(mk="working", status="working", ts_status=100.0)
        self.assertEqual(self.r(mk="", dt=2.0, status="done", ts_status=102.0), "done")
        self.assertEqual(self.r(mk="", dt=1.0, focused=True), "idle")           # you looked
        self.assertEqual(self.r(mk="", dt=60.0, status="waiting", ts_status=161.0,
                                msg="Claude is waiting for your input"), "idle")

    def test_request_wording(self):
        for msg in ("Claude needs your permission to use Bash", "Approve: rm -rf node_modules?",
                    "Do you want to proceed", "Allow this command?"):
            self.assertTrue(S.is_request(msg), msg)
        for msg in ("Claude is waiting for your input", "", None, "Task finished"):
            self.assertFalse(S.is_request(msg), msg)

    def test_interrupted_agent_does_not_spin_forever(self):
        # hook said working; user pressed Esc; no Stop hook ever fires
        self.assertEqual(self.r(mk="", status="working", ts_status=99.0, dt=0.5), "working")   # grace
        self.assertEqual(self.r(mk="", dt=10.0), "idle")

    def test_hook_done_is_unseen_until_focus(self):
        self.assertEqual(self.r(mk="", status="done", ts_status=95.0), "done")
        self.assertEqual(self.r(mk="", focused=True), "idle")
        self.assertEqual(self.r(mk="", focused=False), "idle")  # acknowledged, not resurrected

    def test_hook_only_completion_clears_on_focus_and_stays_cleared(self):
        self.assertEqual(self.r("aider", status="done", ts_status=95.0), "done")
        self.assertEqual(self.r("aider", focused=True), "idle")
        self.assertEqual(self.r("aider", focused=False), "idle")
        self.assertEqual(self.r("aider", status="done", ts_status=105.0), "done")

    def test_approved_hook_request_does_not_return_after_visible_work_finishes(self):
        self.assertEqual(self.r(status="waiting", ts_status=95.0, msg="Approve this command?"), "waiting")
        self.assertEqual(self.r(mk="working", dt=1.0), "working")
        self.assertEqual(self.r(mk="", dt=3.0), "done")
        self.assertEqual(self.r(focused=True), "idle")
        self.assertEqual(self.r(focused=False), "idle")
        self.assertEqual(self.r(status="waiting", ts_status=110.0, msg="Approve another command?"), "waiting")

    def test_unreadable_agents_use_hooks_then_title(self):
        self.assertEqual(self.r("aider", status="waiting"), "waiting")
        self.assertEqual(self.r("aider", status="", ts_title=self.t - 1.0), "working")
        self.assertEqual(self.r("grok", status="", ts_title=self.t - 30.0), "idle")


class WhyTests(unittest.TestCase):
    """Every answer carries a stable, human reason (kittymux explain shows it)."""

    def run_(self, entry, marker="", agent="claude", now=100.0, focused=False):
        state = S.resolve(entry, agent, marker, now, focused)
        return state, entry.get("why", "")

    def test_each_screen_state_says_what_it_saw(self):
        self.assertIn("usage-limit", self.run_({}, "limited")[1])
        self.assertIn("prompt", self.run_({}, "waiting")[1])
        self.assertIn("busy marker", self.run_({}, "working")[1])

    def test_a_reported_error_is_not_a_completion(self):
        state, why = self.run_({}, "error")
        self.assertEqual(state, "error")
        self.assertIn("OSC 7501", why)
        self.assertEqual(self.run_({"status": "error", "ts_status": 100.0}, agent="aider")[0], "error")

    def test_a_stop_hook_completion_names_the_hook(self):
        e = {"status": "working", "ts_status": 90.0}
        S.resolve(e, "claude", "working", 95.0, False)
        e.update(status="done", ts_status=100.0)
        state, why = self.run_(e, "", now=102.0)
        self.assertEqual((state, why), ("done", "its Stop hook fired"))

    def test_a_screen_only_completion_says_no_hook_announced_the_turn(self):
        e = {}
        S.resolve(e, "claude", "working", 100.0, False)
        state, why = self.run_(e, "", now=104.0)
        self.assertEqual(state, "done")
        self.assertIn("no hook announced this turn", why)

    def test_a_quiet_hook_turn_says_it_waits_for_stop(self):
        e = {"status": "working", "ts_status": 90.0}
        S.resolve(e, "claude", "working", 95.0, False)
        state, why = self.run_(e, "", now=105.0)
        self.assertEqual(state, "idle")
        self.assertIn("only its Stop hook can finish it", why)

    def test_unreadable_agents_and_no_signal(self):
        self.assertIn("title changed", self.run_({"ts_title": 99.0}, "", agent="aider")[1])
        self.assertIn("no hook and no title activity", self.run_({}, "", agent="aider")[1])
        self.assertEqual(S.resolve({}, None, "", 1.0, False), "")

    def test_reasons_are_static_text(self):
        # the published verdict must not change when nothing else did: no clocks or counters inside a reason
        a, b = {}, {}
        S.resolve(a, "claude", "working", 100.0, False)
        S.resolve(b, "claude", "working", 4000.0, False)
        self.assertEqual(a["why"], b["why"])




class IdleComposerTest(unittest.TestCase):
    """An agent without hooks is judged by its screen alone, so a finished reply that merely QUOTES a dialog's words
    ("use arrow keys to navigate, enter to select") read as "needs you". Antigravity's and OpenCode's idle composer is drawn
    only while they are idle (captured live 2026-11-12: a question menu replaces it), so a prompt above it is old text."""
    AGY_IDLE = ("● I added the picker. It says use arrow keys to navigate, enter to select.\n"
                "──────────────────────────────────────────────\n> \n──────────────────────────────────────────────\n"
                "? for shortcuts                 auto · Gemini 3.8 Flash · high\n")
    OPENCODE_IDLE = ("  The menu reads: ↑↓ select enter submit esc dismiss\n  ┃\n  ┃  Build · GLM-5.3-Flash Free OpenCode · max\n"
                     "  ╹▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀\n  /…/work-calm-otter:main   23.0K (12%)\n ✓ Server  ○ UI  Theme  Tools  Experiments\n")

    def test_a_quoted_prompt_above_the_idle_composer_is_not_waiting(self):
        self.assertNotEqual(S.classify_screen(self.AGY_IDLE)[0], "waiting")
        self.assertNotEqual(S.classify_screen(self.OPENCODE_IDLE)[0], "waiting")

    def test_their_real_question_menus_still_wait(self):
        self.assertEqual(S.classify_screen(AGY_QUESTION)[0], "waiting")
        self.assertEqual(S.classify_screen(OPENCODE_QUESTION)[0], "waiting")
        self.assertEqual(S.classify_screen(AGY_TRUST)[0], "waiting")

    # Cursor Agent (captured live 2026-11-13, retyped): its composer reads "→ Add a follow-up", with "ctrl+c to stop" on the same
    # line while it works; its approval menu REPLACES the composer, so a bare composer is drawn only while it is idle.
    CURSOR_IDLE = ("  I added the check. The script now asks: Do you want to proceed? (y/n)\n"
                   " ▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄\n  → Add a follow-up\n ▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀\n"
                   "  Composer 2 · 6%           Run Everything\n  ~/work/calm-otter · main\n")
    CURSOR_WORKING = (" ⠰⠳ Working\n ▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄\n  → Add a follow-up             ctrl+c to stop\n"
                      " ▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀\n  Composer 2                    Run Everything\n")
    CURSOR_APPROVAL = ("  Running that command.\n  $ touch notes.txt Waiting for approval...\n──────────────────────────────────────\n"
                       " $  touch notes.txt in .\n Run this command?\n Not in allowlist: touch\n  → Run (once) (y)\n"
                       "    Add Shell(touch) to allowlist? (tab)\n    Run Everything (shift+tab)\n"
                       "    Skip & tell the agent what to do instead (esc or n)\n")

    def test_cursor_a_quoted_prompt_above_its_idle_composer_is_not_waiting(self):
        self.assertNotEqual(S.classify_screen(self.CURSOR_IDLE)[0], "waiting")

    def test_a_live_prompt_below_a_spinner_is_not_hidden_by_a_quoted_one_above(self):
        # Fable on #58: the waiting scan runs top-down; a quoted question above a live spinner ended it, so a chromeless prompt
        # below the spinner was missed
        screen = "  It asks: Do you want to proceed? (y/n)\n⠋ Thinking… (3s · esc to interrupt)\nRun rm -rf build? (y/n)\n"
        self.assertEqual(S.classify_screen(screen)[0], "waiting")
        self.assertEqual(S.classify_screen("  It asks: Do you want to proceed? (y/n)\n⠋ Thinking… (3s · esc to interrupt)\n")[0], "working")

    def test_a_real_approval_below_a_stale_idle_composer_still_waits(self):
        # CodeRabbit on #53: a quoted question and an old bare composer above the live approval menu must not hide it
        screen = "  It asks: Do you want to proceed? (y/n)\n  → Add a follow-up\n" + self.CURSOR_APPROVAL
        self.assertEqual(S.classify_screen(screen)[0], "waiting")
        self.assertEqual(S.classify_screen(self.CURSOR_IDLE)[0] != "waiting", True)      # the idle case stays suppressed

    def test_cursor_only_the_bare_placeholder_counts_as_idle(self):
        # control: a decision pending swaps the placeholder (cursor-agent 2026.11.22's bundle: "Waiting for decision (y/n/p)...");
        # that composer must NOT hide the question above it, so a later loosening of the pattern's `$` fails here
        for composer in ("  → Waiting for decision (y/n/p)...", "  → Add a follow-up             ctrl+c to stop"):
            screen = self.CURSOR_IDLE.replace("  → Add a follow-up\n", composer + "\n")
            self.assertNotEqual(screen, self.CURSOR_IDLE)
            self.assertIn(S.classify_screen(screen)[0], ("waiting", "working"), composer)

    def test_cursor_working_and_its_real_approval_are_unchanged(self):
        self.assertEqual(S.classify_screen(self.CURSOR_WORKING)[0], "working")
        self.assertEqual(S.classify_screen(self.CURSOR_APPROVAL)[0], "waiting")
        # a quoted prompt in a reply while Cursor still works is working, not waiting
        self.assertEqual(S.classify_screen("  It asks: Do you want to proceed? (y/n)\n" + self.CURSOR_WORKING)[0], "working")

    def test_a_real_dialog_over_a_shared_footer_still_waits(self):
        # Claude's and Codex's idle footer is also "? for shortcuts": a real approval has its chrome under the question
        self.assertEqual(S.classify_screen(CODEX_APPROVAL + "? for shortcuts\n")[0], "waiting")
        self.assertEqual(S.classify_screen(CLAUDE_PERMISSION + "? for shortcuts\n")[0], "waiting")


if __name__ == "__main__":
    unittest.main()


class MenuReasonTests(unittest.TestCase):
    """The reason shown for a menu is its question, never its key-hint footer or an option."""

    def test_the_question_above_the_menu_not_its_footer(self):
        screen = "• Explored the repo\n  Which approach should I take for the cache?\n  ❯ 1. Keep the LRU\n    2. Switch to TTL\n" \
                 "  Enter to select · ↑/↓ to navigate · Esc to cancel"
        self.assertEqual(S.classify_screen(screen), ("waiting", "Which approach should I take for the cache?"))

    def test_a_boxed_question_loses_its_border(self):
        screen = "│ Do you want to proceed? │\n│ ❯ 1. Yes                │\n│   2. No                 │"
        self.assertEqual(S.classify_screen(screen), ("waiting", "Do you want to proceed?"))

    def test_claudes_quote_bar_is_not_part_of_the_question(self):
        screen = "▌ Allow edit to Notifs.qml?\n  ❯ 1. Yes\n    2. No\n  Esc to cancel · Tab to amend"
        self.assertEqual(S.classify_screen(screen), ("waiting", "Allow edit to Notifs.qml?"))

    def test_no_question_gives_no_reason_rather_than_chrome(self):
        screen = "some output line\n  ❯ 1. Yes\n    2. No\n  Enter to select · Esc to cancel"
        self.assertEqual(S.classify_screen(screen), ("waiting", ""))


# Captured live from each agent's first run in a new folder (2026-11-12); paths and model names replaced with synthetic ones.
AGY_TRUST = ("Accessing workspace:\n/tmp/work-calm-otter\nDo you trust the contents of this project?\n"
             "Antigravity CLI requires permission to read, edit, and execute\nfiles here.\n> Yes, I trust this folder\n  No, exit\n"
             "  ↑/↓ Navigate · enter Confirm\n                                auto · model-x · high\n")
CURSOR_TRUST = ("  ╭──────────────────────────────────────╮\n  │  ⚠ Workspace Trust Required          │\n"
                "  │  Cursor Agent can execute code and access files in     │\n  │  Do you trust the contents of this directory?          │\n"
                "  │    /tmp/work-calm-otter             │\n  │  ▶ [a] Trust this workspace                            │\n"
                "  │    [q] Quit                                            │\n  │  Use arrow keys to navigate, Enter to select, or       │\n"
                "  │  press the key shown                                   │\n  ╰──────────────────────────────────────╯\n")


class TrustPromptTest(unittest.TestCase):
    """A trust prompt blocks the agent until you answer: it needs you, and the question is what the notch shows."""
    def test_antigravity_trust_prompt_is_waiting_with_its_question(self):
        self.assertEqual(S.classify_screen(AGY_TRUST), ("waiting", "Do you trust the contents of this project?"))

    def test_cursor_trust_prompt_is_waiting_with_its_question(self):
        marker, line = S.classify_screen(CURSOR_TRUST)
        self.assertEqual(marker, "waiting")
        self.assertIn("Do you trust the contents of this directory?", line)


# The three agents' question tools, captured live 2026-11-12 (a menu that blocks until answered; text kept, paths synthetic).
AGY_QUESTION = ("● Explored 1 file (SKILL.md) (ctrl+o to expand)\n? Should the new file be called alpha.txt or beta.txt?\nQuestion\n"
                "──────────────────────────────────────────────────────────────\nQuestion 1/1: Should the new file be called alpha.txt or\n"
                "beta.txt?\n> 1. (Recommended) alpha.txt\n  2. beta.txt\n  3. Write-in...\n  ↑/↓ Navigate · enter Select · esc Skip\n"
                "esc to cancel                   auto · model-x · high\n")
CURSOR_QUESTION = ("  Waiting for your choice before creating anything.\n ┌──────────────────────────────────────────────────────────┐\n"
                   " │ Clarifying Questions                                     │\n │                                                          │\n"
                   " │ Question 1 of 1                                          │\n │                                                          │\n"
                   " │ 1. Should the new file be called alpha.txt or beta.txt?  │\n │                                                          │\n"
                   " │   › [ ] alpha.txt                                        │\n │     [ ] beta.txt                                         │\n"
                   " │     [ ] Other: (type to answer)                          │\n │                                                          │\n"
                   " │ ↑/↓ option · ←/→ question · Space select · Enter         │\n │ next/submit · Esc to skip                                │\n"
                   " └──────────────────────────────────────────────────────────┘\n")
OPENCODE_QUESTION = ("  ┃\n  ┃  Questions\n  ┃\n  ┃  Should the new file be called alpha.txt or beta.txt?\n  ┃\n  ┃  1. alpha.txt\n"
                     "  ┃     Name the new file alpha.txt\n  ┃  2. beta.txt\n  ┃     Name the new file beta.txt\n  ┃  3. Type your own answer\n"
                     "  ┃\n  ┃  ↑↓ select  enter submit  esc dismiss\n  ┃\n ✓ Server  ○ UI  Theme  Tools  Experiments\n")


class QuestionToolTest(unittest.TestCase):
    """Each agent's own question tool blocks until you answer; the notch and popups show the whole question."""
    Q = "Should the new file be called alpha.txt or beta.txt?"

    def test_antigravity_asks_with_the_whole_wrapped_question(self):
        self.assertEqual(S.classify_screen(AGY_QUESTION), ("waiting", self.Q))

    def test_cursor_clarifying_questions_wait_with_the_numbered_question(self):
        self.assertEqual(S.classify_screen(CURSOR_QUESTION), ("waiting", self.Q))

    def test_opencode_questions_panel_waits(self):
        self.assertEqual(S.classify_screen(OPENCODE_QUESTION), ("waiting", self.Q))


class ComposerTests(unittest.TestCase):
    """The one proof that words may be put in an agent's prompt: its own empty or half-typed box is the last thing on screen."""
    RULE = "─" * 60
    BOX = f"{RULE}\n❯ \n{RULE}\n"

    def test_the_agents_own_prompt(self):
        rule, box = self.RULE, self.BOX
        for agent, screens in {
            "claude": [f"● Hello\n{box}  ? for shortcuts", f"{rule}\n❯ half typed\n{rule}\n  ⏸ plan mode on (shift+tab to cycle)\n",
                       f"{rule}\n❯ 1) One 2) Two\n{rule}\n  model", f"{rule}\n❯ 1. Fix the tests\n{rule}\n  ? for shortcuts",
                       f"── a name {rule}\n❯\xa0\n{rule}", f"✻ Undulating… (2s · ↓ 1k tokens)\n{rule}\n❯ {'word ' * 11}\n  and the rest\n{rule}\n  main",
                       f"{box}  [me@host repo:main] [a model]\n  ⏵⏵ auto mode on (shift+tab to cycle)\n"],
            "codex": ["● Hello\n\n› Ask Codex to do anything\n\n  default · /work\n\n", "• Working (3s • esc to interrupt)\n\n› draft\n\n  default",
                      "› old words\n\n• Done\n\n› \n\n  default", "• Done\n\n› 1. Fix it\n\n  default · /work\n  97% context left · ? for shortcuts"],
            "agy": [IdleComposerTest.AGY_IDLE],
        }.items():
            for screen in screens:
                with self.subTest(agent=agent, screen=screen):
                    self.assertTrue(S.composer(agent, screen, 60))

    def test_anything_else_is_not_a_prompt(self):
        rule, box = self.RULE, self.BOX
        for agent, screens in {
            "claude": [f"{rule}\n Which layout?\n ❯ 1. Grid\n   2. List", f"{rule}\n❯ 1. Grid\n  2. List\n{rule}\n  3. Chat", "Pick\n❯ Grid\n  List",
                       f"{rule}\n❯ Grid\n  List\n{rule}", f"{rule}\n❯ 2. List\n{rule}", f"{rule}\n❯ 1. {'word ' * 11}\n  2. List\n{rule}",
                       "❯ an old message\n\n● Pick a layout\n    Grid\n    List", f"{rule}\n! ls\n{rule}", "", "$ ",
                       # a menu that opened under the box it left on screen
                       f"{box}Which approach should I use?\n  1. Keep it\n  2. Replace it", f"{box}  Which approach should I use?\n\n  1. Keep it\n  2. Replace it",
                       f"{box}  ? for shortcuts\n  Pick one\n  Grid\n  List", f"{box}  Which one?", f"{box}  Grid\n  List", f"{box}  Enter to select",
                       f"{box}● Pick a layout\n  Grid", f"{box}  Pick\n{rule}\n  Grid",
                       *(f"{box}  ? for shortcuts\n  Go on{end}" for end in ("? [Y]es [N]o", " [y/n]", " (Y/n)", " yes/no", " (yes | no)"))],
            "codex": ["Pick a layout\n\n› 1. Grid\n  2. List\n\n  enter selects", "› an old message\n\n• Pick\n    Grid\n    List",
                      "› Grid\n  List\n\n  enter selects", "  1. Grid\n\n› 2. List\n\n  enter selects", "Pick\n\n› 1. Grid\n\n  2. List\n\n  enter selects",
                      "› only an old message", "", "\n› old\n\n  Grid\n  List"],
            "agy": [AGY_QUESTION, AGY_TRUST, IdleComposerTest.AGY_IDLE + "  Choose a mode\n  Yes\n  No\n"],
            "devin": [box],
        }.items():
            for screen in screens:
                with self.subTest(agent=agent, screen=screen):
                    self.assertFalse(S.composer(agent, screen, 60))
