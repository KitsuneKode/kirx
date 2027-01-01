#!/usr/bin/env bash
set -euo pipefail
base=$1 distro=$2 fixtures=$3
if [[ $distro != local ]]; then
    export TMPDIR=/var/tmp/kirx-t
    mkdir -p "$TMPDIR"
fi
export HOME
HOME=$(mktemp -d)
trap 'rm -rf "$HOME"' EXIT
unset KITTY_CONFIG_DIRECTORY KITTY_LISTEN_ON KITTY_PID KITTY_WINDOW_ID KITTYMUX_STATE XDG_CONFIG_HOME XDG_DATA_HOME XDG_BIN_HOME XDG_STATE_HOME
export PATH="$HOME/.local/bin:$PATH" KITTYMUX_SOCKET_DIRS=$HOME/run XDG_RUNTIME_DIR=$HOME/run REX_AUTOSTART=0
mkdir -m700 "$HOME/run"
case $distro in
    arch) packages() { pacman -Qq; }; pacman -Sy --noconfirm --needed curl tar gzip ;;
    ubuntu) packages() { dpkg-query -W -f='${Package}\n'; }; export DEBIAN_FRONTEND=noninteractive
        apt-get update -qq; apt-get install --no-install-recommends -qy curl ca-certificates ;;
    fedora) packages() { rpm -qa --qf '%{NAME}\n'; }; dnf -qy install tar gzip ;;
    local) packages() { :; } ;;
esac
packages | sort > "$HOME/before"
export KIRX_RELEASE_URL=$base/v1.0.0
data=$HOME/.local/share/kirx
conf=$HOME/.config/kitty/kitty.conf
start=$(date +%s%N)
bash "$fixtures/get-kirx.sh" < <(printf 'y\ny\ny\n')
end=$(date +%s%N)
packages | sort > "$HOME/after"
echo "$distro first install $(((end-start)/1000000)) ms, added $(comm -13 "$HOME/before" "$HOME/after" | wc -l) packages"
comm -13 "$HOME/before" "$HOME/after" | paste -sd ' ' -
test "$(readlink "$data/current")" = v1.0.0
test "$(kirx --version)" = 1.0.0
test "$("$data/current/native/target/release/kirx-status" --kirx-abi)" = status-1
grep -q 'allow_remote_control socket-only' "$conf"
load=$(kitty +runpy 'from kitty.config import load_config; import os; bad=[]; load_config(os.path.expanduser("~/.config/kitty/kitty.conf"), accumulate_bad_lines=bad); assert not bad, bad' 2>&1) || { echo "$load"; exit 1; }
if [[ $load == *"unknown config key"* ]]; then echo "$load"; exit 1; fi
stamp=$(stat -c '%i %y' "$conf" "$data/current")
bash "$fixtures/get-kirx.sh" </dev/null
test "$stamp" = "$(stat -c '%i %y' "$conf" "$data/current")"
for kind in bad short; do
    if KIRX_RELEASE_URL=$base/$kind bash "$fixtures/get-kirx.sh"; then echo "accepted $kind"; exit 1; fi
    test "$(readlink "$data/current")" = v1.0.0
    test "$(kirx --version)" = 1.0.0
done
if XDG_DATA_HOME=/sys/kirx-unwritable bash "$fixtures/get-kirx.sh"; then exit 1; fi
KIRX_RELEASE_URL=$base/v1.0.1 kirx upgrade
test "$(readlink "$data/current")" = v1.0.1
test "$(kirx --version)" = 1.0.1
kirx upgrade --rollback
test "$(readlink "$data/current")" = v1.0.0
test "$(kirx --version)" = 1.0.0
timeout 4 kirx doctor | grep '^Next:'
kirx uninstall --yes
test ! -e "$conf"
test ! -L "$HOME/.local/bin/kirx"
echo "PASS $distro"
