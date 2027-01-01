#!/usr/bin/env bash
# matrix2.sh OUT REP CELLS...: CELLS are TABSxINSTANCES,...: every arm of every named cell at once, one lane hold per phase
cd "$(dirname "$0")/../.."; O=$1/rep$2; shift 2; arms=(${ARMS:-plain main warm rust})
for group in "$@"; do python3 spike/mem/round2.py "$group" "$O" "${arms[@]}"; done
