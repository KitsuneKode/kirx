#!/usr/bin/env python3
"""One round: every arm at the same moment, so all of them share pages with the same neighbours. round.py TABSxINSTANCES,... OUTDIR ARM...
Holds lane 1 twice, under two minutes each: once to start and rest for 60 s, once for the 50 openings."""
import fcntl, os, signal, subprocess as sp, sys, tempfile, time
from pathlib import Path
sizes, out, arms = [c.split("x") for c in sys.argv[1].split(",")], Path(sys.argv[2]), sys.argv[3:]
gate = Path(tempfile.mkdtemp(prefix="gate.", dir="/var/tmp/kirx-t")); out.mkdir(parents=True, exist_ok=True)
slug = lambda a: a.replace(":", "_").replace("=", "-").replace("/", "-").replace(";", "-").replace("~", "-")[:60]
signal.signal(signal.SIGTERM, lambda *a: sys.exit(143)); cells = []
try:
    for i, (a, (tabs, inst)) in enumerate([(a, z) for z in sizes for a in arms]):
        log = open(out / f"{slug(a)}-t{tabs}-i{inst}.log", "w")
        cells.append(sp.Popen([sys.executable, Path(__file__).with_name("cell.py"), a, tabs, inst, out / f"{slug(a)}-t{tabs}-i{inst}.json"], env=os.environ | {"MEM_GATE": str(gate), "MEM_ID": str(i)}, stdout=log, stderr=log))
    for phase in range(1 if os.environ.get("MEM_OPENS") == "0" else 2):
        with open(os.environ.get("MEM_LANE", "/tmp/kirx-rigs.lock"), "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX); t = time.time(); (gate / f"go{phase}").touch()
            while time.time() - t < 118 and not all((gate / f"done{phase}-{i}").exists() or c.poll() is not None for i, c in enumerate(cells)): time.sleep(.1)
            (gate / f"late{phase}").touch() if time.time() - t >= 118 else None
        print(f"{sys.argv[1]} phase {phase}: lane held {time.time() - t:.0f} s", flush=True)
    for c in cells: c.wait(60)
finally:
    for c in cells:
        if c.poll() is None: c.terminate(); c.wait(30)
for tabs, inst in sizes:
    for a in arms: print((out / f"{slug(a)}-t{tabs}-i{inst}.log").read_text().strip()[-600:])
