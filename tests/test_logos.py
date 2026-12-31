"""Coloured app logo manifest, asset files, and lookup rules."""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "python"))


class LogoAssetsTest(unittest.TestCase):
    def test_manifest_and_svg_files_match_without_google_amp(self):
        import kittymux_logos as L

        manifest_path = os.path.join(L.LOGOS_DIR, "sources.json")
        self.assertTrue(os.path.isfile(manifest_path), "assets/logos/sources.json missing")
        with open(manifest_path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertNotIn("amp", data, "Google's AMP SVG must not be copied into assets/logos")
        self.assertGreaterEqual(len(data), 35)
        referenced = set()
        for key, entry in data.items():
            self.assertTrue(entry.get("title"), key)
            self.assertTrue(entry.get("site"), key)
            self.assertIn("brand", entry, key)
            self.assertIn("route", entry, key)
            files = entry.get("files") or {}
            self.assertTrue(files.get("light") and files.get("dark"), key)
            for fname in files.values():
                self.assertFalse(fname.startswith("amp"), (key, fname))
                self.assertTrue(os.path.isfile(os.path.join(L.LOGOS_DIR, fname)), (key, fname))
                referenced.add(fname)
        on_disk = {f for f in os.listdir(L.LOGOS_DIR) if f.endswith(".svg")}
        self.assertEqual(on_disk, referenced, "unlisted or missing SVG files in assets/logos")

    def test_brand_rules_links_preserved_where_known(self):
        import kittymux_logos as L

        with open(os.path.join(L.LOGOS_DIR, "sources.json"), encoding="utf-8") as f:
            data = json.load(f)
        for key in ("bun", "cursor", "deno", "docker", "github", "nodedotjs", "openai", "vercel"):
            self.assertTrue(str(data[key]["brand"]).startswith("https://"), key)

    def test_lookup_maps_agents_tools_amp_and_unknown_shells(self):
        import kittymux_logos as L

        self.assertEqual(L.spec_for("claude").ground, 0xD97757)
        self.assertEqual(L.spec_for("claude").mark, 0xFFFFFF)
        self.assertEqual(L.key_for_agent("codex"), "codex")
        self.assertEqual(L.spec_for("codex").ground, 0xFFFFFF)
        self.assertEqual(L.spec_for("codex").mark, 0x000000)
        self.assertEqual(L.ground_for(L.spec_for("codex"), dark=True), 0xF1F2F4)
        self.assertEqual(L.ground_for(L.spec_for("codex"), dark=False), 0xFFFFFF)
        self.assertEqual(L.key_for_agent("vibe"), "mistral")
        self.assertEqual(L.key_for_tool("nvim"), "neovim")
        self.assertEqual(L.key_for_tool("vim"), "vim")
        self.assertEqual(L.key_for_tool("redis-cli"), "redis")
        self.assertEqual(L.key_for_tool("ssh"), "")
        self.assertEqual(L.key_for_tool("nano"), "")
        # Amp stays on the repository's own assets/icons/amp.svg, never assets/logos/
        amp = L.spec_for("amp")
        self.assertEqual(amp.key, "amp")
        self.assertEqual(os.path.realpath(amp.svg), os.path.realpath(os.path.join(ROOT, "assets", "icons", "amp.svg")))
        # Unknown programs fall back to the shell tile
        for missing in ("", "aider", "crush", "ssh", "nonesuch"):
            sp = L.spec_for(missing)
            self.assertEqual(sp.key, "shell", missing)
            self.assertEqual(sp.ground, L.SHELL_GROUND)
            self.assertEqual(sp.svg, "")

    def test_the_tool_does_not_depend_on_process_order(self):
        import kittymux_logos as L
        for names, logo in ((("git", "nvim"), "neovim"), (("pnpm", "node"), "pnpm"), (("vite", "node"), "vite"), (("vite", "gh"), "github"), (("htop", "git"), "git"), (("htop",), "")):
            cmds = [[n] for n in names]
            self.assertEqual((L.logo_for_cmdlines(cmds), L.logo_for_cmdlines(cmds[::-1])), (logo, logo))

    def test_the_stack_keeps_pane_order(self):
        import kittymux_logos as L
        self.assertEqual(L.stack([("", ""), ("claude", "claude"), ("", "neovim"), ("codex", "codex")]), ("claude", "codex", "neovim", ""))

    def test_full_bleed_marks_flagged(self):
        import kittymux_logos as L

        for key in ("kimi", "kiro", "opencode", "typescript", "npm"):
            self.assertTrue(L.spec_for(key).full_bleed, key)
        for key in ("claude", "codex", "docker", "neovim", "python"):
            self.assertFalse(L.spec_for(key).full_bleed, key)

    def test_import_survives_older_kittymux_agents_module(self):
        """Mid-upgrade reload imports kittymux_logos before kittymux_agents is refreshed."""
        import importlib
        import types
        from unittest import mock

        old_agents = types.ModuleType("kittymux_agents")
        old_agents.AGENTS = {"claude": ("claude", 0xD97757)}
        old_agents.brand_of = lambda name: name
        with mock.patch.dict(sys.modules, {"kittymux_agents": old_agents}):
            sys.modules.pop("kittymux_logos", None)
            mod = importlib.import_module("kittymux_logos")
            self.assertEqual(mod.spec_for("amp").key, "amp")
            self.assertEqual(mod.spec_for("claude").key, "claude")
        sys.modules.pop("kittymux_logos", None)
        importlib.import_module("kittymux_logos")


if __name__ == "__main__":
    unittest.main()
