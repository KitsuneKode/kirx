#!/usr/bin/env bash
set -euo pipefail
case "$1" in
  lint)
    bash tests/test_mux_status.sh
    bash tests/test_socket_lib.sh
    files=()
    for f in bin/* lib/*.sh install.sh tests/*.sh tools/ci-*.sh; do
      if [[ -f $f ]] && head -1 "$f" | grep -qE 'bash|/sh'; then files+=("$f"); fi
    done
    shellcheck -S error "${files[@]}"
    ;;
  rust)
    cargo test --locked --manifest-path native/cards-encode/Cargo.toml
    cargo build --locked --release --manifest-path native/cards-encode/Cargo.toml
    PYTHONPATH=python python3 -c 'import kittymux_barpx, kittymux_cards; assert kittymux_cards.available()'
    cargo test --locked --manifest-path native/rex-attach/Cargo.toml
    cargo build --locked --release --manifest-path native/rex-attach/Cargo.toml
    KIRX_REX_ATTACH=python python3 tests/conformance_rexattach.py
    KIRX_REX_ATTACH=native python3 tests/conformance_rexattach.py
    ;;
  *) exit 2 ;;
esac
