#!/usr/bin/env bash
# look.sh supplies the isolated display, state, sockets and other-kitty tripwire.
set -euo pipefail
cd "$(dirname "$0")/.."
cargo build --locked --release --manifest-path native/cards-encode/Cargo.toml
case "$(kitty --version)" in
  "kitty 0.49.1 "*|"kitty 0.51.1 "*) export KMX_TOP_CHECK=1 ;;
  *) export KMX_TOP_TEXT=1 ;;
esac
bash tests/look.sh "${THEME:-dark}" "${1:-$(mktemp -d)}" top
