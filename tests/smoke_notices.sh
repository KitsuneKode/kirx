#!/usr/bin/env bash
# The Python driver creates the private session bus before importing Gio.
exec python3 "$(dirname "$0")/smoke_notices.py"
