#!/usr/bin/env bash
# curl --proto '=https' --proto-redir '=https' -fsSL https://raw.githubusercontent.com/KitsuneKode/kirx/main/get-kirx.sh | bash
set -euo pipefail
umask 077
# These paths also appear in unquoted kitty map and geninclude directives.
for path in "$HOME" "${KITTY_CONFIG_DIRECTORY:-}" "${XDG_CONFIG_HOME:-}" "${XDG_DATA_HOME:-}" \
            "${XDG_BIN_HOME:-}" "${XDG_STATE_HOME:-}" "${KITTYMUX_STATE:-}" ; do
    if [[ -n $path && ! $path =~ ^/[[:alnum:]_./+@-]*$ ]]; then
        echo 'Unsupported path. Use an absolute path without spaces or shell characters.' >&2
        exit 1
    fi
done
base=${KIRX_RELEASE_URL:-https://github.com/KitsuneKode/kirx/releases/latest/download}
data=${XDG_DATA_HOME:-$HOME/.local/share}/kirx
arch=$(uname -m)
case "$arch" in x86_64|aarch64) ;; *) echo "Unsupported architecture $arch" >&2; exit 1 ;; esac
[[ $(uname -s) == Linux ]] || exit 1
mkdir -p "$data"
# A dead downloader cannot run its EXIT trap. Leave concurrent installs alone.
for abandoned in "$data"/.install.*; do
    [[ -d $abandoned && ! -L $abandoned && -O $abandoned && -f $abandoned/.kirx-download ]] || continue
    if [[ ${abandoned##*/} =~ ^\.install\.([0-9]+)\.[[:alnum:]]{8}$ && ! -d /proc/${BASH_REMATCH[1]} ]]; then
        rm -rf -- "$abandoned"
    fi
done
stage=$(mktemp -d "$data/.install.$$.XXXXXXXX")
touch "$stage/.kirx-download"
trap 'rm -rf -- "$stage"' EXIT
cd "$stage"
file=kirx-linux-$arch.tar.gz
for asset in SHA256SUMS "$file"; do
    curl --proto '=https' --proto-redir '=https' -fsSL --connect-timeout 10 --max-time 120 "$base/$asset" -o "$asset"
done
while read -r hash name; do
    if [[ $name == "$file" && $hash =~ ^[[:xdigit:]]{64}$ ]]; then
        printf '%s  %s\n' "$hash" "$file" >> expected
    fi
done < SHA256SUMS
sha256sum -c expected
if ! command -v gh >/dev/null; then
    echo "GitHub CLI unavailable. Checked the download checksum only." >&2
elif ! gh attestation verify --help >/dev/null 2>&1; then
    echo "This GitHub CLI lacks attestation support. Checked the download checksum only." >&2
elif ! gh auth status --hostname github.com >/dev/null 2>&1; then
    echo "GitHub CLI is not signed in to github.com. Checked the download checksum only." >&2
else
    gh attestation verify "$file" --repo KitsuneKode/kirx \
        --signer-workflow KitsuneKode/kirx/.github/workflows/release.yml
fi
# Bootstrap runs before Python is installed. Accept only the release builder's
# plain relative names, regular files and directories. Never extract a link.
unset TAR_OPTIONS
LC_ALL=C tar --numeric-owner --absolute-names --quoting-style=escape -tzvf "$file" > members
while read -r mode _owner _size _date _time member; do
    if [[ ! $mode =~ ^[-d] || ! $member =~ ^\./[-a-zA-Z0-9_./]*$ || /$member/ == */../* ]]; then
        echo 'Unsafe archive member. Installation stopped.' >&2
        exit 1
    fi
done < members
mkdir unpack
tar --no-same-owner --no-same-permissions -xzf "$file" -C unpack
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
version=$(kitty --version)
if [[ ! $version =~ ^kitty\ ([0-9]+)\.([0-9]+) ]] || (( BASH_REMATCH[1] == 0 && BASH_REMATCH[2] < 48 )); then
    echo "kirX needs kitty 0.48 or newer. Check which kitty is first on PATH." >&2
    exit 1
fi
python3 -I unpack/packaging/switch.py "$data" "$stage/unpack"
"$data/current/bin/kirx" doctor
