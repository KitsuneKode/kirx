"""One helper for all kitties: a parent holds the modules and the painter, each card is a fork of it. kitty +runpy. What a resting parent costs, what one open
card adds, how long until its picture is ready, against N separate warm helpers and a cold process. KIRX_PAINT=rust for the other painter."""
import gc, json, os, sys, time
T0 = time.perf_counter(); ROOT = os.environ["ROOT"]; sys.path[:0] = [ROOT + "/python", ROOT + "/spike/paint"]
def mem(pid="self"):
    d = {}
    for l in open(f"/proc/{pid}/smaps_rollup"):
        k, _, v = l.partition(":")
        if v.strip().endswith("kB"): d[k] = int(v.split()[0])
    return [round((d["Private_Dirty"] + d["Swap"]) / 1024, 1), round((d["Pss"] + d["SwapPss"]) / 1024, 1), round(d["Rss"] / 1024, 1)]
out = {"painter": os.environ.get("KIRX_PAINT", "cairo"), "bare": mem()}
import kittymux_paint as dp, kittymux_cardpx, scene
res = dp.Resources(); scene.card("dark", 1.33, resources=res); out["process_to_first_card_ms"] = round((time.perf_counter() - T0) * 1000, 1); out["warm_helper"] = mem()
gc.collect(); gc.freeze(); kids = []; r, w = os.pipe(); ms = []
for i in range(3):
    t = time.perf_counter(); pid = os.fork()
    if not pid: scene.card("dark", 1.33, "new" if i else "", resources=res); os.write(w, b"x"); time.sleep(30); os._exit(0)
    os.read(r, 1); ms.append(round((time.perf_counter() - t) * 1000, 1)); kids.append(pid)
out |= {"fork_to_card_ms": ms, "open_cards [private dirty, PSS, RSS]": [mem(k) for k in kids], "parent_with_3_open": mem()}
for k in kids: os.kill(k, 9); os.waitpid(k, 0)
time.sleep(.2); out["parent_after"] = mem(); print(json.dumps(out)); sys.stdout.flush(); os._exit(0)
