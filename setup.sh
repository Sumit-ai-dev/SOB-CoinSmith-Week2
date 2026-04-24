#!/usr/bin/env bash
set -euo pipefail

###############################################################################
# setup.sh — Install dependencies for Coin Smith (PSBT transaction builder)
#
# Add your install commands below (e.g., npm install, pip install, cargo build).
# This script is run once before grading to set up the environment.
###############################################################################


pip3 install --quiet --break-system-packages flask pytest 2>/dev/null || \
pip3 install --quiet flask pytest

echo "Setup complete"
