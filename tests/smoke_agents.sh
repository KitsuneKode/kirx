#!/usr/bin/env bash
set -euo pipefail
exec bash "$(dirname "$0")/smoke_apps.sh" agents
