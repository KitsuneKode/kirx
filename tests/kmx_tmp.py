"""Temp dirs made while the tests run are removed when the run ends.

A test that calls `tempfile.mkdtemp()` and forgets the directory used to leave it in /tmp for good: one
full run left about 680, and a few weeks of runs filled /tmp's inode table. Importing this module makes
every `mkdtemp` in the process register its own removal at exit (`TemporaryDirectory` goes through
`mkdtemp`, so it is covered too; removing what it already removed is a no-op)."""
import atexit
import shutil
import tempfile

if not getattr(tempfile.mkdtemp, "_kmx_owned", False):
    _real_mkdtemp = tempfile.mkdtemp

    def _mkdtemp(*args, **kwargs):
        path = _real_mkdtemp(*args, **kwargs)
        atexit.register(shutil.rmtree, path, True)
        return path

    _mkdtemp._kmx_owned = True
    tempfile.mkdtemp = _mkdtemp
