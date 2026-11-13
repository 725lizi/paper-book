#!/usr/bin/env bash
# 一键启动后端：在项目根目录运行 uvicorn，默认监听 0.0.0.0:8010。
set -euo pipefail

# 定位项目根目录（scripts/ 的上一级），保证 backend.main 可导入、.env 可被读取
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
cd "${ROOT_DIR}"

HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-8010}"
PYTHON="${PYTHON:-python3}"
# RELOAD=1 开启开发热重载；默认关闭，保证一键启动稳定
RELOAD="${RELOAD:-0}"

ARGS=(--host "${HOST}" --port "${PORT}")
if [[ "${RELOAD}" != "0" ]]; then
  ARGS+=(--reload)
fi

echo "[run_backend] root=${ROOT_DIR} python=${PYTHON} url=http://${HOST}:${PORT}"
exec "${PYTHON}" -m uvicorn backend.main:app "${ARGS[@]}" "$@"
