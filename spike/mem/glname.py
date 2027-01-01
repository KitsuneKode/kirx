"""A kitten: which GPU this kitty draws with."""
from kittens.tui.handler import result_handler
def main(args): pass
@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    import ctypes as ct
    gl = ct.CDLL("libGL.so.1"); gl.glGetString.restype = ct.c_char_p
    return (gl.glGetString(0x1F01) or b"?").decode()
