#!/usr/bin/env bash
# Install from a checkout, an Arch package or a verified release.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -L)
# These paths also appear in unquoted kitty map and geninclude directives.
for path in "$HOME" "${KITTY_CONFIG_DIRECTORY:-}" "${XDG_CONFIG_HOME:-}" "${XDG_DATA_HOME:-}" \
            "${XDG_BIN_HOME:-}" "${XDG_STATE_HOME:-}" "${KITTYMUX_STATE:-}" "$root"; do
    if [[ -n $path && ! $path =~ ^/[[:alnum:]_./+@-]*$ ]]; then
        echo 'Unsupported path. Use an absolute path without spaces or shell characters.' >&2
        exit 1
    fi
done
leader=
for arg in "$@"; do
    case "$arg" in
        --cards|--painter) ;; # retained for older checkout instructions
        --leader) leader=ctrl+space ;;
        --leader=*) leader=${arg#*=}
            [[ $leader =~ ^[A-Za-z0-9+_.,-]+$ ]] || { echo "Invalid leader key" >&2; exit 2; } ;;
        -h|--help) echo 'install.sh [--leader[=KEY]] [--cards] [--painter]'; exit 0 ;;
        *) echo "install.sh: unknown option $arg" >&2; exit 2 ;;
    esac
done
for dep in kitty python3; do
    command -v "$dep" >/dev/null || { echo "Install $dep first." >&2; exit 1; }
done
version=$(kitty --version)
if [[ $version =~ ^kitty\ 0\.([0-9]+) && ${BASH_REMATCH[1]} -lt 48 ]]; then
    echo "kirX needs kitty 0.48 or newer." >&2
    exit 1
fi
if [[ -f $root/native/Cargo.toml ]] && command -v cargo >/dev/null; then
    cargo build --quiet --locked --release --manifest-path "$root/native/Cargo.toml" --target-dir "$root/native/target" ||
        echo "Native build failed. Using shell and Python helpers." >&2
fi
python3 "$root/python/kirx_cli/setup.py" "$root" "$leader"
# shellcheck disable=SC2016  # Show the literal kitty setting.
echo 'For an existing config, check allow_remote_control socket-only and listen_on unix:${XDG_RUNTIME_DIR}/mykitty.'
echo 'To allow and deny agents from the card (optional): kirx hooks --ask --install (Codex: --codex, Devin: --devin). It backs the file up.'
