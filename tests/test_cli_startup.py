"""Launchers work from links, stay out of kitty's reload set and cache only the needed commands."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class StartupTests(unittest.TestCase):
    def test_embedded_entry_point_and_reload_boundary(self):
        loader = importlib.machinery.SourceFileLoader("cli", str(ROOT / "bin/kittymux"))
        cli = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        old_path = sys.path[:]
        self.addCleanup(setattr, sys, "path", old_path)
        loader.exec_module(cli)
        import kirx_cli
        import kittymux_reload
        from contextlib import redirect_stdout
        from io import StringIO
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(cli.main(["--version"]), 0)
        self.assertEqual(out.getvalue(), kirx_cli.VERSION + "\n")
        self.assertEqual(Path(kirx_cli.CLI_PATH), ROOT / "bin/kittymux")
        modules = {name: mod for name, mod in sys.modules.items() if name.split(".")[0] == "kirx_cli"}
        self.assertIn("kirx_cli.dispatch", modules)
        self.assertEqual(kittymux_reload.reload_all(modules), {"reloaded": [], "failed": {}})

    def test_read_only_install_and_lazy_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            install = root / "install"
            (install / "bin").mkdir(parents=True)
            package = install / "python/kirx_cli"
            shutil.copytree(ROOT / "python/kirx_cli", package, ignore=shutil.ignore_patterns("__pycache__"))
            for name in ("kittymux_cliargs", "kittymux_retired", "kittymux_switches", "kittymux_skill"):
                shutil.copy(ROOT / "python" / f"{name}.py", package.parent)
            for exe in ("kirx", "kittymux"):
                shutil.copy(ROOT / "bin" / exe, install / "bin")
                (root / exe).symlink_to(install / "bin" / exe)
            cache = root / "cache"
            env = dict(PATH=os.environ["PATH"], HOME=tmp, XDG_CACHE_HOME=str(cache), REX_AUTOSTART="0")

            def run(*args):
                return subprocess.check_output(args, cwd=root, env=env, text=True)

            for directory in (package, package.parent):
                directory.chmod(0o555)
            try:
                version = run(root / "kirx", "--version")
                self.assertEqual(run(root / "kirx", "version"), "kirX " + version)
                self.assertEqual(run(root / "kittymux", "version"), "kittymux " + version)
                self.assertIn("kirx palette", run(root / "kirx", "help"))
                # A privileged builder can write even to mode 0555. Check the cache Python actually uses.
                base = package if os.access(package, os.W_OK) else cache
                cached = list(base.rglob("dispatch.*.pyc"))
                self.assertEqual(len(cached), 1)
                stamp = cached[0].stat().st_mtime_ns
                self.assertFalse(list(base.rglob("tabs.*.pyc")))
                self.assertIn('"windows": []', run(root / "kirx", "tabs", "--json"))
                self.assertEqual(len(list(base.rglob("tabs.*.pyc"))), 1)
                self.assertEqual(cached[0].stat().st_mtime_ns, stamp)
                self.assertFalse(list(base.rglob("doctor.*.pyc")))
                env["XDG_CACHE_HOME"] = str(root / "kirx")  # file instead of a writable directory
                self.assertEqual(run(root / "kirx", "--version"), version)
            finally:
                for directory in (package.parent, package):
                    directory.chmod(0o755)
