#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
out=${1:?supply an empty output directory}
mkdir -p "$out"
run=$(mktemp -d /tmp/a2.XXXXXXXX)
trap 'rm -rf "$run"' EXIT
others() {
    for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty-*; do
        if [[ -S "$s" ]]; then
            timeout 3 kitty @ --to "unix:$s" ls | python3 -c 'import sys,json; print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))'
        fi
    done
}
before=$(others)
command -v slangc >/dev/null
cargo build --locked --release --manifest-path native/cards-encode/Cargo.toml
gcc -Wall -Wextra -Werror -O2 -shared -fPIC tests/cards-a2/trace.c -o "$run/trace.so"
gcc -Wall -Wextra -Werror -O2 -shared -fPIC tests/cards-a2/decode.c -o "$run/decode.so" -Wl,--no-as-needed -lpng -ldl
cp tests/cards-a2/cards.* "$run/"
cat > "$run/kitty.conf" <<CONF
allow_remote_control socket-only
confirm_os_window_close 0
enabled_layouts grid
tab_bar_edge left
tab_bar_min_tabs 1
tab_bar_style custom
tab_bar_margin_width 0
tab_bar_margin_height 0 0
tab_title_max_length 32
window_padding_width 36 12 9 12
window_border_width 0
draw_minimal_borders no
active_border_color none
remember_window_size no
initial_window_width 2560
initial_window_height 1440
cursor_blink_interval 0
update_check_interval 0
shell_integration disabled
sync_to_monitor no
CONF
if [[ -z ${A2_CONTROL:-} ]]; then echo "custom_shaders $run/cards.pipeline" >> "$run/kitty.conf"; fi
PYTHONPATH=python python3 -c 'from kittymux_themes import BUILTINS
for k in ("active_tab_background", "inactive_tab_background", "tab_bar_background"): print(k,BUILTINS[0].bg)
for k,v in BUILTINS[0].colors.items(): print(k,v)' >> "$run/kitty.conf"
cat > "$run/tab_bar.py" <<'PY'
def draw_tab(draw_data, screen, tab, before, max_len, index, is_last, extra):
    screen.cursor.bg = 0
    screen.draw(" ")
    return screen.cursor.x
PY
for n in 4 8; do
    echo "new_tab demo-$n"
    echo 'layout grid'
    for ((i=1;i<=n;i++)); do
        printf '%s\n' "launch bash -c 'printf \"\\033[?25l❯  running checks\\n   18 tests passed\\n\"; exec sleep 180'"
    done
done > "$run/session"
env -i PATH="$PATH" HOME="$run" LANG=C.UTF-8 XDG_RUNTIME_DIR="$run" XDG_STATE_HOME="$run" \
    KITTYMUX_STATE="$run" KITTYMUX_SOCKET_DIRS="$run" KITTY_CONFIG_DIRECTORY="$run" KITTY_CACHE_DIRECTORY="$run/cache" \
    LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa REX_AUTOSTART=0 A2_REPS="${A2_REPS:-3}" \
    A2_TRACE="$run/trace" A2_FENCE="${A2_FENCE:-}" xvfb-run -a -s '-screen 0 2560x1440x24 -dpi 96' bash -eu -c '
    LD_PRELOAD="$HOME/decode.so" LD_AUDIT="$HOME/trace.so" kitty --listen-on "unix:$HOME/s" --session "$HOME/session" >"$HOME/log" 2>&1 &
    pid=$!
    trap "kill $pid 2>/dev/null || true" EXIT
    for i in {1..150}; do [[ -S "$HOME/s" ]] && break; sleep .1; done
    sleep 1
    rc() { timeout 30 kitty @ --to "unix:$HOME/s" "$@"; }
    rc kitten "$PWD/tests/cards-a2/bench.py" "$HOME" "$PWD/python" "$PWD/native/cards-encode/target/release/libcards_encode.so"
    for n in 4 8; do
        for i in {1..1000}; do [[ -f "$HOME/shot$n" ]] && break; grep -q Traceback "$HOME/log" && exit 1; sleep .1; done
        sleep .35
        import -window root "$HOME/$n.png"
    done
    while [[ ! -s "$HOME/samples.json" ]]; do kill -0 "$pid"; sleep .1; done
    sleep .5
    wc -l < "$HOME/trace" > "$HOME/idle"
    sleep 3
    wc -l < "$HOME/trace" >> "$HOME/idle"
    rc action quit
    wait "$pid"
    trap - EXIT
' || { tail -40 "$run/log"; exit 1; }
[[ "$(others)" == "$before" ]] || { echo "Other window counts changed"; exit 1; }
cp "$run"/{samples.json,trace,idle,4.png,8.png,log} "$out/"
tail -12 "$run/log"
tail -12 "$run/trace"
python3 tests/cards-a2/report.py "$out"
