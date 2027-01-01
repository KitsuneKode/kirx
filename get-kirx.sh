#!/usr/bin/env bash
# curl -fsSL https://raw.githubusercontent.com/KitsuneKode/kirx/main/get-kirx.sh | bash
set -euo pipefail
umask 077
base=${KIRX_RELEASE_URL:-https://github.com/KitsuneKode/kirx/releases/latest/download}
data=${XDG_DATA_HOME:-$HOME/.local/share}/kirx
arch=$(uname -m)
case "$arch" in x86_64|aarch64) ;; *) echo "Unsupported architecture $arch" >&2; exit 1 ;; esac
[[ $(uname -s) == Linux ]] || exit 1
mkdir -p "$data"
stage=$(mktemp -d "$data/.install.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
cd "$stage"
file=kirx-linux-$arch.tar.gz
for asset in SHA256SUMS "$file"; do
    curl -fsSL --connect-timeout 10 --max-time 120 "$base/$asset" -o "$asset"
done
while read -r hash name; do
    if [[ $name == "$file" && $hash =~ ^[[:xdigit:]]{64}$ ]]; then
        printf '%s  %s\n' "$hash" "$file" >> expected
    fi
done < SHA256SUMS
sha256sum -c expected
mkdir unpack
tar --no-same-owner -xzf "$file" -C unpack
# A piped script shares stdin with Bash. Read package consent from the terminal.
if [[ -z ${BASH_SOURCE[0]:-} ]]; then
    if { : </dev/tty; } 2>/dev/null; then
        bash unpack/packaging/deps.sh </dev/tty
    else
        bash unpack/packaging/deps.sh </dev/null
    fi
else
    bash unpack/packaging/deps.sh
fi
bin=${XDG_BIN_HOME:-$HOME/.local/bin}
if [[ :$PATH: != *":$bin:"* ]]; then
    # shellcheck disable=SC2016  # Show the literal shell variable.
    printf 'Add export PATH="%s:$PATH" to your shell profile.\n' "$bin"
fi
export PATH="$bin:$PATH"
python3 -I unpack/packaging/switch.py "$data" "$stage/unpack"
"$data/current/bin/kirx" doctor
