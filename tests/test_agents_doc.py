"""The agent guide stays lean, honest and complete: AGENTS.md is the short contract, docs/agents/ holds the detail, and neither names a script that does not exist
or leaves one out. (The guide was one 49 KB file; it is split so an agent reads what it needs, and this test keeps the split from rotting.)"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES = ("layout", "status-contract", "conventions", "verify")
SCRIPT = re.compile(r"\b((?:smoke|shot|stress|soak|profile)_[a-z0-9_]+|test_(?:mux_status|socket_lib|install)|look(?=\.sh|`)|(?:xvfb|screen|hyprland|bench_feel)(?=\.sh))\b")   # rigs and shell tests; unit tests are found by discovery


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def test_scripts():
    """Every shell rig/test in tests/ (probe_*.sh are one-off probes, described by one line)."""
    return {os.path.splitext(n)[0] for n in os.listdir(os.path.join(ROOT, "tests")) if n.endswith(".sh") and not n.startswith("probe_")}


class AgentGuide(unittest.TestCase):
    def test_the_contract_is_short_and_says_who_it_is_for(self):
        text = read("AGENTS.md")
        self.assertLess(len(text), 16_000, "AGENTS.md is the short contract: move detail into docs/agents/")
        for heading in ("## Who this file is for", "## What lives where", "## Read before you change, run after", "## How work flows", "## Definition of done", "## Rules"):
            self.assertIn(heading, text)

    def test_every_page_exists_and_is_linked(self):
        text = read("AGENTS.md")
        for page in PAGES:
            self.assertTrue(os.path.exists(os.path.join(ROOT, "docs", "agents", page + ".md")), page)
            self.assertIn(f"docs/agents/{page}.md", text, f"AGENTS.md does not point at {page}.md")

    def test_every_page_points_back(self):
        for page in PAGES:
            self.assertIn("AGENTS.md", read("docs", "agents", page + ".md"), page)

    def test_named_scripts_exist(self):
        have = test_scripts()
        for where in (("AGENTS.md",),) + tuple(("docs", "agents", p + ".md") for p in PAGES):
            for name in set(SCRIPT.findall(read(*where))):
                self.assertIn(name, have, f"{'/'.join(where)} names {name}, which is not in tests/")

    def test_no_script_is_left_out(self):
        text = read("AGENTS.md") + "".join(read("docs", "agents", p + ".md") for p in PAGES)
        named = set(SCRIPT.findall(text))
        for name in sorted(test_scripts()):
            self.assertIn(name, named, f"tests/{name} is described nowhere in the agent guide: add it to docs/agents/verify.md")

    def test_paths_in_the_tables_exist(self):
        for where in (("AGENTS.md",),) + tuple(("docs", "agents", p + ".md") for p in PAGES):
            for path in set(re.findall(r"`((?:docs|site|tests|tools|bin|python|lib|assets)/[A-Za-z0-9_./*-]+\.(?:md|mdx|py|sh|mjs|json|yml|yaml|tpl))`", read(*where))):
                if "*" in path:
                    continue
                self.assertTrue(os.path.exists(os.path.join(ROOT, path)), f"{'/'.join(where)} names {path}, which does not exist")


class CiRuns(unittest.TestCase):
    """docs/agents/verify.md says every new rig goes in CI; six real-kitty rigs (the pixel bar's among them) never did, and nothing
    noticed. A rig CI skips is a rig nobody runs."""

    def test_every_smoke_rig_runs_in_ci(self):
        from tools import ci
        rigs = {n[6:-3] for n in os.listdir(os.path.join(ROOT, "tests"))
                if n.startswith("smoke_") and n.endswith(".sh")} | {"install"}
        for full, expected in ((False, set(ci.PR)), (True, rigs)):
            selected = {}
            for job in ci.matrix(full):
                v = job["kitty"]
                names = ci.shards(v, full)[job["shard"]]
                self.assertTrue(names)
                self.assertEqual(job["agents"], "agents" in names)
                selected.setdefault(v, []).extend(names)
            self.assertEqual(set(selected), set(ci.VERSIONS if full else ci.ENDS))
            for v, names in selected.items():
                allowed = expected.copy()
                if v != ci.VERSIONS[-1]:
                    allowed -= ci.NEWEST
                if v == ci.VERSIONS[0]:
                    allowed -= ci.SINCE_492
                self.assertCountEqual(names, allowed, v)
        self.assertFalse(set(ci.PR) & set(ci.FULL))
        self.assertIn("apps", ci.PR)
        self.assertIn("agents", ci.FULL)

    def test_doctor_names_the_newest_kitty_ci_tests(self):
        from tools import ci
        newest = max(int(v.split(".")[1]) for v in ci.VERSIONS)
        tested = int(re.search(r"^TESTED_KITTY_MINOR\s*=\s*(\d+)", read("python", "kirx_cli", "doctor.py"), re.M).group(1))
        self.assertEqual(tested, newest, "kirx_cli/doctor.py TESTED_KITTY_MINOR must match the newest kitty in the CI matrix")


if __name__ == "__main__":
    unittest.main()
