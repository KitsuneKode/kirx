"""Hold the compositor selection of $DISPLAY, so a kitty on a virtual screen turns its transparency on. Nothing is blended:
a picture then shows the window's own pixels over black. Runs until it is killed."""
import ctypes as ct
import signal

x = ct.CDLL("libX11.so.6")
x.XOpenDisplay.restype = ct.c_void_p
x.XDefaultRootWindow.argtypes = [ct.c_void_p]
x.XDefaultRootWindow.restype = x.XCreateSimpleWindow.restype = x.XInternAtom.restype = x.XGetSelectionOwner.restype = ct.c_ulong
x.XCreateSimpleWindow.argtypes = [ct.c_void_p, ct.c_ulong, ct.c_int, ct.c_int, ct.c_uint, ct.c_uint, ct.c_uint, ct.c_ulong, ct.c_ulong]
x.XInternAtom.argtypes = [ct.c_void_p, ct.c_char_p, ct.c_int]
x.XSetSelectionOwner.argtypes = [ct.c_void_p, ct.c_ulong, ct.c_ulong, ct.c_ulong]
x.XGetSelectionOwner.argtypes = [ct.c_void_p, ct.c_ulong]
x.XSync.argtypes = [ct.c_void_p, ct.c_int]

display = x.XOpenDisplay(None)
if not display:
    raise SystemExit("no display")
window = x.XCreateSimpleWindow(display, x.XDefaultRootWindow(display), 0, 0, 1, 1, 0, 0, 0)
name = x.XInternAtom(display, b"_NET_WM_CM_S0", 0)
x.XSetSelectionOwner(display, name, window, 0)
x.XSync(display, 0)
if x.XGetSelectionOwner(display, name) != window:
    raise SystemExit("the selection was not taken")
print("held", flush=True)
signal.pause()
