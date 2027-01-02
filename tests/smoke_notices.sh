#!/usr/bin/env bash
# The Python driver creates the private session bus before importing Gio.
here=$(dirname "$0")
# shellcheck source=tests/others.sh
. "$here/others.sh"; others_before
cleanup() { local rc=$?; others_same || rc=1; exit "$rc"; }
trap cleanup EXIT
python3 "$here/smoke_notices.py"
