#!/bin/sh
# Runs on the other computer: unpack.sh BUNDLE NAME. A project packed by kirX (python/kittymux_pack.py) becomes the new folder ~/NAME, or
# ~/NAME-2 when that exists. Never into a folder that is there. It is built in a hidden folder and renamed when it is complete and checked.
# The last line is the folder. Exit 2: wrong arguments, 3: git missing or too old, 4: this computer cannot hold these files, 5: the copy is damaged.
set -eu
b=${1:-} name=${2:-} said= t= claimed= nl='
'
case $name in '' | */* | -* | . | .. | .[gG][iI][tT] | .[sS][sS][hH] | .kirx-unpack-* | *"$nl"*) echo "bad name" >&2; exit 2 ;; esac
case $b in /*) ;; *) b=$PWD/$b ;; esac
[ -f "$b" ] || { echo "no such file" >&2; exit 2; }
command -v git >/dev/null 2>&1 || { echo "git is not installed" >&2; exit 3; }
for old in "$HOME"/.kirx-unpack-??????; do   # one of ours that was killed: our mark is in it and its process is gone
  if [ -L "$old" ] || [ ! -O "$old" ]; then continue; fi
  pid=$(cat "$old/pid" 2>/dev/null) || continue
  case $pid in "kirx-unpack "*) pid=${pid#kirx-unpack } ;; *) continue ;; esac
  case $pid in '' | *[!0-9]*) continue ;; esac
  kill -0 "$pid" 2>/dev/null || rm -rf "$old"
done
fail() {   # CODE WORDS. Whichever step met it, a full disk is called a full disk.
  case $said in *"No space left"* | *"Out of diskspace"* | *"uota exceeded"*) set -- 4 "this computer has no room for the project" ;; esac
  left=$(df -Pk "$HOME" 2>/dev/null | sed -n '2s/.* \([0-9][0-9]*\)  *[0-9]*%.*/\1/p')     # git does not always say so
  if [ "${left:-64}" -lt 64 ]; then set -- 4 "this computer has no room for the project"; fi
  echo "$2" >&2; exit "$1"
}
trap 'rm -rf ${t:+"$t"} "$b"; if [ -n "$claimed" ]; then rmdir "$claimed" 2>/dev/null || :; fi' EXIT
trap 'exit 1' HUP INT TERM
said=$(LC_ALL=C mktemp -d "$HOME/.kirx-unpack-XXXXXX" 2>&1) || fail 4 "could not make a folder"
t=$said
{ echo "kirx-unpack $$" > "$t/pid"; } 2>/dev/null || fail 4 "could not write the files"
# Git here runs with no settings but these: not this computer's, not this person's, and none from the environment. A filter, a hook or a
# template of theirs is a program that would change the files, and git-lfs would ask a server for them.
for v in $(env | sed -n 's/^\(GIT_[A-Za-z0-9_]*\)=.*/\1/p'); do unset "$v"; done
g() { HOME=$t XDG_CONFIG_HOME=$t GIT_CONFIG_NOSYSTEM=1 GIT_ATTR_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null GIT_TERMINAL_PROMPT=0 LC_ALL=C \
  git -c core.hooksPath=/dev/null -c core.fsmonitor=false -c core.attributesFile=/dev/null -c gc.auto=0 -c maintenance.auto=false "$@"; }
try() { said=$(g "$@" 2>&1); }      # what git says is for `fail`, not for the person
w=$t/project
kind=sha1; if head -n 2 "$b" | grep -aqx '@object-format=sha256'; then kind=sha256; fi
try init -q --template= --object-format=$kind "$w" || fail 3 "git is too old"
cd "$w"
try fetch -q --update-head-ok --no-tags --no-write-fetch-head "$b" 'refs/*:refs/*' && try rev-parse -q --verify refs/kirx/work || fail 5 "the copy is damaged"
try read-tree --reset -u refs/kirx/work || fail 4 "could not write the files"
try diff-files --quiet --ignore-submodules=all || fail 4 "two names differ only in case here"
try read-tree refs/kirx/staged || fail 4 "could not write the files"
branch=$(g for-each-ref --format='%(refname:lstrip=2)' refs/heads | head -n 1)
[ -n "$branch" ] || branch=$(g for-each-ref --format='%(refname:lstrip=3)' refs/kirx/unborn | head -n 1)      # no commit yet
if [ -n "$branch" ]; then try symbolic-ref HEAD "refs/heads/$branch" || fail 4 "could not write the files"
elif try rev-parse -q --verify refs/kirx/head; then try update-ref --no-deref HEAD refs/kirx/head || fail 4 "could not write the files"; fi
for r in $(g for-each-ref --format='%(refname)' refs/kirx); do try update-ref -d "$r" || fail 4 "could not write the files"; done
cd "$HOME"
# mkdir takes the name, or fails when anything at all has it. Then rename(2) itself puts the project there: it replaces an EMPTY folder, ours,
# and fails on everything else. A plain mv would move it inside. Mac's mv cannot be told so, but every Mac has perl.
rename() {
  mv -T "$1" "$2" 2>/dev/null || perl -e 'exit !rename $ARGV[0], $ARGV[1]' "$1" "$2" 2>/dev/null ||
    python3 -c 'import os, sys; os.rename(sys.argv[1], sys.argv[2])' "$1" "$2" 2>/dev/null
}
n=1 d=$HOME/$name
while [ $n -lt 1000 ]; do
  if mkdir "$d" 2>/dev/null; then
    claimed=$d
    if rename "$w" "$d"; then claimed=; echo "$d"; exit 0; fi
    rmdir "$d" 2>/dev/null || :; claimed=      # somebody put something there this very moment: theirs now, next name
  fi
  n=$((n + 1)) d=$HOME/$name-$n
done
echo "could not make the folder" >&2; exit 4
