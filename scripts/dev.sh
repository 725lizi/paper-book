#!/usr/bin/env bash
# macOS/Linux one-click start: pick Python, then delegate to scripts/dev.py.
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}"

if command -v python3.13 >/dev/null 2>&1; then
  PYTHON_BIN="python3.13"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="python3"
elif command -v python >/dev/null 2>&1; then
  PYTHON_BIN="python"
else
  echo "[dev] Python 3 not found. Install Python 3.13 or add it to PATH." >&2
  exit 1
fi

exec "${PYTHON_BIN}" "scripts/dev.py" "$@"
