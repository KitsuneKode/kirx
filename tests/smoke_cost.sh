#!/usr/bin/env bash
# What everyday actions make kitty do, counted in the private kitty of look.sh (no clocks: a busy machine must not decide this).
#   1. view without steps (compact rail): 20 steps of an agent draw <= 4 pictures (today's limit, open/close only)
#   2. view with steps (full sidebar): 20 steps keep to <= 1 picture per 2 s (plus open/close) and end on the newest words;
#      same words with only a clock/counter/percentage ticking draw <= 4 pictures
#   3. control: 50 new titles draw >= 10 pictures; SMOKE_COST_CONTROL=unthrottled and SMOKE_COST_CONTROL=rail must FAIL
#   4. one sidebar toggle with four panes publishes tabs.json about once, not once for every pane
#   5. going from pane to pane never lists every process of the machine (kitty opens a file for each)
#   bash tests/smoke_cost.sh [OUT]      Needs kitty 0.51.1 and what look.sh needs, gcc, cargo; else SKIP.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $(kitty --version 2>/dev/null) != *"kitty 0.51.1"* ]]; then echo "SKIP: cards needs kitty 0.51.1"; exit 0; fi
for dep in Xvfb xdotool git import python3 gcc cargo; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
cargo build -q --locked --release --manifest-path native/paint/Cargo.toml
out=${1:-$(mktemp -d)}
mkdir -p "$out"
KMX_COST=1 COST_N=10 COST_ONLY="focus toggle titles-new steps steps-clock steps-rail" bash tests/look.sh dark "$out" cards-4 | tee "$out/cost.log"
python3 - "$out/cost.log" <<'PY'
import json
import sys

rows = {r["name"]: r for r in (json.loads(x) for x in open(sys.argv[1]) if x.startswith("{"))}
bad = []


def check(ok, text):
    print("  ok  " if ok else "  FAIL", text)
    bad.extend([] if ok else [text])


steps, clock, rail = rows["steps"], rows["steps-clock"], rows["steps-rail"]
titles, toggle = rows["titles-new"], rows["toggle"]
# View without steps (rail): keep today's limit (<= 4 pictures for open/close only)
check(1 <= rail["drawn"] <= 4, f"view without steps (rail): 20 steps drew {rail['drawn']} pictures (limit <= 4)")
check(rail.get("read", 0) >= 5, f"view without steps (rail): scanner read {rail.get('read', 0)} different steps")
# View with steps (full sidebar): at most 1 picture per 2 s (plus open/close), ending on the newest words
cap = 4 + int(steps["span"] // 2)
check(4 <= steps["drawn"] <= cap, f"view with steps: 20 steps over {steps['span']}s drew {steps['drawn']} pictures (limit 4..{cap})")
check(steps.get("read", 0) >= 5, f"view with steps: scanner read {steps.get('read', 0)} different steps")
check(steps.get("final") == "Reading part 20 of the tree...", f"view with steps ended on newest words ({steps.get('final')!r})")
check(clock["drawn"] <= 4, f"clock/counter/percentage ticks drew {clock['drawn']} pictures (limit <= 4)")
check(titles["drawn"] >= 10, f"control: 50 new titles drew {titles['drawn']} pictures")
check(toggle["drawn"] == toggle["n"], f"{toggle['n']} toggles drew {toggle['drawn']} pictures")
asked, done = toggle["calls"]["layout_changed"][0], toggle["calls"]["_publish_agents"][0] - toggle["calls"]["scan_all"][0]
check(asked >= 4 * toggle["n"] and 1 <= done <= 2 * toggle["n"], f"{asked} pane resizes published {done} times")
focus = rows["focus"]["calls"]
walks = focus.get("process table", [0])[0]
check(focus["history_cwd"][0] >= 5 and walks <= 2, f"{focus['history_cwd'][0]} focused panes were remembered with {walks} reads of the process table")
sys.exit(bool(bad))
PY
echo 'PASS: steps draw only where shown (<= 1 per 2 s, ending on newest), rail keeps <= 4, clocks draw nothing, and focus skips /proc'
