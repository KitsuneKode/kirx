"""A kitten: what glibc's heap holds and what it would give back; then give it back (only in the private test kitty)."""
from kittens.tui.handler import result_handler
def main(args): pass
@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    import ctypes as ct, gc, json, sys
    class M(ct.Structure): _fields_ = [(n, ct.c_size_t) for n in ("arena", "ordblks", "smblks", "hblks", "hblkhd", "usmblks", "fsmblks", "uordblks", "fordblks", "keepcost")]
    libc = ct.CDLL(None); libc.mallinfo2.restype = M
    pd = lambda: sum(int(l.split()[1]) for l in open("/proc/self/smaps_rollup") if l.startswith(("Private_Dirty", "SwapPss")))
    show = lambda m: {n: getattr(m, n) >> 10 for n in ("arena", "hblkhd", "uordblks", "fordblks")}
    a, p0 = show(libc.mallinfo2()), pd(); n = gc.collect(); p1 = pd()
    out = {"heap_kB": a, "kB_before": p0, "collected": n, "kB_after_gc": p1}
    if "trim" in args: libc.malloc_trim(0); out |= {"kB_after_trim": pd()}
    mods = [m for m in sys.modules if m.startswith("kittymux")]
    out |= {"kirx_modules": len(mods), "modules": len(sys.modules), "gi": "gi" in sys.modules, "cairo": "cairo" in sys.modules, "rust": "kittymux_paintrs" in sys.modules}
    big = {id(o): len(o) for x in gc.get_objects() for o in gc.get_referents(x) if type(o) in (bytes, bytearray) and len(o) > 4096}
    out |= {"large_bytes_objects": len(big), "large_bytes_kB": sum(big.values()) >> 10, "largest_kB": [v >> 10 for v in sorted(big.values())[-6:]]}
    rs = getattr(sys.modules.get("cairo"), "ImageSurface", None)
    if rs: ss = {id(o): o for x in gc.get_objects() for o in [x, *gc.get_referents(x)] if isinstance(o, rs)}.values(); out |= {"surfaces": len(ss), "surfaces_kB": sum(o.get_stride() * o.get_height() for o in ss) >> 10}
    return json.dumps(out)
