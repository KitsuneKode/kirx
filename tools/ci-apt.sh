#!/usr/bin/env bash
# ci-apt.sh PACKAGE…: install packages on a GitHub machine. Their nearby mirror is sometimes too slow to use: it once took 13 of
# a job's 15 minutes. So the download has a time limit, and the next try asks Ubuntu's own servers and keeps what it has. The
# install itself is never interrupted.
set -euo pipefail
fetch() {
  local apt=(sudo timeout -k 10 "$1" apt-get -qq -o Acquire::Retries=2 -o Acquire::http::Timeout=15 -o Acquire::https::Timeout=15); shift
  "${apt[@]}" update && "${apt[@]}" install -y --download-only "$@"
}
if ! fetch 75 "$@"; then
  echo "ci-apt: the nearby mirror is too slow, asking Ubuntu's own" >&2
  for f in /etc/apt/apt-mirrors.txt /etc/apt/sources.list /etc/apt/sources.list.d/*; do
    [ ! -f "$f" ] || sudo sed -i 's#\(https\?\)://azure\.archive\.ubuntu\.com#\1://archive.ubuntu.com#' "$f"
  done
  fetch 150 "$@" || fetch 150 "$@"
fi
sudo apt-get install -y -qq "$@"
