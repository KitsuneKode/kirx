"""What can wait until kitty's window is open, so a new window is as quick as plain kitty's.

Two things are slow the first time. kitty asks the shader compiler for its version whenever a custom shader is set (0.2 to 0.8 s
on its main thread, before the first window), and loading pango takes 0.1 to 0.3 s at the sidebar's first draw. So the
geninclude (kittymux_layout.main) holds its shaders back while kitty starts, and the sidebar's first draw is the empty bar. A
moment later a timer draws the sidebar, and a helper process has filled kitty's shader cache and learnt the version, so
switching the shaders on is quick too. Then the timer is gone; a config reload takes the ordinary way.

A process and not a thread: kitty's main loop keeps Python's lock while it waits, so a thread inside kitty hardly runs.

State lives in sys.modules["_kittymux_start_rt"]: the geninclude runs in kitty's own process, before this module is loaded.
"""
from __future__ import annotations

import subprocess
import sys
import types

import kittymux_timers

_RT = sys.modules.setdefault("_kittymux_start_rt", types.SimpleNamespace(shaders=(), helper=None, timer=None, pictures=False))
TICK = 0.05
PATIENCE = 400          # ticks to wait for the helper (20 s); after that kitty builds the shaders itself
HELPER = """
import sys
from kitty.shaders.slang import build_custom_shader_pipeline_glsl, merge_pipelines, parse_pipeline, slangc_version
print(slangc_version(), flush=True)
build_custom_shader_pipeline_glsl(merge_pipelines([parse_pipeline(name) for name in sys.argv[1:]]))
"""


def begin() -> None:
    """Start once; idempotent and cheap."""
    if _RT.timer is not None or (_RT.pictures and not _RT.shaders):
        return
    _RT.ticks = 0
    _RT.timer = kittymux_timers.add(__name__, "_tick", TICK)
    if _RT.timer is None:                                        # no kitty (a test): nothing to be quick for
        _RT.pictures = True
        return
    if _RT.shaders:
        try:
            from kitty.constants import kitty_exe
            _RT.helper = subprocess.Popen([kitty_exe(), "+runpy", HELPER, *_RT.shaders], stdin=subprocess.DEVNULL,
                                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except Exception:
            _RT.helper = None                                    # kitty builds them itself, and says what is wrong


def pictures_ready() -> bool:
    """The sidebar can be drawn as a picture now. False only in the first moments of a kitty."""
    if not _RT.pictures:
        begin()
    return _RT.pictures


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
    _redraw()


def _tick(timer_id) -> None:
    """On kitty's main thread: draw the sidebar, then switch the shaders on, then stop."""
    if timer_id != _RT.timer:
        return
    _RT.ticks = getattr(_RT, "ticks", 0) + 1
    if not _RT.pictures:
        _RT.pictures = True
        _redraw()
        return
    helper = getattr(_RT, "helper", None)
    if helper is not None and helper.poll() is None and _RT.ticks < PATIENCE:
        return
    _RT.timer = None
    names, _RT.shaders = tuple(_RT.shaders), ()
    try:
        if names:
            _shaders_on(names)
    finally:
        from kitty.fast_data_types import remove_timer
        remove_timer(timer_id)
