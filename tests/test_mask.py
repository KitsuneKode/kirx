"""What is hidden in a stored command: real secrets, and nothing a conversation needs to start again with the same limits."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import kittymux_journal as J  # noqa: E402
import kittymux_mask as M  # noqa: E402
import kittymux_resume as R  # noqa: E402

FILL = "x" * 24
SID = "0a1b2c3d-0000-4000-8000-000000000001"
AGENTS = R.load_agents(os.path.join(os.path.dirname(__file__), "..", "assets", "resume-agents.json"))

# What the first masking rule (any 40 letters, digits, / _ -; any option with "token" or "key" in its name) lost.
ORDINARY = (
    ["/etc/profiles/per-user/sampleuser/bin/claude"],
    ["node", "/usr/local/lib/node_modules/opencode-ai/bin/opencode"],
    ["node", "/opt/homebrew/lib/node_modules/codex-cli/bin/codex"],
    ["/home/sample/projects/" + "-".join(("sk", "learn", "experiments", "number", "two")) + "/bin/claude"],
    ["claude", "--add-dir", "/home/sample/projects/customer-portal/services/api"],
    ["codex", "--cd=/home/sample/projects/customer-portal/services/api"],
    ["claude", "--disallowedTools", "Bash", "Write(src/components/landing/hero/section/animated/header/**)"],
    ["claude", "--settings", "/home/sample/projects/customer-portal/claude-settings"],
    ["claude", "--append-system-prompt", "Only edit src/components/landing/hero/section/animated/header"],
    ["claude", "--worktree", "feature/customer-portal-login-redirect-fix-two"],
    ["claude", "--max-thinking-tokens", "4000"],
    ["claude", "--max-token=4000"],
    ["codex", "--sandbox=read-only"],
    ["claude", "--model", "opus", "explain the token: what is it for"],
    ["claude", "--remote", "ssh://git@example.invalid/a/b"],
)


def start(argv):
    """What a stored command is started with again, or None."""
    rows = J.recoverable([{"agent": "claude", "running": False, "cwd": "/w", "sid": SID, "argv": M.command(argv)}])
    hit = rows and not rows[0]["blocked"] and R.agent_of(AGENTS, rows[0]["argv"])
    return R.resume_argv(AGENTS[hit[0]], rows[0]["argv"], SID, "exact", hit[1]) if hit else None


class MaskTests(unittest.TestCase):
    def test_ordinary_commands_are_stored_whole_and_start_again_with_every_option(self):
        for argv in ORDINARY:
            with self.subTest(argv=argv):
                self.assertEqual(M.command(argv), argv)
                self.assertEqual(start(argv)[:len(argv)], argv)

    def test_the_program_and_its_script_are_never_touched(self):
        for argv in (["/srv/ghp_" + FILL + "/claude"], ["node", "/srv/ghp_" + FILL + "/claude"], ["mux-pty", "--", "/srv/ghp_" + FILL + "/claude"]):
            self.assertEqual(M.command(argv), argv)

    def test_secrets_are_hidden_wherever_they_are(self):
        for argv, stored in (
                (["claude", "--api-key", FILL], ["claude", "--api-key", "<redacted>"]),
                (["claude", "--github-token=" + FILL], ["claude", "--github-token=<redacted>"]),
                (["claude", "--password", "-starts-with-a-dash"], ["claude", "--password", "<redacted>"]),
                (["codex", "-c", "model_providers.x.api_key=" + FILL], ["codex", "-c", "model_providers.x.api_key=<redacted>"]),
                (["claude", "--settings", '{"env": {"SOME_AUTH_TOKEN": "%s"}}' % FILL], ["claude", "--settings", '{"env": {"SOME_AUTH_TOKEN": <redacted>}}']),
                (["claude", "--settings", '{"apiKey":"%s"}' % FILL], ["claude", "--settings", '{"apiKey":<redacted>}']),
                (["claude", "--url=https://user:" + FILL + "@h/x"], ["claude", "--url=https://<redacted>@h/x"]),
                (["claude", "--header", "Authorization: Bearer " + FILL], ["claude", "--header", "Authorization: <redacted>"])):
            with self.subTest(stored=stored):
                self.assertEqual(M.command(argv), stored)
                self.assertEqual(M.command(stored), stored)                     # and again changes nothing
        for shape in ("sk-" + "proj-" + FILL, "sk-" + "y" * 30, "sbp_" + FILL, "ghp_" + FILL, "github_pat_" + FILL, "glpat-" + FILL, "AKIA" + "A" * 16,
                      "xoxb-" + FILL, "eyJ" + "a" * 20 + "." + "b" * 12 + "." + "c" * 8):
            self.assertEqual(M.command(["claude", f"use {shape} please"]), ["claude", "use <redacted> please"])

    def test_names_of_secrets(self):
        for name in ("--api-key", "--token", "--access-token", "GITHUB_TOKEN", "apiKey", "a.b.client_secret", "--bearer", "--db-password"):
            self.assertTrue(M.secret_name(name), name)
        for name in ("--max-thinking-tokens", "--max-token", "--token-file", "--bearer-token-env-var", "--author", "--keymap", "--key", "--auth-mode", "-k"):
            self.assertFalse(M.secret_name(name), name)

    def test_a_hidden_word_is_never_run_and_a_lost_limit_stops_the_start(self):
        for argv, again, left_out in (
                (["claude", "--api-key", FILL, "--model", "opus"], ["claude", "--model", "opus"], ["--api-key"]),
                (["claude", "--token=" + FILL], ["claude"], ["--token"]),
                (["claude", "use ghp_" + FILL], ["claude"], ["a message with a secret in it"]),
                (["claude", "--mcp-config", '{"env":{"A_TOKEN":"%s"}}' % FILL, "--model", "opus"], ["claude", "--model", "opus"], ["--mcp-config"])):
            self.assertEqual(M.startable(M.command(argv)), (again, left_out, ""))
            self.assertEqual(start(argv), [*again, "--resume", SID])
        for argv, option in (
                (["claude", "--disallowedTools", "Bash", "Write(ghp_" + FILL + ")"], "--disallowedTools"),
                (["claude", "--settings", '{"apiKey":"%s","permissions":{"deny":["Bash"]}}' % FILL], "--settings"),
                (["codex", "-c", "model_providers.x.api_key=" + FILL], "-c"),
                (["claude", "--base-url=https://user:" + FILL + "@h"], "--base-url")):
            self.assertEqual(M.startable(M.command(argv))[2], option)
            self.assertIsNone(start(argv))
            row, = J.recoverable([{"agent": "claude", "running": False, "cwd": "/w", "sid": SID, "argv": M.command(argv)}])
            self.assertIn(option, J.start_note(row))
            self.assertIn(SID, J.start_note(row))


if __name__ == "__main__":
    unittest.main()
