#!/usr/bin/env bash
# look.sh starts kitty with env -i, an empty HOME, private Xvfb, runtime and Rex endpoint.
set -euo pipefail
cd "$(dirname "$0")/.."
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
KMX_REAL_APPS="${1:-tools}" bash tests/look.sh dark "$out" empty
