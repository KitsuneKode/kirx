"""Exercise the real install entry points against disposable release trees."""
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Recovery(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home = home = Path(t.name)
        self.data = home / ".local/share/kirx"
        self.data.mkdir(parents=True)
        self.cfg = home / ".config/kitty"
        self.conf = self.cfg / "kitty.conf"
        self.bin = home / ".local/bin"
        self.font = home / ".local/share/fonts/kittymux-icons.ttf"
        self.env = dict(HOME=t.name, KITTYMUX_SOCKET_DIRS=t.name, REX_AUTOSTART="0",
                        PATH=f"{home}:{self.bin}:/usr/bin:/bin", PYTHONDONTWRITEBYTECODE="1")
        self.stub("kitty", 'echo "kitty 0.51.1"')
        self.stub("cargo", "exit 1")
        self.stub("fc-cache", "exit 0")
        self.stub("gh", "exit 0")

    def stub(self, name, body):
        path = self.home / name
        path.write_text("#!/bin/bash\n" + body + "\n")
        path.chmod(0o755)

    def call(self, *argv, check=True, **env):
        p = subprocess.run(argv, env={**self.env, **env}, capture_output=True, timeout=12,
                           start_new_session=True, cwd=self.home, stdin=subprocess.DEVNULL)
        if check:
            self.assertEqual(p.returncode, 0, p.stderr[-400:])
        return p

    def tree(self, n):
        root = self.home / f"stage-{n}"
        root.mkdir()
        for folder in ("bin", "lib", "python", "integrations", "packaging"):
            shutil.copytree(ROOT / folder, root / folder, ignore=shutil.ignore_patterns("__pycache__"))
        for path in (*ROOT.glob("*.tpl"), ROOT / "install.sh", ROOT / "kittymux.conf"):
            shutil.copy(path, root)
        (root / "assets").mkdir()
        (root / "assets/kittymux-icons.ttf").write_bytes(f"font {n}".encode())
        with (root / "kittymux-keys.conf.tpl").open("a") as f:
            f.write(f"\n# version {n}\n")
        (root / "RELEASE").write_text(f"v1.0.{n}")
        return root

    def switch(self, n, **kwargs):
        return self.call(sys.executable, "-I", ROOT / "packaging/switch.py", self.data, self.tree(n), **kwargs)

    def snapshot(self):
        return {str(p): os.readlink(p) if p.is_symlink() else p.read_bytes()
                for root in (self.cfg, self.bin, self.font.parent) for p in root.glob("*")
                if p.is_symlink() or p.is_file()}

    def test_failed_checkout_migration(self):
        parent = self.home / "dotfiles"
        parent.mkdir()
        real = parent / "kitty.conf"
        real.write_bytes(b"font_size 13\n")
        self.cfg.mkdir(parents=True)
        self.conf.symlink_to(real)
        self.call(ROOT / "install.sh")
        before = self.snapshot()
        for target, mode in ((real, 0o444), (parent, 0o555)):
            with self.subTest(target=target):
                original = target.stat().st_mode
                target.chmod(mode)
                try:
                    p = self.switch(mode, check=False)
                    self.assertNotEqual(p.returncode, 0)
                    self.assertNotIn(b"Traceback", p.stderr)
                    self.assertEqual(before, self.snapshot())
                    self.assertFalse((self.data / "current").is_symlink())
                finally:
                    target.chmod(original)

    def test_fc_cache_is_optional(self):
        self.stub("fc-cache", "exit 1")
        self.assertIn(b"fc-cache", self.switch(1).stderr)
        self.assertTrue((self.bin / "kirx").exists())
        self.assertIn(b"fc-cache", self.call(self.bin / "kirx", "uninstall", "--yes").stderr)

    def test_signal_during_font_refresh_leaves_complete_release(self):
        self.switch(0)
        for n, sig in enumerate(("INT", "HUP", "TERM", "KILL"), 1):
            with self.subTest(sig=sig):
                self.stub("fc-cache", f'kill -{sig} -- -$(ps -o pgid= -p $$ | tr -d " ")')
                self.assertNotEqual(self.switch(n, check=False).returncode, 0)
                self.stub("fc-cache", "exit 0")
                self.assertEqual(self.font.read_text(), f"font {n}")
                self.assertIn(f"# version {n}", (self.cfg / "kittymux-keys.conf").read_text())
                self.call(sys.executable, ROOT / "packaging/switch.py", self.data, self.data / f"v1.0.{n}")
                self.assertEqual((self.data / "previous").resolve(), self.data / f"v1.0.{n-1}")

    def test_upgrade_only_switches_release(self):
        self.switch(1)
        before = self.snapshot()
        stamp = self.conf.stat().st_mtime_ns
        newer = self.tree(2)
        (newer / "python/kittymux_new.py").write_text("# new")
        self.call(sys.executable, ROOT / "packaging/switch.py", self.data, newer)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(self.conf.stat().st_mtime_ns, stamp)
        self.assertEqual(self.font.read_text(), "font 2")
        self.assertIn("# version 2", (self.cfg / "kittymux-keys.conf").read_text())
        self.assertEqual((self.data / "previous").resolve(), self.data / "v1.0.1")
        self.call(self.bin / "kirx", "upgrade", "--rollback")
        self.assertEqual(self.font.read_text(), "font 1")
        self.assertIn("# version 1", (self.cfg / "kittymux-keys.conf").read_text())
        self.assertFalse(any(p.is_symlink() and not p.exists() for p in self.cfg.iterdir()))

    def test_empty_and_damaged_legacy_log(self):
        journal = self.data / ".install-undo.json"
        journal.touch()
        self.switch(1)
        self.assertFalse(journal.exists())
        journal.write_bytes(b"partial")
        p = self.switch(2, check=False)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn(bytes(journal), p.stderr)
        self.assertNotIn(b"Traceback", p.stderr)
        self.assertEqual(self.font.read_text(), "font 1")

    def test_uninstall_recovers_legacy_upgrade_before_removing_files(self):
        import base64
        import hashlib
        import json
        self.switch(1)
        edge = self.cfg / "include-tab-edge.conf"
        before, after = edge.read_bytes(), b"interrupted change"
        edge.write_bytes(after)
        journal = self.data / ".install-undo.json"
        journal.write_text(json.dumps([[str(edge), hashlib.sha256(before).hexdigest(),
            hashlib.sha256(after).hexdigest(), base64.b64encode(before).decode(), 0o600]]))
        self.call(self.bin / "kirx", "uninstall", "--yes")
        self.assertFalse(edge.exists() or journal.exists())
        self.switch(2)
        self.assertEqual(edge.read_text(), "tab_bar_edge left\n")

    def test_at_in_home(self):
        home = self.home / "name@host"
        self.call(ROOT / "install.sh", HOME=str(home))
        self.assertTrue((home / ".config/kitty/kitty.conf").exists())

    def test_uninstall_retry_with_remaining_receipt(self):
        self.conf.parent.mkdir(parents=True)
        self.conf.write_bytes(b"font_size 13")
        self.switch(1)
        self.conf.write_bytes(b"font_size 13")
        self.call(self.bin / "kirx", "uninstall", "--yes")
        self.assertFalse((self.cfg / ".kirx-install.json").exists())
        self.assertEqual(self.conf.read_bytes(), b"font_size 13")
        self.switch(2)

    def test_legacy_font(self):
        self.font.parent.mkdir()
        self.font.write_bytes(b"older icon font")
        self.call(ROOT / "install.sh")
        self.assertEqual(self.font.read_bytes(), (ROOT / "assets" / self.font.name).read_bytes())
        self.assertTrue(any(p.read_bytes() == b"older icon font" for p in self.font.parent.glob("*.bak.*")))

    def test_custom_config(self):
        cfg = self.home / "custom"
        self.env["KITTY_CONFIG_DIRECTORY"] = str(cfg)
        self.switch(1)
        self.assertTrue((cfg / "kitty.conf").exists())
        self.assertFalse(self.cfg.exists())
        self.call(self.bin / "kirx", "uninstall", "--yes")
        self.assertFalse((cfg / "kitty.conf").exists())

    def test_hook_paths(self):
        (self.home / ".claude").mkdir()
        self.switch(1)
        self.call(self.bin / "kirx", "hooks", "--ask", "--install")
        self.call(self.bin / "kirx", "hooks", "--opencode", "--install")
        self.switch(2)
        for path in (".claude/settings.json", ".config/opencode/plugins/kittymux-agent-state.js"):
            text = (self.home / path).read_text()
            self.assertIn(str(self.data / "current"), text)
            self.assertNotIn("/v1.0.1/", text)

    def test_clean_only_orphaned_downloads(self):
        abandoned = self.data / ".install.99999999.abcdefgh"
        active = self.data / f".install.{os.getpid()}.abcdefgh"
        unrelated = self.data / ".install.99999999.untagged"
        for path in (active, abandoned, unrelated):
            path.mkdir()
            if path != unrelated:
                (path / ".kirx-download").touch()
        self.stub("curl", "exit 1")
        self.assertNotEqual(self.call(ROOT / "get-kirx.sh", check=False).returncode, 0)
        self.assertFalse(abandoned.exists())
        self.assertTrue(active.exists() and unrelated.exists())

    def test_unsafe_paths(self):
        for name in ("has space", "$NAME", "two\nlines"):
            for script in ("install.sh", "get-kirx.sh"):
                with self.subTest(name=name, script=script):
                    home = self.home / name
                    p = self.call(ROOT / script, HOME=str(home), KIRX_RELEASE_URL="http://127.0.0.1:1", check=False)
                    self.assertNotEqual(p.returncode, 0)
                    self.assertIn(b"path", p.stderr)
                    self.assertFalse(home.exists())

    def test_old_kitty_on_mint(self):
        for distro in ("ubuntu", "linuxmint"):
            with self.subTest(distro=distro):
                script = (ROOT / "packaging/deps.sh").read_text().replace(
                    ". /etc/os-release", f'ID={distro}\nID_LIKE="ubuntu debian"')
                self.stub("kitty", "echo kitty 0.32.2")
                self.stub("curl", "echo \"$*\" > requested; exit 1")
                self.stub("dpkg-query", "echo install ok installed")
                result = self.call("bash", "-c", script, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("kitty-0.51.1", (self.home / "requested").read_text())

    def test_archive_and_attestation(self):
        import hashlib
        archive = self.home / f"kirx-linux-{os.uname().machine}.tar.gz"
        self.stub("curl", 'cp "$HOME/${!#}" "${!#}"')
        for case in ("parent", "absolute", "symlink", "hardlink", "attestation", "old-gh", "logged-out"):
            with self.subTest(case=case):
                (self.home / "ran").unlink(missing_ok=True)
                with tarfile.open(archive, "w:gz") as tar:
                    data = b'touch "$HOME/ran"\n'
                    item = tarfile.TarInfo("./packaging/deps.sh")
                    item.size = len(data)
                    tar.addfile(item, io.BytesIO(data))
                    if case not in ("attestation", "old-gh", "logged-out"):
                        info = tarfile.TarInfo({"parent": "../escape", "absolute": "/escape"}.get(case, "./bad"))
                        if case.endswith("link"):
                            info.type = tarfile.SYMTYPE if case == "symlink" else tarfile.LNKTYPE
                            info.linkname = "../../escape"
                        tar.addfile(info)
                digest = hashlib.sha256(archive.read_bytes()).hexdigest()
                (self.home / "SHA256SUMS").write_text(f"{digest}  {archive.name}\n")
                self.stub("gh", f"""
if [[ $1 == auth ]]; then [[ {case} != logged-out ]]; exit; fi
if [[ $3 == --help ]]; then [[ {case} != old-gh ]]; exit; fi
touch "$HOME/verified"
[[ {case} != attestation ]]
""")
                (self.home / "verified").unlink(missing_ok=True)
                result = self.call(ROOT / "get-kirx.sh", check=False)
                self.assertNotEqual(result.returncode, 0)
                if case in ("old-gh", "logged-out"):
                    self.assertIn(b"checksum only", result.stderr)
                    self.assertTrue((self.home / "ran").exists())
                    self.assertFalse((self.home / "verified").exists())
                    continue
                self.assertFalse((self.home / "ran").exists())
                if case == "attestation":
                    self.assertTrue((self.home / "verified").exists())
                else:
                    self.assertIn(b"unsafe archive", result.stderr.lower())

    def test_provenance_and_redirect_policy(self):
        workflow = (ROOT / ".github/workflows/release.yml").read_text()
        self.assertRegex(workflow, r"rust:[^ ]+@sha256:[a-f0-9]{64}")
        self.assertIn("attestations: write", workflow)
        self.assertRegex(workflow, r"actions/attest[^@]*@[a-f0-9]{40}")
        for script in ("get-kirx.sh", "packaging/deps.sh"):
            for line in (ROOT / script).read_text().splitlines():
                if line.strip().startswith("curl "):
                    self.assertIn("--proto '=https'", line)
                    self.assertIn("--proto-redir '=https'", line)

    def test_hook_prefix(self):
        payload = b'{"message":"ready"}'
        for data in (b"\xef\xbb\xbf" + payload, payload + b" trailing text"):
            for mode in ("native", "python"):
                p = subprocess.run([ROOT / "bin/mux-status", "--print", "waiting"], input=data,
                                   capture_output=True, env=dict(self.env, KIRX_NATIVE_HOOKS=mode))
                self.assertIn(b"cmVhZHk=", p.stdout)

    def test_reload_uses_selected_shader_tree(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import patch
        sys.path.insert(0, str(ROOT / "python"))
        self.addCleanup(sys.path.pop, 0)
        import kittymux_glsl as glsl
        import kittymux_layout as layout

        def unexpected(*args):
            raise AssertionError("tried to compile a shipped shader")

        slang = SimpleNamespace(build_custom_shader_pipeline_glsl=unexpected,
                                parse_pipeline=lambda path: {"groups": [{"shaders": (Path(path).stem,)}]})
        fake = {"kitty.constants": SimpleNamespace(version=(0, 51, 1)),
                "kitty.shaders": SimpleNamespace(slang=slang)}
        with patch.dict(sys.modules, fake), patch.object(layout, "have_slangc", return_value=False):
            for n in (1, 2, 1):
                folder = self.home / f"v{n}"
                folder.mkdir(exist_ok=True)
                for name in glsl.NAMES:
                    path = folder / (name + ".glsl.json")
                    path.write_text(json.dumps([[0, 51, 1], str(n), "fragment", {}]))
                # The geninclude is fresh while the helper imported by kitty is still cached.
                with patch.object(layout, "SHADERS", str(folder)):
                    self.assertTrue(layout.shader_support())
                focus = dict(shaders=("kittymux-panefocus",), pipeline_dir=str(folder),
                             vars={key: ("float", "0.5") for key in glsl.RGB})
                bar = dict(shaders=(glsl.NAMES[0],), pipeline_dir=str(folder))
                vertex, _, _ = slang.build_custom_shader_pipeline_glsl(dict(groups=[focus, bar], textures=()))
                self.assertEqual(vertex, str(n))
                with self.assertRaises(AssertionError):
                    slang.build_custom_shader_pipeline_glsl(dict(groups=[bar], textures=()))
