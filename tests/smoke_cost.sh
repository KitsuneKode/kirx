#!/usr/bin/env bash
# What everyday actions make kitty do, counted in the private kitty of look.sh (no clocks: a busy machine must not decide this).
#   1. an agent in another tab takes 20 steps: the project order does not show them, so they draw no picture
#   2. control: a tab whose title changes is drawn again, so the count can see a picture
#   3. one sidebar toggle with four panes publishes tabs.json about once, not once for every pane
#   4. going from pane to pane never lists every process of the machine (kitty opens a file for each)
#   bash tests/smoke_cost.sh [OUT]      Needs kitty 0.51.1 and what look.sh needs, gcc, cargo; else SKIP.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $(kitty --version 2>/dev/null) != *"kitty 0.51.1"* ]]; then echo "SKIP: cards needs kitty 0.51.1"; exit 0; fi
for dep in Xvfb xdotool git import python3 gcc cargo; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
cargo build -q --locked --release --manifest-path native/cards-encode/Cargo.toml
out=${1:-$(mktemp -d)}
mkdir -p "$out"
KMX_COST=1 COST_N=10 COST_ONLY="focus toggle titles-new steps" bash tests/look.sh dark "$out" cards-4 | tee "$out/cost.log"
python3 - "$out/cost.log" <<'PY'
import json
import sys

rows = {r["name"]: r for r in (json.loads(x) for x in open(sys.argv[1]) if x.startswith("{"))}
bad = []


def check(ok, text):
    print("  ok  " if ok else "  FAIL", text)
    bad.extend([] if ok else [text])


steps, titles, toggle = rows["steps"], rows["titles-new"], rows["toggle"]
check(steps["drawn"] <= 4, f"20 steps of an agent drew {steps['drawn']} pictures (its tab opening and closing may draw)")
check(steps.get("read", 0) >= 5, f"the scanner read {steps.get('read', 0)} different steps of that agent at work")
check(titles["drawn"] >= 10, f"control: 50 new titles drew {titles['drawn']} pictures")
check(toggle["drawn"] == toggle["n"], f"{toggle['n']} toggles drew {toggle['drawn']} pictures")
asked, done = toggle["calls"]["layout_changed"][0], toggle["calls"]["_publish_agents"][0] - toggle["calls"]["scan_all"][0]
check(asked >= 4 * toggle["n"] and 1 <= done <= 2 * toggle["n"], f"{asked} pane resizes published {done} times")
focus = rows["focus"]["calls"]
walks = focus.get("process table", [0])[0]
check(focus["history_cwd"][0] >= 5 and walks <= 2, f"{focus['history_cwd'][0]} focused panes were remembered with {walks} reads of the process table")
sys.exit(bool(bad))
PY
echo 'PASS: steps that are not shown draw nothing, and one change is published once, and a focus does not read the process table'
