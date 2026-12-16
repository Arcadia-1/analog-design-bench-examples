#!/usr/bin/env bash
set -euo pipefail
APP_DIR="${APP_DIR:-/app}"
SOLUTION_DIR="${SOLUTION_DIR:-/solution}"
cp "${SOLUTION_DIR}/circuit.spi" "${APP_DIR}/circuit.spi"
