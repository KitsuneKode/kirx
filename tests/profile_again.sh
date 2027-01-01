#!/usr/bin/env bash
# How long the 1st to the 10th opening of search takes in a row, and what the waiting program costs in memory with one kitty and with three.
#   bash tests/profile_again.sh [OUT]      BENCH_PARTS="times memory" BENCH_ROUNDS=4 BENCH_KITTIES="1 3" KMX_TREE=/other/checkout (before/after)
# A measurement for a person, not a check (that is smoke_again.sh). Same private Xvfb and fixture as profile_open.sh.
set -euo pipefail
cd "$(dirname "$0")/.."
export PROFILE=open_again.py
exec bash tests/profile_open.sh "$@"
