"""table.py DIR...: one markdown row per cell: kitty itself, then its children. MB, private dirty / PSS / RSS; several kitties are summed."""
import glob, json, sys
def sums(m):
    out = []
    for root in (True, False):
        ps = [p["total"] for p in m["procs"] if p["root"] is root]
        out.append([sum(p[a] + p.get(b, 0) for p in ps) / 1024 for a, b in (("Private_Dirty", "Swap"), ("Pss", "SwapPss"), ("Rss", "-"))])
    return out
print("| run | arm | tabs × kitties | moment | kitty private / PSS / RSS | children private / PSS / RSS | all private | GPU buffers | CPU ms/s | wakes/s |\n|---|---|---|---|---|---|---:|---:|---:|---:|")
for d in sys.argv[1:]:
    for f in sorted(glob.glob(d + "/*.json")):
        j = json.load(open(f))
        for ph in ("idle", "trimmed", "opened"):
            if ph not in j: continue
            k, c = sums(j[ph]); g = sum(p.get("gpu", {}).get("drm-resident-system0", 0) for p in j[ph]["procs"]) / 1024; n = lambda v: " / ".join(f"{x:.1f}" for x in v)
            cpu = [x for x in j["cpu"] if x["cmd"].startswith("kitty ")]
            print(f"| {d.rstrip('/').split('/')[-1]} | {j['arm']} | {j['tabs']} × {j['instances']} | {ph}{' (missed %d of 50)' % j[ph]['missed'] if j[ph].get('missed') else ''} | {n(k)} | {n(c)} | {k[0] + c[0]:.1f} | {g:.0f} | {sum(x['cpu_ms_per_s'] for x in cpu):.1f} | {sum(x['wakeups_per_s'] for x in cpu):.1f} |")
