"""How a new kitty window arrives whole: the sidebar, the pane headers and the outlines in the first frame.

Custom shaders are the slow part. kitty asks the shader compiler for its version whenever one is set (0.2 to 0.8 s on its main
thread, before the first window), and building one takes seconds. Both answers hold until something they depend on changes, so
`remember` writes them down once the shaders are on, and the geninclude (kittymux_layout.hold_shaders) asks `ready`:

- nothing changed: kitty is told the version, its own cache has the shaders, and they are in the config from the start;
- a first start, or an update of kitty, of the compiler or of our shaders: the shaders are held back, the first frame has the
  sidebar, and a helper process fills kitty's cache. A timer then switches them on, and is gone.

A process and not a thread: kitty's main loop keeps Python's lock while it waits, so a thread inside kitty hardly runs.

State lives in sys.modules["_kittymux_start_rt"]: the geninclude runs in kitty's own process, before this module is loaded.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import types

_RT = sys.modules.setdefault("_kittymux_start_rt", types.SimpleNamespace(shaders=(), helper=None, timer=None))
TICK = 0.05
PATIENCE = 400          # ticks to wait for the helper (20 s); after that kitty builds the shaders itself
MEMO = "shaders-ready.json"
HELPER = """
import sys
from kitty.shaders.slang import build_custom_shader_pipeline_glsl, merge_pipelines, parse_pipeline, slangc_version
print(slangc_version(), flush=True)
build_custom_shader_pipeline_glsl(merge_pipelines([parse_pipeline(name) for name in sys.argv[1:]]))
"""


def _stamp(path: str) -> list:
    st = os.stat(path)
    return [os.path.realpath(path), st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def _key(names) -> str:
    """Everything the built shaders depend on, by file stamps: kitty, the compiler, our sources, and kitty's cached result
    (another kitty with other shaders writes the same files). Raises OSError when one of them is missing."""
    from kitty.constants import cache_dir, slangc, str_version
    command = list(slangc())
    built = os.path.join(cache_dir(), "shaders", "c")
    parts = [str_version, command, _stamp(shutil.which(command[0]) or command[0]), list(names)]
    for folder in sorted({os.path.dirname(name) for name in names}):
        parts += [_stamp(entry.path) for entry in sorted(os.scandir(folder), key=lambda e: e.name) if entry.is_file()]
    for name in ("slangc.version", "slangpy.version", "end/inputs.key", "glsl/end.vert.glsl", "glsl/end.frag.glsl", "glsl/end.glsl.json", "lib/ct.key"):
        parts.append(_stamp(os.path.join(built, name)))
    info = os.path.join(built, "end/info.json")
    parts.append(_stamp(info) if os.path.exists(info) else None)     # kitty 0.49 writes none
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def supported() -> bool:
    """Whether this kitty exposes the shader pipeline helpers our warm-start helper needs."""
    try:
        from kitty.shaders import slang
        import kittymux_kitty
        loader = getattr(slang, "load_shader_programs", None)
        ver = getattr(slang, "slangc_version", None)
        return (kittymux_kitty.accepts(slang, "build_custom_shader_pipeline_glsl", None)
                and kittymux_kitty.accepts(slang, "merge_pipelines", [])
                and kittymux_kitty.accepts(slang, "parse_pipeline", "")
                and kittymux_kitty.accepts(slang, "slangc_version")
                and ver is not None and kittymux_kitty.accepts(ver, "set_override", "")
                and loader is not None and kittymux_kitty.accepts(loader, "recompile_if_needed")
                and hasattr(loader, "custom_shader_errors"))
    except Exception:
        return False


def ready(names, sdir: str) -> bool:
    """Can kitty switch these shaders on without waiting for anything? If so it is also told the compiler's version."""
    if not supported():
        return False
    try:
        with open(os.path.join(sdir, MEMO), encoding="utf-8") as f:
            text = f.read(4097)
        if len(text) > 4096:                                     # ours is 200 bytes: this one is damaged
            return False
        memo = json.loads(text)
        version = memo["version"]
        if not isinstance(version, str) or not version or memo["key"] != _key(names):
            return False
        from kitty.shaders import slang
        slang.slangc_version.set_override(version)
        return True
    except Exception:                                            # no note, a damaged one, a file gone: the careful way
        return False


def remember(names, sdir: str) -> None:
    """The shaders are on and kitty had nothing to say about them: note what they were built from."""
    if not supported():
        return
    try:
        from kitty.shaders import slang
        if slang.load_shader_programs.custom_shader_errors:
            return
        path = os.path.join(sdir, MEMO)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"key": _key(names), "version": slang.slangc_version()}, f)
        os.replace(tmp, path)
    except Exception:
        pass                                                     # the next start builds the note again


def begin() -> None:
    """Start the helper for shaders that were held back. Once; idempotent and cheap."""
    if vars(_RT).pop("cached", False):
        first_frame()
    if _RT.timer is not None or not _RT.shaders or not supported():
        return
    import kittymux_timers                                       # not at the top: the geninclude needs none of this
    _RT.ticks = 0
    _RT.timer = kittymux_timers.add(__name__, "_tick", TICK)
    if _RT.timer is None:                                        # no kitty (a test)
        return
    try:
        from kitty.constants import kitty_exe
        _RT.helper = subprocess.Popen([kitty_exe(), "+runpy", HELPER, *_RT.shaders], stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    except Exception:
        _RT.helper = None                                        # kitty builds them itself, and says what is wrong


def _redraw() -> None:
    import kittymux_scan
    from kitty.fast_data_types import get_boss
    for tm in list(get_boss().os_window_map.values()):
        kittymux_scan.refresh_bar(tm)


def _shaders_on(names) -> None:
    from kitty.fast_data_types import get_options
    from kitty.shaders import slang
    helper, _RT.helper = getattr(_RT, "helper", None), None
    if helper is not None:
        code = helper.poll()
        if code == 0 and helper.stdout is not None:
            version = helper.stdout.readline().strip()
            if version:
                slang.slangc_version.set_override(version)           # what kitty would run the compiler for
        if helper.stdout is not None:
            try:
                helper.stdout.close()
            except Exception:
                pass
        if code is None:
            try:
                helper.terminate()
            except Exception:
                pass
            try:
                import kittymux_scan
                kittymux_scan.track_child(helper)
            except Exception:
                pass
    get_options().custom_shaders = names
    slang.load_shader_programs.recompile_if_needed()
    import kittymux_layout
    remember(names, kittymux_layout.state_dir())
    _redraw()


def _tick(timer_id) -> None:
    """On kitty's main thread: when the helper is done, switch the shaders on and stop."""
    if timer_id != _RT.timer:
        return
    _RT.ticks = getattr(_RT, "ticks", 0) + 1
    helper = getattr(_RT, "helper", None)
    if helper is not None and helper.poll() is None and _RT.ticks < PATIENCE:
        return
    _RT.timer = None
    names, _RT.shaders = tuple(_RT.shaders), ()
    try:
        if names:
            _shaders_on(names)
            first_frame()
    finally:
        from kitty.fast_data_types import remove_timer
        remove_timer(timer_id)


def first_frame() -> None:
    """Mesa and the initial sidebar/helper setup finish in the first two seconds. Release scratch pages just once at startup."""
    if _RT.shaders or "release" in vars(_RT) or not sys.platform.startswith("linux"):
        return
    import kittymux_timers
    _RT.release = kittymux_timers.add(__name__, "_release", 2.5, False)


def _release(timer_id) -> None:
    """Never trim on a scan or in a worker. Even a worker can stall a key on the allocator lock."""
    if timer_id is None or timer_id != vars(_RT).get("release"):
        return
    _RT.release = None
    import ctypes
    try:
        trim = ctypes.CDLL(None).malloc_trim
        trim.argtypes = [ctypes.c_size_t]
        trim(0)
    except (AttributeError, OSError):
        pass                                    # no glibc
