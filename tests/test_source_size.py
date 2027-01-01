"""Keep new source files small. Lower an exception whenever that file shrinks."""
import ast
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
EXCEPTIONS = {
    "python/kittymux_barsize.py": 1057,
    "python/kittymux_rexclient.py": 1269,
    "python/kittymux_scan.py": 1832,
    "python/palette-kit.py": 1027,
    "python/tab_bar.py": 1176,
    "tests/test_scan.py": 2294,
}


def sources():
    names = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=ROOT)
    for name in filter(None, names.decode().split("\0")):
        path = ROOT / name
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as f:
            line = f.readline(256)
            if (path.suffix in {".py", ".pyi", ".sh", ".bash", ".zsh", ".fish", ".rs", ".slang"}
                    or path.name == "PKGBUILD"
                    or re.match(rb"^#!.*\b(python[\d.]*|(?:ba|da|k|z)?sh|fish)\b", line)):
                f.seek(0)
                yield name, sum(1 for _ in f)


class SourceSizeTests(unittest.TestCase):
    def test_only_existing_large_files_and_only_at_their_current_size(self):
        self.assertEqual({name: size for name, size in sources() if size > 1000}, EXCEPTIONS)

    def test_cli_stays_split(self):
        self.assertLess(len((ROOT / "bin/kittymux").read_bytes().splitlines()), 100)
        for path in (ROOT / "python/kirx_cli").rglob("*.py"):
            with self.subTest(module=path.name):
                source = path.read_text()
                self.assertLessEqual(len(source.splitlines()), 800)
                for node in ast.walk(ast.parse(source)):
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        self.assertLessEqual(node.end_lineno - node.lineno + 1, 150, node.name)
