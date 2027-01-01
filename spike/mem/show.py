"""show.py FILE.json [BASE.json]: processes, CPU at rest, and kitty's memory by what it is mapped for (against BASE)."""
import json, re, sys
def kind(name):
    n = name.rsplit("/", 1)[-1]
    if name in ("[heap]", "[anon]", "[stack]"): return name
    for k, pat in (("GPU buffers (i915/dmabuf/memfd)", r"^/dev/dri|anon_inode:i915|dmabuf|renderD|/memfd|^/SYSV|/dev/shm|card\d"), ("Mesa + LLVM", r"gallium|libLLVM|libGLX|libEGL|libgbm|libdrm|libglapi|vgl|dlfaker|intel|SPIRV|libGL"),
                   ("cairo pango gi rsvg", r"cairo|pango|gobject|girepo|libgio|_gi\.|rsvg|pixman|fribidi|datrie|libthai|libffi|typelib|gdk|gmodule|dav1d|libxml2|/gi/"), ("kirX libraries", r"cards_encode|kirx_paint"),
                   ("fonts", r"\.(ttf|otf|ttc|pcf|pfb)"), ("fontconfig cache", r"fontconfig|\.cache-"), ("Python", r"python3|libpython|\.cpython"), ("kitty", r"kitty"), ("locale/ICU", r"icu|locale")):
        if re.search(pat, name): return k
    return "other libraries"
def by_kind(p):
    out = {}
    for name, r in p["maps"].items():
        d = out.setdefault(kind(name), [0, 0, 0])
        d[0] += r.get("Private_Dirty", 0) + r.get("Swap", 0); d[1] += r.get("Pss", 0) + r.get("SwapPss", 0); d[2] += r.get("Rss", 0)
    return out
def main():
    d = json.load(open(sys.argv[1])); base = json.load(open(sys.argv[2])) if len(sys.argv) > 2 else None
    print(d["arm"], d["tabs"], "tabs", d["instances"], "kitties", d["renderer"], "tripwire same:", d["tripwire"]["same"], "errors:", d["errors"][-300:] or "none")
    for phase in ("idle", "opened"):
        if phase not in d: continue
        print(phase)
        for p in d[phase]["procs"]:
            t = p["total"]; print(f"  {'*' if p['root'] else ' '} PSS {(t['Pss']+t['SwapPss'])/1024:6.1f}  private dirty {(t['Private_Dirty']+t['Swap'])/1024:6.1f}  RSS {t['Rss']/1024:6.1f}  {p['cmd'][:110]}")
    b = by_kind(next(p for p in base["idle"]["procs"] if p["root"])) if base else {}
    print("kitty at idle by kind (MB: private dirty, PSS, RSS)" + ("   and the difference from the base" if base else ""))
    k = by_kind(next(p for p in d["idle"]["procs"] if p["root"]))
    for n in sorted(k, key=lambda n: -k[n][0]): print(f"  {n:34}" + "".join(f"{v/1024:8.1f}" for v in k[n]) + ("   " + "".join(f"{(v-w)/1024:+8.1f}" for v, w in zip(k[n], b.get(n, [0, 0, 0]))) if base else ""))
    for c in d["cpu"]: print("  cpu", c)
if __name__ == "__main__": main()
