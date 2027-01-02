#!/usr/bin/env bash
# Private 0.51.1 kitties. The paired control must breach BOTH budgets.
set -euo pipefail
cd "$(dirname "$0")/.."
cargo build -q --locked --release --manifest-path native/Cargo.toml -p kirx-paint
python3 tests/bench_rest.py budget 1 20 6 plain= lean=.
python3 tests/bench_rest.py control 1 6 0 plain= lean=.
echo 'PASS: idle and after-use wake-ups and private memory stayed within budget'
