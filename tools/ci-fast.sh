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
    cargo test --locked --manifest-path native/Cargo.toml
    python3 tools/licences.py --check
    cargo build --locked --release --manifest-path native/Cargo.toml -p cards-encode -p kirx-paint  # the unit jobs take them from the cache
    cargo build --locked --release --manifest-path native/Cargo.toml -p kirx-hooks
    cargo build --locked --release --manifest-path native/Cargo.toml -p kirx-state --example write_fixture
    python3 tests/conformance_hooks.py
    KIRX_NATIVE_HOOKS=python bash tests/test_mux_status.sh
    cargo build --locked --release --manifest-path native/rex-attach/Cargo.toml
    KIRX_REX_ATTACH=python python3 tests/conformance_rexattach.py
    KIRX_REX_ATTACH=native python3 tests/conformance_rexattach.py
    ;;
  *) exit 2 ;;
esac
