#!/usr/bin/env bash
set -euo pipefail
base=$1 distro=$2 fixtures=$3
others() { :; }
if [[ $distro == local || $distro == live ]]; then
    # The other kitties of this machine: remember where they are, because below this rig gets a private environment.
    other_socket=${KITTY_LISTEN_ON:-} other_run=${XDG_RUNTIME_DIR:-}
    # shellcheck source=tests/others.sh
    source tests/others.sh
    others_before
    others() { KITTY_LISTEN_ON=$other_socket XDG_RUNTIME_DIR=$other_run others_same; }
fi
if [[ $distro != local && $distro != live ]]; then
    export TMPDIR=/var/tmp/kirx-t
    mkdir -p "$TMPDIR"
fi
export HOME
HOME=$(mktemp -d)
stop_kitty() { :; }                     # release_live.bash starts one
cleanup() { local rc=$?; stop_kitty; others || rc=1; rm -rf "$HOME"; exit "$rc"; }
trap cleanup EXIT
unset KITTY_CONFIG_DIRECTORY KITTY_LISTEN_ON KITTY_PID KITTY_WINDOW_ID KITTYMUX_STATE XDG_CONFIG_HOME XDG_DATA_HOME XDG_BIN_HOME XDG_STATE_HOME
export PATH="$HOME/.local/bin:$PATH" KITTYMUX_SOCKET_DIRS=$HOME/run XDG_RUNTIME_DIR=$HOME/run REX_AUTOSTART=0
mkdir -m700 "$HOME/run"
case $distro in
    arch) packages() { pacman -Qq; }; pacman -Sy --noconfirm --needed curl tar gzip ;;
    ubuntu|ubuntu-old) packages() { dpkg-query -W -f='${Package}\n'; }; export DEBIAN_FRONTEND=noninteractive
        apt-get update -qq; apt-get install --no-install-recommends -qy curl ca-certificates
        if [[ $distro == ubuntu-old ]]; then apt-get install --no-install-recommends -qy kitty; kitty --version; fi ;;
    fedora) packages() { rpm -qa --qf '%{NAME}\n'; }; dnf -qy install tar gzip ;;
    local|live)
        packages() { :; }
        # Test archives have no hosted attestation. Assert the verifier invocation.
        mkdir -p "$HOME/.local/bin"
        cat > "$HOME/.local/bin/gh" <<'SH'
#!/bin/bash
if [[ $1 == auth || ${3:-} == --help ]]; then exit 0; fi
[[ $1 == attestation && $2 == verify && $4 == --repo && $5 == KitsuneKode/kirx &&
    $6 == --signer-workflow && $7 == KitsuneKode/kirx/.github/workflows/release.yml ]] || exit 1
touch "$HOME/verified"
SH
        chmod +x "$HOME/.local/bin/gh"
        ;;

esac
cat /etc/ssl/certs/ca-certificates.crt "$fixtures/cert.pem" > "$HOME/ca.pem" 2>/dev/null ||
    cat /etc/pki/tls/certs/ca-bundle.crt "$fixtures/cert.pem" > "$HOME/ca.pem"
export CURL_CA_BUNDLE=$HOME/ca.pem
packages | sort > "$HOME/before"
export KIRX_RELEASE_URL=$base/v1.0.0
data=$HOME/.local/share/kirx
conf=$HOME/.config/kitty/kitty.conf
start=$(date +%s%N)
bash "$fixtures/get-kirx.sh" < <(printf 'y\ny\ny\n')
end=$(date +%s%N)
# Model a fresh shell after apt's older executable was cached by Bash.
hash -r
if [[ $distro == ubuntu-old ]]; then
    [[ $(command -v kitty) == "$HOME/.local/bin/kitty" ]]
    [[ $(kitty --version) == "kitty 0.51.1 "* ]]
fi
if [[ $distro == local || $distro == live ]]; then test -f "$HOME/verified"; fi
if KIRX_RELEASE_URL=$base/downgrade bash "$fixtures/get-kirx.sh" 2>"$HOME/redirect"; then exit 1; fi
grep -Ei 'protocol .*http.*disabled' "$HOME/redirect"
packages | sort > "$HOME/after"
echo "$distro first install $(((end-start)/1000000)) ms, added $(comm -13 "$HOME/before" "$HOME/after" | wc -l) packages"
comm -13 "$HOME/before" "$HOME/after" | paste -sd ' ' -
test "$(readlink "$data/current")" = v1.0.0
test "$(kirx --version)" = 1.0.0
helpers=$data/current/native/target/release
test -s "$data/current/native/paint/THIRD-PARTY.txt"
KITTYMUX_PAINTER=rust kitty +runpy 'import sys; sys.path.insert(0, sys.argv[1]); import kittymux_paint as p, kittymux_cards as c; assert p.PAINTER == "rust" and c.available()' "$data/current/python"
if [[ -x $helpers/kirx-read ]]; then
    for helper in "$helpers/kirx-read" "$helpers/kirx-status"; do
        "$helper" --kirx-abi "$data/current" | cmp - "$helper.manifest"
    done
else
    test "$("$helpers/kirx-status" --kirx-abi)" = status-3
fi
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
if [[ $distro == live ]]; then
    # shellcheck source=tests/release_live.bash
    source tests/release_live.bash
    start_kitty
    check_cards v1.0.0
fi
KIRX_RELEASE_URL=$base/v1.0.1 kirx upgrade
if [[ $distro == live ]]; then
    check_cards v1.0.0
    reload_cards v1.0.1
fi
test "$(readlink "$data/current")" = v1.0.1
test "$(kirx --version)" = 1.0.1
kirx upgrade --rollback
if [[ $distro == live ]]; then reload_cards v1.0.0; stop_kitty; fi
test "$(readlink "$data/current")" = v1.0.0
test "$(kirx --version)" = 1.0.0
timeout 4 kirx doctor | grep '^Next:'
kirx uninstall --yes
test ! -e "$conf"
test ! -L "$HOME/.local/bin/kirx"
echo "PASS $distro"
