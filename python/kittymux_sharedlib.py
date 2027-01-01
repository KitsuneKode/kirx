"""Load one of kirX's native libraries so that an upgrade reaches a kitty that is already running. No kitty imports."""
import ctypes as ct
import os

_held = globals().get("_held", {})      # file → the descriptor it was loaded through; a module reload keeps it


def load(path) -> ct.CDLL:
    """The library as it is on disk now. OSError when it is not there or not one for this computer.

    The loader knows a library by its path, so after an upgrade it hands a running kitty the OLD one again. A descriptor that stays
    open is a name nothing else has had; a file that did not change is still mapped only once."""
    st = os.stat(path)
    key = st.st_dev, st.st_ino, st.st_mtime_ns
    if key not in _held:
        _held[key] = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    return ct.CDLL(f"/proc/self/fd/{_held[key]}")
