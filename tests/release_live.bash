#!/usr/bin/env bash
# Sourced only in the local Xvfb variant. Everything, including the socket, is private.
stop_kitty() {
    if [[ -n ${kpid:-} ]]; then kill "$kpid" 2>/dev/null || :; wait "$kpid" || :; kpid=; fi
    if [[ -n ${xpid:-} ]]; then kill "$xpid" 2>/dev/null || :; wait "$xpid" || :; xpid=; fi
}

start_kitty() {
    trap 'stop_kitty; rm -rf "$HOME"' EXIT
    export KITTYMUX_LEGACY_SOCKET_DIR="$HOME/run" KITTYMUX_REX_ENDPOINT="unix://$HOME/no-rex.sock"
    export SLANGC="$HOME/no-compiler" LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa
    bash tests/xvfb.sh -screen 0 1240x800x24 3>"$HOME/display" >"$HOME/x.log" 2>&1 & xpid=$!
    for _ in {1..100}; do [[ -s $HOME/display ]] && break; sleep .05; done
    DISPLAY=":$(cat "$HOME/display")"
    [[ $DISPLAY =~ ^:[1-8][0-9]{3}$ ]] && kill -0 "$xpid" || return 1
    export DISPLAY
    kitty -o linux_display_server=x11 -o remember_window_size=no -o initial_window_width=1240 \
        -o initial_window_height=800 sleep 300 >"$HOME/kitty.log" 2>&1 & kpid=$!
    sock=$HOME/run/mykitty-$kpid
    for _ in {1..120}; do [[ -S $sock ]] && break; sleep .1; done
    [[ -S $sock ]] || { tail -10 "$HOME/kitty.log"; return 1; }
    control launch --location=vsplit sleep 300 >/dev/null
}

control() { kitty @ --to "unix:$sock" "$@"; }

check_cards() {
    local version=$1
    for _ in {1..30}; do
        if control kitten "$PWD/tests/probe_card_geometry.py" >"$HOME/geometry" 2>/dev/null &&
           python3 -c 'import json,sys; d, = json.load(sys.stdin); assert not d["errors"] and len(d["cards"]) == len(d["cells"]) == 2' <"$HOME/geometry" 2>/dev/null &&
           [[ $(control kitten "$PWD/tests/probe_card_geometry.py" encoder-version) == "$version" ]]; then
            echo "Two live pane cards with $version"
            return
        fi
        sleep .2
    done
    tail -8 "$HOME/kitty.log"
    cat "$HOME/geometry"
    return 1
}

reload_cards() {
    control load-config
    control load-config
    check_cards "$1"
}
