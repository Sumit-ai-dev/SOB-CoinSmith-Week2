#!/usr/bin/env bash
set -euo pipefail

###############################################################################
# cli.sh — Coin Smith: PSBT transaction builder CLI
#
# Usage:
#   ./cli.sh <fixture.json>
#
# Writes JSON report to out/<fixture_name>.json
# Exit 0 on success, 1 on error
###############################################################################

if [[ $# -lt 1 ]]; then
  echo "Error: No fixture file provided" >&2
  exit 1
fi

FIXTURE="$1"

if [[ ! -f "$FIXTURE" ]]; then
  FIXTURE_NAME="$(basename "$FIXTURE")"
  mkdir -p out
  printf '{"ok":false,"error":{"code":"FILE_NOT_FOUND","message":"Fixture file not found: %s"}}\n' "$FIXTURE" > "out/$FIXTURE_NAME"
  echo "Error: Fixture file not found: $FIXTURE" >&2
  exit 1
fi

mkdir -p out

exec python3 "$(dirname "$0")/builder.py" "$FIXTURE"
