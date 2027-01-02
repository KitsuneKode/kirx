# others.sh, sourced by a rig: the tripwire. A rig must never touch a kitty that is not its own, and the person running it may be
# typing in one. Call `others_before` before starting anything and `others_same` at the very end, whether it passed or not.
_others() {
  local s own=${KITTY_LISTEN_ON:-}              # and the one this runs in, wherever its socket is
  for s in "${own#unix:}" "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty* /tmp/mykitty*; do
    [ -S "$s" ] || continue
    printf '%s=' "$s"
    timeout 5 kitty @ --to "unix:$s" ls 2>/dev/null |
      python3 -c 'import json, sys; print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))' 2>/dev/null || echo gone
  done
}
others_before() { OTHERS_BEFORE=$(_others); }
others_same() {      # a kitty its person opened or closed meanwhile is not ours to judge: only one present both times is compared
  local now line s
  now=$(_others)
  while IFS= read -r line; do
    s=${line%=*}
    if [ -n "$line" ] && [ "${line##*=}" != gone ] && grep -qF "$s=" <<<"$now" && ! grep -qxF -e "$line" -e "$s=gone" <<<"$now"; then
      echo "FAIL: another kitty changed while this rig ran: $line, now $(grep -F "$s=" <<<"$now")"; return 1
    fi
  done <<<"$OTHERS_BEFORE"
}
