#!/usr/bin/env bash
set -euo pipefail

APP_DIR="${APP_DIR:-/app}"
SOLUTION_DIR="${SOLUTION_DIR:-/solution}"

cd "$APP_DIR"
install -m 0644 "$SOLUTION_DIR/pll_blocks.sim" pll_blocks.sim
install -m 0644 "$SOLUTION_DIR/config.json" config.json
