"""Single compatibility probe for kitty internals used by floating cards, menus, rail padding and hover previews.

Replaces exact version pins so newer kitty releases keep working when the methods, arguments and fields these features use still
have the shape we expect, and fall back together with one plain `kirx doctor` line when they do not.
"""
from __future__ import annotations

import ctypes as ct
import functools
import inspect
import os
import sys

MIN_VERSION = (0, 51, 1)

_GLFW_CALLBACKS = ("CursorPos", "CursorEnter", "MouseButton", "Scroll", "WindowFocus")
_FDT_CALLABLES = (
    "viewport_for_window", "pt_to_px", "set_window_render_data", "set_window_padding",
    "set_window_title_bar_render_data", "update_window_visibility", "redirect_mouse_handling",
    "add_window", "remove_window", "mark_os_window_dirty", "wakeup_main_loop",
    "get_options", "get_boss", "is_modifier_key", "set_options", "os_window_font_size",
    "handle_for_window_id", "get_os_window_size", "remove_timer",
)
_FDT_CONSTANTS = (
    "LEFT_EDGE", "GLFW_PRESS", "GLFW_RELEASE", "GLFW_REPEAT",
    "GLFW_MOUSE_BUTTON_LEFT", "GLFW_MOUSE_BUTTON_RIGHT",
    "GLFW_MOD_SHIFT", "GLFW_MOD_ALT", "GLFW_MOD_CONTROL", "GLFW_MOD_SUPER",
    "GLFW_FKEY_ENTER", "GLFW_FKEY_KP_ENTER", "GLFW_FKEY_ESCAPE",
    "GLFW_FKEY_LEFT", "GLFW_FKEY_RIGHT", "GLFW_FKEY_UP", "GLFW_FKEY_DOWN", "GLFW_FKEY_TAB",
)
_REGION_FIELDS = ("left", "top", "right", "bottom", "width", "height")
_OPTION_FIELDS = ("tab_title_max_length", "tab_bar_edge", "tab_bar_style", "tab_separator", "tab_bar_min_tabs")


def _unwrap(fn):
    for _ in range(8):
        if not getattr(fn, "_kittymux_wrapped", False):
            return fn
        inner = getattr(fn, "_kittymux_original", None)
        if inner is None:
            return fn
        fn = inner
    return fn


def accepts(owner, attr: str, *args, **kwargs) -> bool:
    """True when `owner.attr` exists, is callable, and binds `*args, **kwargs` (or is a C builtin without signature metadata)."""
    fn = getattr(owner, attr, None)
    if not callable(fn):
        return False
    fn = _unwrap(fn)
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return True
    try:
        sig.bind(*args, **kwargs)
    except TypeError:
        return False
    return True


def _load_glfw(path: str):
    """Return the already-loaded GLFW backend library in a running kitty, or open it when probed from `kitty +runpy`."""
    try:
        return ct.PyDLL(path, mode=os.RTLD_NOLOAD)
    except OSError:
        return ct.CDLL(path)


def _check_glfw(constants) -> str:
    if not sys.platform.startswith("linux"):
        return ""
    try:
        backends = ("wayland" if constants.is_wayland() else "x11",)
    except AttributeError:
        backends = tuple(b for b in ("x11", "wayland") if os.path.isfile(constants.glfw_path(b)))
        if not backends:
            return "kitty GLFW backend library missing"
    for backend in backends:
        try:
            lib = _load_glfw(constants.glfw_path(backend))
        except OSError:
            return f"kitty GLFW {backend} library unavailable"
        for name in _GLFW_CALLBACKS:
            sym = f"glfwSet{name}Callback"
            if not hasattr(lib, sym):
                return f"kitty GLFW {backend} missing {sym}"
    return ""


def check() -> tuple[bool, str]:
    """Return `(True, "")` if this kitty matches every method, argument shape and field these features use, else `(False, reason)`."""
    try:
        from kitty import boss, constants, fast_data_types as fdt, tab_bar, tabs, types as ktypes, window
        from kitty.options.types import Options
    except Exception as exc:
        return False, f"kitty module unavailable ({exc})"

    raw = getattr(constants, "version", None)
    try:
        ver = tuple(int(x) for x in tuple(raw)[:3])
    except (TypeError, ValueError):
        return False, "kitty version unreadable"
    if len(ver) < 3 or ver < MIN_VERSION:
        found = ".".join(map(str, ver)) if ver else "unknown"
        return False, f"kitty {found} is older than {'.'.join(map(str, MIN_VERSION))}"

    for name in _FDT_CALLABLES:
        if not callable(getattr(fdt, name, None)):
            return False, f"kitty.fast_data_types.{name} missing"
    for name, args in (("redirect_mouse_handling", (True,)), ("wakeup_main_loop", ()),
                       ("get_options", ()), ("get_boss", ()), ("is_modifier_key", (0,))):
        if not accepts(fdt, name, *args):
            return False, f"kitty.fast_data_types.{name} changed"
    for name in _FDT_CONSTANTS:
        if not hasattr(fdt, name):
            return False, f"kitty.fast_data_types.{name} missing"

    region = getattr(fdt, "Region", None)
    if region is None or not all(hasattr(region, f) for f in _REGION_FIELDS):
        return False, "kitty.fast_data_types.Region fields changed"
    screen = getattr(fdt, "Screen", None)
    if screen is None or not callable(getattr(screen, "restore_scrollback", None)) or not all(hasattr(screen, f) for f in ("columns", "lines")):
        return False, "kitty.fast_data_types.Screen fields changed"

    wg = getattr(ktypes, "WindowGeometry", None)
    wg_fields = getattr(wg, "_fields", ())
    if wg_fields[:4] != ("left", "top", "right", "bottom") or not {"spaces", "compensatory"} <= set(wg_fields):
        return False, "kitty.types.WindowGeometry fields changed"
    edges = getattr(ktypes, "Edges", None)
    if getattr(edges, "_fields", ()) != ("left", "top", "right", "bottom"):
        return False, "kitty.types.Edges fields changed"

    dd = getattr(tab_bar, "DrawData", None)
    if "max_tab_title_length" not in getattr(dd, "_fields", ()) or not callable(getattr(dd, "_replace", None)):
        return False, "kitty.tab_bar.DrawData fields changed"
    for field in _OPTION_FIELDS:
        if not hasattr(Options, field):
            return False, f"kitty.options.types.Options.{field} missing"

    Boss, Mappings = getattr(boss, "Boss", None), getattr(boss, "Mappings", None)
    TabManager, Tab = getattr(tabs, "TabManager", None), getattr(tabs, "Tab", None)
    TabBar, Window = getattr(tab_bar, "TabBar", None), getattr(window, "Window", None)
    if Boss is None or not hasattr(Boss, "all_tab_managers"):
        return False, "kitty.boss.Boss.all_tab_managers missing"

    methods = (
        (Boss, "visual_window_select_mouse_handler", (None, None), {}, "kitty.boss.Boss.visual_window_select_mouse_handler"),
        (Boss, "handle_tab_bar_mouse", (None, 1, 0.0, 0.0, 0, 0, 0), {}, "kitty.boss.Boss.handle_tab_bar_mouse"),
        (Boss, "mark_window_for_close", (None, None), {}, "kitty.boss.Boss.mark_window_for_close"),
        (Boss, "confirm", (None, "", lambda ok: None), {"window": None}, "kitty.boss.Boss.confirm"),
        (Boss, "_change_font_size", (None, {}), {}, "kitty.boss.Boss._change_font_size"),
        (Mappings, "dispatch_possible_special_key", (None, None), {}, "kitty.boss.Mappings.dispatch_possible_special_key"),
        (TabManager, "destroy", (None,), {}, "kitty.tabs.TabManager.destroy"),
        (TabManager, "layout_tab_bar", (None,), {}, "kitty.tabs.TabManager.layout_tab_bar"),
        (TabManager, "update_tab_bar_data", (None,), {}, "kitty.tabs.TabManager.update_tab_bar_data"),
        (TabManager, "remove", (None, None), {}, "kitty.tabs.TabManager.remove"),
        (TabManager, "set_active_tab", (None, None), {}, "kitty.tabs.TabManager.set_active_tab"),
        (Tab, "relayout", (None,), {}, "kitty.tabs.Tab.relayout"),
        (Tab, "remove_window", (None, None), {}, "kitty.tabs.Tab.remove_window"),
        (Tab, "new_special_window", (None, None), {"copy_colors_from": None}, "kitty.tabs.Tab.new_special_window"),
        (tabs, "SpecialWindow", (["sleep", "1"],), {"overlay_for": 1, "cwd": "/"}, "kitty.tabs.SpecialWindow"),
        (TabBar, "layout", (None,), {}, "kitty.tab_bar.TabBar.layout"),
        (Window, "set_title", (None, ""), {}, "kitty.window.Window.set_title"),
        (Window, "add_kitten_result_processor", (None, lambda w, d: None), {}, "kitty.window.Window.add_kitten_result_processor"),
        (Window, "set_geometry", (None, None), {}, "kitty.window.Window.set_geometry"),
        (Window, "set_visible_in_layout", (None, True), {}, "kitty.window.Window.set_visible_in_layout"),
        (Window, "write_to_child", (None, ""), {}, "kitty.window.Window.write_to_child"),
        (Window, "set_user_var", (None, "k", "v"), {}, "kitty.window.Window.set_user_var"),
        (constants, "is_wayland", (), {}, "kitty.constants.is_wayland"),
        (constants, "glfw_path", ("x11",), {}, "kitty.constants.glfw_path"),
    )
    for owner, attr, args, kwargs, label in methods:
        if owner is None or not accepts(owner, attr, *args, **kwargs):
            return False, f"{label} missing or changed"
    if Window is None or not callable(getattr(Window, "__init__", None)):
        return False, "kitty.window.Window.__init__ missing"

    glfw_err = _check_glfw(constants)
    if glfw_err:
        return False, glfw_err
    return True, ""


@functools.lru_cache(maxsize=1)
def supported() -> bool:
    """Asked once per load: a running kitty does not change, and `check` takes about a millisecond, too much for every layout of the bar."""
    return check()[0]
