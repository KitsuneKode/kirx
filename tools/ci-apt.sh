#!/usr/bin/env bash
# ci-apt.sh PACKAGE…: install packages on a GitHub machine. A slow mirror once took 13 of a job's 15 minutes. So the download
# has a time limit and is tried again, keeping what it has; the install itself is never interrupted.
set -euo pipefail
apt=(sudo timeout -k 10 90 apt-get -qq -o Acquire::Retries=3 -o Acquire::http::Timeout=15 -o Acquire::https::Timeout=15)
again() { for _ in 1 2 3; do "$@" && return 0; echo "ci-apt: trying again: ${*: -1}" >&2; sleep 2; done; return 1; }
again "${apt[@]}" update
again "${apt[@]}" install -y --download-only "$@"
sudo apt-get install -y -qq "$@"
