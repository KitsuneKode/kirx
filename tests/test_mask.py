"""What is hidden in a stored command: real secrets, and nothing a conversation needs to start again with the same limits."""
import json
import os
import sys
import time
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
                (["claude", "--settings", '{"env": {"SOME_AUTH_TOKEN": "%s"}}' % FILL], ["claude", "--settings", '{"env": {"SOME_AUTH_TOKEN": "<redacted>"}}']),
                (["claude", "--settings", '{"apiKey":"%s"}' % FILL], ["claude", "--settings", '{"apiKey": "<redacted>"}']),
                (["claude", "--url=https://user:" + FILL + "@h/x"], ["claude", "--url=https://<redacted>@h/x"]),
                (["claude", "--url=HTTPS://" + FILL + "@h/x"], ["claude", "--url=HTTPS://<redacted>@h/x"]),
                (["claude", "--header", "Authorization: Bearer " + FILL], ["claude", "--header", "Authorization: <redacted>"])):
            with self.subTest(stored=stored):
                self.assertEqual(M.command(argv), stored)
                self.assertEqual(M.command(stored), stored)                     # and again changes nothing
        for shape in ("sk-" + "proj-" + FILL, "sk-" + "y" * 30, "sbp_" + FILL, "ghp_" + FILL, "github_pat_" + FILL, "glpat-" + FILL, "AKIA" + "A" * 16,
                      "xoxb-" + FILL, "eyJ" + "a" * 20 + "." + "b" * 12 + "." + "c" * 8):
            self.assertEqual(M.command(["claude", f"use {shape} please"]), ["claude", "use <redacted> please"])

    def test_secrets_are_found_by_reading_what_holds_them(self):
        """Spaces in a config, an address inside an address, cookies, a command of several lines, JSON inside JSON."""
        two, api, tok, pw = FILL + " " + FILL, "api_" + "key", "tok" + "en", "pass" + "word"
        for argv, stored in (
                (["codex", "-c", f'model_providers.x.{api} = "{two}"'], ["codex", "-c", "model_providers.x.api_key = <redacted>"]),
                (["codex", "-c", f'x = {{ name = "x", {api} = "{FILL}" }}'], ["codex", "-c", 'x = { name = "x", api_key = <redacted> }']),
                (["claude", f"--url=https://h.invalid/?a=1&access_{tok}={FILL}&b=2"], ["claude", "--url=https://h.invalid/?a=1&access_token=<redacted>&b=2"]),
                (["claude", f"--url=https://h.invalid/?n=https%3A%2F%2Fo.invalid%2F%3F{tok}%3D{FILL}&b=2"], ["claude", "--url=https://h.invalid/?n=<redacted>&b=2"]),
                (["claude", f"--url=https://h.invalid/?n=https%3A%2F%2Fo.invalid%2F%3Fu%3Dhttps%253A%252F%252Fq.invalid%252F%253F{tok}%253D{FILL}"], ["claude", "--url=https://h.invalid/?n=<redacted>"]),
                (["claude", "-H", f"Cookie: a={FILL}; b={FILL}"], ["claude", "-H", "Cookie: <redacted>"]),
                (["claude", f"do curl -H 'X-Auth-{tok}: {FILL}' -b 'a={two}' https://h.invalid"], ["claude", "do curl -H 'X-Auth-token: <redacted>' -b <redacted> https://h.invalid"]),
                (["claude", f"run x \\\n  --{tok} \\\n  {FILL} \\\n  --fast"], ["claude", "run x \\\n  --token \\\n  <redacted> \\\n  --fast"]),
                (["claude", f"set -e\nexport A_{tok.upper()}='{FILL}\n{FILL}'\nmake"], ["claude", "set -e\nexport A_TOKEN=<redacted>\nmake"]),
                (["claude", "--settings", json.dumps({"env": json.dumps({pw: f'a"{two}'})})], ["claude", "--settings", json.dumps({"env": json.dumps({pw: "<redacted>"})})]),
                (["claude", f'run x --data "{{\\"{pw}\\": \\"{two}\\"}}" y'], ["claude", 'run x --data "{\\"password\\": <redacted>}" y']),
                (["claude", f'run A_{tok.upper()}="{two}'], ["claude", "run A_TOKEN=<redacted>"]),
                *(([w, f"curl {form} https://h.invalid"], [w, f"curl {safe} https://h.invalid"]) for w, form, safe in (
                    ("claude", f"-uuser:{FILL}", "-u<redacted>"), ("claude", f"-su user:{FILL}", "-su <redacted>"), ("claude", f"-sSLuuser:{FILL}", "-sSLu<redacted>"),
                    ("claude", f"-u'user:{two}'", "-u<redacted>"), ("claude", f'"-uuser:{FILL}"', '"-u<redacted>"'), ("claude", f'"-u" "user:{FILL}"', '"-u" <redacted>'),
                    ("claude", f"-bname={FILL}", "-b<redacted>"), ("claude", f"-sb name={FILL}", "-sb <redacted>"), ("claude", f"--user=user:{FILL}", "--user=<redacted>"),
                    ("claude", f"-HX-Auth-{tok}:{FILL}", "-HX-Auth-token: <redacted>"), ("claude", f'"-HAuthorization: Basic {FILL}" -s', '"-HAuthorization: <redacted>" -s'),
                    ("claude", f"-sH'Cookie: a={two}' -s", "-sH'Cookie: <redacted>' -s"), ("claude", f"-d{tok}={FILL}", "-dtoken=<redacted>"),
                    ("claude", f"""-d'{{"{tok}":"{FILL}"}}' -s""", """-d'{"token":<redacted>}' -s"""))),
                (["claude", f'deploy "--{tok}" {FILL} --fast'], ["claude", 'deploy "--token" <redacted> --fast']),
                (["claude", f"deploy '--{tok}' '{two}' --fast"], ["claude", "deploy '--token' <redacted> --fast"]),
                (["claude", f'sh -c "deploy \\"--{tok}\\" {FILL} --fast"'], ["claude", 'sh -c "deploy \\"--token\\" <redacted> --fast"']),
                (["claude", f'"--{tok}"', FILL], ["claude", '"--token"', "<redacted>"]),
                (["claude", f"deploy --verbose --{tok} {FILL}"], ["claude", "deploy --verbose --token <redacted>"]),
                (["claude", f"deploy -v -{tok} {FILL} --limit 5"], ["claude", "deploy -v -token <redacted> --limit 5"]),
                (["claude", f'CMD="A_{tok.upper()}={FILL} run" --limit 5'], ["claude", 'CMD="A_TOKEN=<redacted> run" --limit 5']),
                (["claude", f"--url=https://h.invalid/?next=https://o.invalid/?{tok}={FILL}&b=2"], ["claude", "--url=https://h.invalid/?next=https://o.invalid/?token=<redacted>&b=2"]),
                (["claude", f"see https://h.invalid/?a=https://o.invalid/?b=https://q.invalid/?sig={FILL}#top"], ["claude", "see https://h.invalid/?a=https://o.invalid/?b=https://q.invalid/?sig=<redacted>#top"]),
                (["claude", "use -----BEGIN RSA PRIVATE " + f"KEY-----\n{FILL}\n{FILL}"], ["claude", "use <redacted>"])):
            with self.subTest(stored=stored):
                self.assertEqual(M.command(argv), stored)
                self.assertEqual(M.command(stored), stored)

    def test_what_only_looks_like_it_is_kept(self):
        for argv in (["claude", "see https://h.invalid:8080/@scope/pkg?page=2&next=%2Fdocs%3Fpage%3D3#top"], ["claude", "bearer authentication explained"], ["codex", "-c", 'model = "gpt"'],
                     ["claude", "--settings", '{"env": {"A": "b"},"n":1}'], ["claude", "note: a well-known thing: yes"], ["claude", "run ssh -b 10.0.0.1 h"],
                     ["claude", "curl -sSL -b jar.txt -u name --cookie-jar=a=b --user-agent a:b -Hx:y -d@body.json -da=b -o out https://h.invalid"], ["claude", 'deploy "--verbose" "--dir" x']):
            self.assertEqual(M.command(argv), argv)

    def test_a_very_long_word_does_not_hold_kitty_up(self):
        started = time.monotonic()
        for text in ("a" * 100000, "--a " * 25000, "://a:" * 20000, "a" + " " * 100000, "\\" * 100000, '"' * 100000, "a=" * 50000, 'a="' * 30000, "a='b' " * 20000, "--token x " * 10000, "h://h?" + "a=" * 50000, "curl " + '-u"' * 30000, "curl " + "-da=" * 30000, "curl " + '"-u' * 30000, "h://h?" + "?a=b%20" * 15000):
            M.text(text)
        self.assertLess(time.monotonic() - started, 2)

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
                (["claude", "--mcp-config", '{"env":{"A_TOKEN":"%s"}}' % FILL, "--model", "opus"], ["claude", "--model", "opus"], ["--mcp-config"]),
                # it takes several values: one that stays behind would be read as your first message
                (["claude", "--mcp-config", '{"env":{"A_TOKEN":"%s"}}' % FILL, "other.json", "--model", "opus"], ["claude", "--model", "opus"], ["--mcp-config"]),
                (["claude", "--mcp-config", "first.json", '{"env":{"A_TOKEN":"%s"}}' % FILL, "other.json"], ["claude"], ["--mcp-config"])):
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
