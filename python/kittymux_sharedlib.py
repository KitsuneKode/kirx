"""Keep a distinct loader path for each build, even across kitty reloads."""
import ctypes as ct
import os
import struct
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "native/target/release/libkirx_paint.so"
# The loader remembers paths, so keep successful descriptors open. One more only when a new build is installed under a running kitty:
# a handful in its life, and what the old one made still needs it, so there is no limit here.
_held = globals().get("_held", {})


def load(path) -> ct.CDLL:
    """Validate the same open file we map. A truncated ELF can SIGBUS inside dlopen."""
    with open(path, "rb") as f:
        st = os.fstat(f.fileno())
        key = st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size
        if key in _held:
            return _held[key][1]
        header = f.read(64)
        if len(header) < 64:
            raise OSError("short ELF header")
        with open("/proc/self/exe", "rb") as exe:
            host = exe.read(20)
        if header[:7] != b"\x7fELF\x02\x01\x01" or header[4:6] != host[4:6] or header[18:20] != host[18:20]:
            raise OSError("wrong ELF architecture")
        # Our stripped libraries still have a section table, after the loadable segments.
        kind, ph, sh, ehsize, psize, pn, ssize, sn = struct.unpack_from("<H14xQQ4x5H", header, 16)
        if (kind, ehsize, psize, ssize) != (3, 64, 56, 64) or not ph or not pn or not sh or not sn:
            raise OSError("invalid ELF library header")
        if max(ph + pn * psize, sh + sn * ssize) > st.st_size:
            raise OSError("short ELF library")
        fd = os.dup(f.fileno())
        try:
            lib = ct.CDLL(f"/proc/self/fd/{fd}")
        except OSError:
            os.close(fd)
            raise
        _held[key] = fd, lib
        return lib


def encode_png(encode, src, width, height):
    # A card or atlas is usually tens of KiB. Don't zero an entire uncompressed second
    # surface for the encoded result. Keep the original bound for dense images.
    limit = min(32_000_000, 4 * width * height + height + 4096)
    for cap in (min(256 << 10, limit), limit):
        buf = ct.create_string_buffer(cap)
        size = encode(src, width, height, buf, cap)
        if 0 < size <= cap:
            return buf[:size]
        if cap == limit:
            break
    raise ValueError("PNG rejected")
