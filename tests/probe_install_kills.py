"""Linux crash sweep. Kill a fresh child after each committed filesystem change."""
import os
from pathlib import Path
import runpy
import shutil
import signal
import sys
import tempfile

from test_install_recovery import ROOT, Recovery


def invoke(case, op, stop=0):
    pid = os.fork()
    if not pid:
        os.environ.clear()
        os.environ.update(case.env)
        os.chdir(case.home)
        count = 0

        def instrument(fn):
            def call(*args, **kw):
                nonlocal count
                result = fn(*args, **kw)
                count += 1
                if count == stop:
                    os.kill(os.getpid(), signal.SIGKILL)
                return result
            return call

        # Include staging, publication and cleanup, even if the operation
        # already committed when we kill the process.
        for name in ("rename", "replace", "unlink", "mkdir", "symlink", "fsync", "chmod", "rmdir"):
            setattr(os, name, instrument(getattr(os, name)))
        if op == "uninstall":
            cmd = [case.data / "current/bin/kittymux", "uninstall", "--yes"]
        else:
            source = case.home / f"stage-{op}"
            if not source.exists():
                source = case.data / f"v1.0.{op}"
            cmd = [ROOT / "packaging/switch.py", case.data, "--rollback" if op == "rollback" else source]
        sys.argv = list(map(str, cmd))
        with open(os.devnull, "w") as sink:
            sys.stdout = sys.stderr = sink
            try:
                runpy.run_path(sys.argv[0], run_name="__main__")
            except SystemExit as exc:
                os._exit(int(bool(exc.code)))
            except BaseException:
                os._exit(2)
        os._exit(0)
    return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])


def sweep(op):
    label = {1: "install", 2: "upgrade"}.get(op, op)
    remove = op == "upgrade-uninstall"
    if remove:
        op = 2
    case = Recovery()
    case.setUp()
    try:
        case.cfg.mkdir(parents=True)
        original = b"font_size 11\n# user's last line"
        case.conf.write_bytes(original)
        for n in {1: (), 2: (1,), "rollback": (1, 2), "uninstall": (1,)}[op]:
            case.tree(n)
            assert invoke(case, n) == 0
        if isinstance(op, int):
            case.tree(op)
        with tempfile.TemporaryDirectory() as tmp:
            save = Path(tmp) / "start"
            shutil.copytree(case.home, save, symlinks=True)
            failures = []
            for i in range(1, 1000):
                shutil.rmtree(case.home)
                shutil.copytree(save, case.home, symlinks=True, copy_function=os.link)
                status = invoke(case, op, i)
                if status == 0:
                    print(f"{label}: {i-1} SIGKILL points, {len(failures)} failures {failures[:4]}", flush=True)
                    return not failures
                assert status == -signal.SIGKILL, (op, i, status)
                try:
                    if op == "uninstall" or remove:
                        assert invoke(case, "uninstall") == 0
                        assert case.conf.read_bytes() == original
                        assert not (case.cfg / ".kirx-install.json").exists()
                        assert not any(case.cfg.glob("*.py"))
                        assert not os.path.lexists(case.bin / "kirx")
                        assert invoke(case, 1) == 0
                        assert case.conf.read_bytes().count(b"# BEGIN kirX") == 1
                    else:
                        if op != "rollback" or os.readlink(case.data / "current") != "v1.0.1":
                            assert invoke(case, op) == 0
                        wanted = 1 if op == "rollback" else op
                        assert os.readlink(case.data / "current") == f"v1.0.{wanted}"
                        assert f"# version {wanted}" in (case.cfg / "kittymux-keys.conf").read_text()
                        assert case.font.read_text() == f"font {wanted}"
                        assert (case.bin / "kirx").is_file()
                        assert case.conf.read_bytes().startswith(original)
                        assert all(p.exists() for p in case.cfg.glob("*") if p.is_symlink())
                        if op == 2 and (case.data / ".install-undo.json").exists():
                            raise AssertionError("unfinished upgrade")
                except (OSError, AssertionError):
                    failures.append(i)
            raise AssertionError("no clean completion")
    finally:
        case.doCleanups()


if __name__ == "__main__":
    sys.exit(not all([sweep(op) for op in (1, 2, "rollback", "uninstall", "upgrade-uninstall")]))
