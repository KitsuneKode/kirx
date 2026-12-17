"""Public kirX contracts, checked against the CLI, smoke matrix and feature catalog."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import docs_status

README = ROOT / "README.md"
RELEASE = ROOT / "CHANGELOG.md"
DOCS = ROOT / "docs"
MIGRATION = DOCS / "users/coming-from-tmux-zellij-or-rex.mdx"
PLATFORMS = DOCS / "users/platforms.mdx"
NOTES = ("compatibility", "try-it", "inbox", "sessions", "launcher", "notifications", "social-launch")
PAGES = [README, RELEASE, *DOCS.rglob("*.mdx"), *(DOCS / f"{name}.md" for name in NOTES)]
SITE = ROOT / "site/src"
SUMMARY = SITE / "routes/llms[.]txt.ts"
CLI = (ROOT / "bin/kittymux").read_text()
BORROWED = r"(?i)\bRex[- ]style\b|\bpreset (?:[\w-]+\|)*rex\b|\bRex (?:Light|Dark)\b"


class DocsSyncTests(unittest.TestCase):
    def test_tested_range_and_ci_matrix(self):
        minor = int(re.search(r"^TESTED_KITTY_MINOR = (\d+)", CLI, re.M)[1])
        ci = (ROOT / ".github/workflows/ci.yml").read_text()
        versions = re.findall(r"0\.\d+\.\d+", re.search(r"^ +kitty: \[.*\]", ci, re.M)[0])
        self.assertEqual(int(versions[-1].split(".")[1]), minor)
        span = f"tested range {versions[0]}–{versions[-1]}"
        for path in (README, RELEASE, MIGRATION, PLATFORMS, DOCS / "compatibility.md", SUMMARY):
            self.assertIn(span, path.read_text(), path)
        matrix = ", ".join(versions[:-1]) + " and " + versions[-1]
        for path in (PLATFORMS, DOCS / "compatibility.md"):
            self.assertIn(matrix, path.read_text(), path)
        for path in [*PAGES, SUMMARY]:
            for line in path.read_text().splitlines():
                if re.search(r"tested (?:range|on kitty|through|up to|against kitty)|(?:continuous integration|CI) runs", line, re.I):
                    claims = re.findall(r"\b0\.\d+\.\d+\b", line)
                    if claims:
                        self.assertEqual(claims[-1], versions[-1], f"{path}: {line}")
                        self.assertLessEqual(set(claims), set(versions), path)

    def test_public_feature_statuses(self):
        _, features = docs_status.load_flat_yaml((DOCS / "feature-status.yaml").read_text())
        statuses = {f["label"].lower(): f["status"] for f in features}
        table = Path(docs_status.PAGE).read_text()
        self.assertEqual(table, docs_status.sync(table, features))
        summaries = {README: "Command palette", RELEASE: "Command palette", MIGRATION: "Rex terminal attachment"}
        for path, label in summaries.items():
            self.assertIn(f"**{label} ({statuses[label.lower()]})**", path.read_text(), path)
        claim_pattern = (r"\b{label}\b(?:\*\*)?\s*(?:is |remains |stays |[:–—-] )?"
                         r"(?:in |a )?(?:\*\*|\()?(shipped|beta|planned)\b")
        for path in PAGES:
            text = path.read_text()
            for label, status in re.findall(r"\*\*([^*\n]+?) \((shipped|beta|planned)\)\*\*", text, re.I):
                self.assertIn(label.lower(), statuses, path)
                self.assertEqual(status.lower(), statuses[label.lower()], f"{path}: {label}")
            for label, claim in re.findall(r"^\| ([^|]+?) \| (shipped|beta|planned) \|", text, re.I | re.M):
                self.assertEqual(claim.lower(), statuses.get(label.lower()), f"{path}: {label}")
            for label, status in statuses.items():
                pattern = claim_pattern.format(label=re.escape(label))
                for claim in re.findall(pattern, text, re.I):
                    self.assertEqual(claim.lower(), status, f"{path}: {label}")

    def test_public_naming(self):
        self.assertIn("# kirX\n", README.read_text())
        for path in PAGES:
            text = path.read_text()
            self.assertNotRegex(text, BORROWED, path)
            self.assertNotRegex(text, r"\b(?:Kittymux|KirX)\b", path)
            if path == README or path.suffix == ".mdx":
                self.assertNotRegex(text, r"(?<!formerly )(?<![/`\w-])kittymux(?![.\w/:-])", path)
        for path in [SUMMARY, SITE / "lib/seo.ts", SITE / "routes/index.tsx", *(SITE / "components/landing").glob("*.tsx")]:
            self.assertNotRegex(path.read_text(), BORROWED, path)
        self.assertNotIn("usage: kittymux ", CLI)
        self.assertNotRegex(CLI, BORROWED)
        self.assertIn("`kirx palette`", README.read_text().split("##", 1)[0])
        self.assertIn('pkgdesc="kirX', (ROOT / "packaging/PKGBUILD").read_text())


class CommandTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)

    def cli(self, *args, exe="kirx"):
        env = {"HOME": str(self.state), "PATH": os.environ["PATH"], "KITTYMUX_STATE": str(self.state),
               "KITTYMUX_SOCKET_DIRS": str(self.state), "PYTHONDONTWRITEBYTECODE": "1"}
        result = subprocess.run([ROOT / "bin" / exe, *args], env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return result.stdout

    def test_both_entrypoints_advertise_palette_first(self):
        help_text = self.cli("--help")
        self.assertEqual(help_text, self.cli("--help", exe="kittymux"))
        self.assertTrue(help_text.startswith("kirX"))
        self.assertEqual(re.findall(r"^  kirx ([\w-]+)", help_text, re.M)[0], "palette")
        self.assertIn("kirx settings", help_text)
        self.assertNotRegex(help_text, r"(?m)^  (?:kittymux |kirx features\b)")
        self.assertNotRegex(help_text, BORROWED)
        self.assertNotRegex(self.cli("settings", "--help"), BORROWED)

    def test_version_and_legacy_executable(self):
        version = re.search(r'^VERSION = "([^"]+)"', CLI, re.M)[1]
        for exe in ("kirx", "kittymux"):
            self.assertEqual(self.cli("--version", exe=exe), f"{version}\n")
        self.assertEqual(self.cli("version"), f"kirX {version}\n")
        self.assertEqual(self.cli("version", exe="kittymux"), f"kittymux {version}\n")

    def test_features_shares_settings_and_state(self):
        self.cli("features", "off", "hue", exe="kittymux")
        self.assertTrue((self.state / "hue-off").exists())
        settings = self.cli("settings")
        self.assertIn("usage-live", settings)
        self.assertEqual(self.cli("features", "list"), settings)
        self.assertEqual(self.cli("features", "--help"), self.cli("settings", "--help"))
        self.assertIn("Settings", self.cli("palette", "--help"))
        self.cli("features", "reset", "hue")
        self.assertFalse((self.state / "hue-off").exists())

    def test_legacy_single_switch_still_accepts_explicit_on(self):
        self.cli("features", "on", "usage-live", exe="kittymux")
        self.assertRegex(self.cli("settings"), r"(?m)^  usage-live\s+on\s+file")

    def test_old_preset_is_silent_and_keeps_pixel_flags(self):
        old = self.cli("settings", "preset", "rex")
        flags = set(self.state.iterdir())
        self.assertTrue((self.state / "pxbar-on").exists())
        self.assertIn("preset kirx", old)
        self.cli("settings", "reset", "all")
        self.assertEqual(self.cli("settings", "preset", "kirx"), old)
        self.assertEqual(set(self.state.iterdir()), flags)
        self.cli("features", "preset", "minimal")
        self.assertTrue((self.state / "pxbar-on").exists())
