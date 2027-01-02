#!/usr/bin/env bash
# Fresh-machine install test, in a throw-away $HOME (your real config is never touched):
#   install.sh → idempotent → kitty accepts the generated config → doctor runs → uninstall leaves no trace.
# kitty is optional: without it only the file-level checks run.
# shellcheck disable=SC2015  # Both conditions must pass in each paired assertion.
set -u

HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in python3 kitty; do
  command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }
done

T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-install.XXXXXX")
trap 'rm -rf "$T"' EXIT
export HOME=$T/home XDG_CONFIG_HOME=$T/home/.config XDG_DATA_HOME=$T/home/.local/share XDG_STATE_HOME=$T/home/.local/state
unset KITTY_CONFIG_DIRECTORY KITTYMUX_STATE KITTY_LISTEN_ON KITTY_PID XDG_BIN_HOME
export KITTYMUX_SOCKET_DIRS=$T
mkdir -p "$HOME"
CONF=$XDG_CONFIG_HOME/kitty
fail() { echo "FAIL: $*"; exit 1; }
ok()   { echo "  ok   $*"; }

mkdir -p "$CONF" && printf 'font_size 12\ninclude preferences.conf\n' > "$CONF/kitty.conf"       # a user who already has a config

printf 'map kitty_mod+f show_scrollback\n' > "$CONF/preferences.conf"
"$HOME_DIR/install.sh" --leader >"$T/install.out" 2>&1 || { cat "$T/install.out"; fail "install.sh failed"; }
[ -L "$CONF/tab_bar.py" ] && [ -L "$CONF/kittymux_state.py" ] && [ -L "$CONF/kittymux_scan.py" ] || fail "helper modules were not linked"
[ -f "$CONF/kittymux-keys.conf" ] && [ -f "$XDG_DATA_HOME/fonts/kittymux-icons.ttf" ] || fail "keys conf / icon font missing"
[ "$(stat -c %a "$XDG_STATE_HOME/kittymux")" = 700 ] || fail "state dir is not 0700"
grep -q '^font_size 12$' "$CONF/kitty.conf" || fail "the user's own kitty.conf line was lost"
ok "fresh install: links, keys, font, 0700 state dir; the existing kitty.conf line is kept"

version=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$HOME_DIR/python/kirx_cli/__init__.py")
[ -n "$version" ] && [ -L "$HOME/.local/bin/kittymux" ] && [ "$("$HOME/.local/bin/kittymux" version)" = "kittymux $version" ] || fail "the kittymux command was not put on PATH"
[ "$("$HOME/.local/bin/kirx" version)" = "kirX $version" ] || fail "the kirx link reported the wrong version"
for cmd in kirx kirx-mcp; do
  [ -L "$HOME/.local/bin/$cmd" ] && [ -x "$HOME/.local/bin/$cmd" ] || fail "$cmd not linked"
done
ok "kirx, kittymux and kirx-mcp linked into ~/.local/bin"
[ -f "$CONF/open-actions.conf" ] && ! grep -q '@KITTYMUX_HOME@' "$CONF/open-actions.conf" \
  && grep -q "$HOME_DIR/bin/mux-open-ref" "$CONF/open-actions.conf" || fail "open-actions.conf was not rendered"
ok "open-actions.conf rendered with this checkout's mux-open-ref"

before=$(cat "$CONF/kitty.conf")
FONT="$XDG_DATA_HOME/fonts/kittymux-icons.ttf"
touch -d "2026-01-01 00:00:00" "$FONT"; font_before=$(stat -c %Y "$FONT")             # pretend it was installed long ago
"$HOME_DIR/install.sh" --leader >/dev/null 2>&1 || fail "second install failed"
[ "$(stat -c %Y "$FONT")" = "$font_before" ] || fail "a re-install rewrote an identical icon font (its newer timestamp hides the mascot in every running kitty)"
ok "re-install leaves an identical icon font untouched (running kitties keep drawing the mascot)"
[ "$before" = "$(cat "$CONF/kitty.conf")" ] || fail "a second install changed kitty.conf (it must be idempotent)"
for key in ctrl+shift+p ctrl+comma ctrl+shift+n ctrl+shift+d; do
    grep "^map " "$CONF/kittymux-keys.conf" | grep -qF " $key " || fail "a second install dropped $key"
done
ok "second install is a no-op for kitty.conf and keeps the optional shortcuts"

# With leader mode, the chords it covers are off in the rendered keys (the owner, 2026-11-13: 70 ctrl+alt chords were
# too many to keep; leader + one letter does those jobs). Without it, every chord stays.
RETIRED="ctrl+alt+shift+b ctrl+alt+shift+bracketleft ctrl+alt+shift+bracketright ctrl+alt+shift+u ctrl+alt+d ctrl+alt+backslash ctrl+alt+space ctrl+alt+r ctrl+alt+h ctrl+alt+j ctrl+alt+k ctrl+alt+l ctrl+alt+o ctrl+alt+v"
live() { grep -E "^map[[:space:]]+$(printf '%s' "$1" | sed 's/[+]/[+]/g')[[:space:]]" "$CONF/kittymux-keys.conf"; }
grep -Eq '^map .*ctrl[+]shift[+]f ' "$CONF/kittymux-keys.conf" && fail "overwrote a personal shortcut"
live ctrl+shift+slash >/dev/null && live ctrl+shift+p >/dev/null || fail "dropped unrelated shortcuts"
ok "a user map keeps both the Find alias and its close binding out of the generated file"
for k in $RETIRED; do live "$k" >/dev/null && fail "with leader mode, $k is still bound"; done
grep -q "^# off with leader mode (leader then " "$CONF/kittymux-keys.conf" || fail "a retired chord does not say which leader key replaces it"
live ctrl+tab >/dev/null && live ctrl+alt+z >/dev/null || fail "a daily chord was dropped with the leader's duplicates"
"$HOME_DIR/install.sh" >/dev/null 2>&1 || fail "install without --leader failed"
live ctrl+alt+r >/dev/null && fail "kittymux upgrade (install.sh without --leader) brought a retired chord back"
ok "with leader mode the 14 chords it covers are off (and stay off on upgrade); each names its leader key"
rm -f "$CONF/kittymux-leader.conf"; "$HOME_DIR/install.sh" >/dev/null 2>&1 || fail "install without leader failed"
for k in $RETIRED; do live "$k" >/dev/null || fail "without leader mode, $k must stay bound"; done
ok "without leader mode every chord stays"
"$HOME_DIR/install.sh" --leader >/dev/null 2>&1 || fail "re-installing leader mode failed"      # kitty.conf includes it: the checks below load it

# kitty must accept the generated config without a single complaint. (`kitty --debug-config` reports
# none of these, so ask kitty's own loader: bad lines are returned, warnings go to stderr.)
check_config() {
  kitty +runpy "
from kitty.config import load_config
bad = []
load_config('$CONF/kitty.conf', accumulate_bad_lines=bad)
print('BAD LINES:', len(bad))
for b in bad: print('  line', b.number, b.line[:70], '|', str(b.exception)[:80])" 2>&1
}
out=$(check_config)
if printf '%s' "$out" | grep -qE "BAD LINES: [1-9]|Could not find included|unknown config key|Traceback"; then
  printf '%s\n' "$out" | head -20
  fail "kitty complains about the generated config"
fi
printf '%s' "$out" | grep -q "BAD LINES: 0" || { printf '%s\n' "$out" | head; fail "could not load the config"; }
ok "kitty's config loader: 0 bad lines, no warnings"

"$HOME_DIR/bin/kittymux" doctor >"$T/doctor.out" 2>&1
grep -q "Traceback" "$T/doctor.out" && { cat "$T/doctor.out"; fail "doctor crashed"; }
ok "doctor runs without crashing"

"$HOME_DIR/bin/kittymux" uninstall >"$T/dry.out" 2>&1
[ -L "$CONF/tab_bar.py" ] || fail "the dry run removed something"
"$HOME/.local/bin/kirx" uninstall --yes --purge >"$T/un.out" 2>&1 || { cat "$T/un.out"; fail "uninstall failed"; }
left=$(grep -c kittymux "$CONF/kitty.conf" || true)
[ "$left" = 0 ] || fail "uninstall left $left kittymux lines in kitty.conf"
for cmd in kittymux kirx kirx-mcp; do
  [ ! -L "$HOME/.local/bin/$cmd" ] || fail "uninstall left the $cmd command behind"
done
[ ! -e "$CONF/tab_bar.py" ] && [ ! -e "$CONF/kittymux_state.py" ] && [ ! -e "$CONF/kittymux-keys.conf" ] \
  && [ ! -e "$XDG_DATA_HOME/fonts/kittymux-icons.ttf" ] && [ ! -e "$XDG_STATE_HOME/kittymux" ] || fail "uninstall left files behind"
grep -q '^font_size 12$' "$CONF/kitty.conf" || fail "uninstall damaged the user's own config"
ls "$CONF"/kitty.conf.bak.kittymux-uninstall-* >/dev/null 2>&1 || fail "no kitty.conf backup from uninstall"
ok "uninstall: dry run touched nothing; --yes --purge removed everything it added and kept the user's lines"
out=$(check_config)
printf '%s' "$out" | grep -q "BAD LINES: 0" && ! printf '%s' "$out" | grep -qE "Could not find included|unknown config key" \
  || { printf '%s\n' "$out" | head; fail "kitty complains after uninstall (a dangling include?)"; }
ok "kitty is happy after uninstall too"
# a user's OWN open-actions.conf is never overwritten and never removed
# shellcheck disable=SC2016  # Literal kitty substitution.
printf 'protocol file\nmime text/*\naction launch --type=overlay less ${FILE_PATH}\n' > "$CONF/open-actions.conf"
"$HOME_DIR/install.sh" >"$T/install2.out" 2>&1 || fail "install over a user's open-actions failed"
grep -q 'mime text/\*' "$CONF/open-actions.conf" && ! grep -q mux-open-ref "$CONF/open-actions.conf" || fail "install overwrote the user's open-actions.conf"
grep -q "open-actions" "$T/install2.out" || fail "install did not tell the user how to add the file:line lines"
"$HOME_DIR/bin/kittymux" uninstall --yes >/dev/null 2>&1
grep -q 'mime text/\*' "$CONF/open-actions.conf" || fail "uninstall deleted the user's open-actions.conf"
ok "a user's own open-actions.conf is kept by install and uninstall"
(
  set -e
  cd "$T"
  ln -s "$HOME_DIR" kirx-git
  pkgdir=$T/pkg
  # shellcheck source=/dev/null
  source "$HOME_DIR/packaging/PKGBUILD"
  package
  "$pkgdir/usr/share/kittymux/bin/kirx" hooks --opencode --install
  grep -Fq "$pkgdir/usr/share/kittymux" "$XDG_CONFIG_HOME/opencode/plugins/kittymux-agent-state.js"
) || fail "the Arch payload could not install the OpenCode plugin"
ok "the staged Arch package installs the OpenCode plugin"
echo "PASS: install → reinstall → config valid → doctor → uninstall, in a fresh \$HOME"
