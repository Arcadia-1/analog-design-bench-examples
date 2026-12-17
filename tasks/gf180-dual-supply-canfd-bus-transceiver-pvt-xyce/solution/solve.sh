#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${APP_DIR:-/app}"
cp "$SCRIPT_DIR/circuit.spi" "$APP_DIR/circuit.spi"
