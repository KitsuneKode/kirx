# shellcheck shell=bash
# A program kept in Rex outlives the pane it was started in, and its KITTY_ variables name that old pane. Point them at the one that shows
# it now, from the file its viewer writes (python/kittymux_kept.py: refresh, with the reasons).
mux_kept_refresh() {
    local id="${REX_BLOCK##*:}" file name value pid="" viewer="" here=() up=$$ stat
    [[ -n "${KITTY_PID:-}" && -n "${XDG_RUNTIME_DIR:-}" && "$id" =~ ^[0-9A-Za-z-]{1,64}$ ]] || return 0
    file="$XDG_RUNTIME_DIR/kirx/views/$id"
    [[ -f "$file" && ! -L "$file" && -O "$file" ]] || return 0
    while IFS='=' read -r name value; do
        case "$name" in
            PID) pid=$value ;;
            VIEWER) viewer=$value ;;
            KITTY_WINDOW_ID|KITTY_PID|KITTY_LISTEN_ON|KITTY_PUBLIC_KEY) here+=("$name=$value") ;;
        esac
    done < "$file"
    [[ "$viewer" =~ ^[0-9]+$ && -d "/proc/$viewer" ]] || return 0
    if [[ -d "/proc/$KITTY_PID" ]]; then
        # A program of that terminal, also in a session of its own, as some agents start their hooks. Not when that kitty is in between.
        { read -r -d '' stat < "/proc/$$/stat"; } 2>/dev/null || [[ -n "$stat" ]] || return 0
        read -r -a stat <<< "${stat##*) }"
        [[ "${stat[3]}" == "$pid" ]] || while [[ "$up" != "$pid" ]]; do
            (( up > 1 )) && [[ "$up" != "$KITTY_PID" ]] || return 0
            stat=""
            { read -r -d '' stat < "/proc/$up/stat"; } 2>/dev/null || [[ -n "$stat" ]] || return 0
            read -r -a stat <<< "${stat##*) }"
            up=${stat[1]}
        done
    fi
    unset KITTY_WINDOW_ID KITTY_PID KITTY_LISTEN_ON KITTY_PUBLIC_KEY
    (( ! ${#here[@]} )) || export "${here[@]}"      # none: it is shown outside kitty
}
[[ -z "${REX_BLOCK:-}" ]] || mux_kept_refresh
