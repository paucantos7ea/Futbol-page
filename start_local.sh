#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

# Ensure portable Node.js 22 LTS is on PATH if present
if [ -d "$ROOT_DIR/.tools/node/bin" ]; then
  export PATH="$ROOT_DIR/.tools/node/bin:$PATH"
fi

if [ ! -x "$ROOT_DIR/.venv/bin/python" ]; then
  echo "[ERROR] .venv not found. Create it with: python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt"
  exit 1
fi

if ! command -v node >/dev/null 2>&1; then
  echo "[ERROR] Node.js not found on PATH or .tools/node/bin."
  exit 1
fi

if [ ! -d "$ROOT_DIR/frontend/node_modules" ]; then
  echo "[INFO] Installing frontend dependencies..."
  (cd "$ROOT_DIR/frontend" && npm install)
fi

if [ ! -f "$ROOT_DIR/.env" ] && [ -f "$ROOT_DIR/.env.example" ]; then
  cp "$ROOT_DIR/.env.example" "$ROOT_DIR/.env"
  echo "[INFO] Created .env from .env.example (DATA_MODE=mock)."
fi

cleanup() {
  echo ""
  echo "[INFO] Stopping Football Quant local servers..."
  if [ -n "${BACKEND_PID:-}" ] && kill -0 "$BACKEND_PID" 2>/dev/null; then
    kill "$BACKEND_PID" 2>/dev/null || true
  fi
  if [ -n "${FRONTEND_PID:-}" ] && kill -0 "$FRONTEND_PID" 2>/dev/null; then
    kill "$FRONTEND_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

echo "[INFO] Starting FastAPI backend on http://127.0.0.1:8000 ..."
"$ROOT_DIR/.venv/bin/uvicorn" backend.main:app --host 127.0.0.1 --port 8000 &
BACKEND_PID=$!

echo "[INFO] Starting Vite frontend on http://127.0.0.1:5173 ..."
(cd "$ROOT_DIR/frontend" && npm run dev -- --host 127.0.0.1 --port 5173) &
FRONTEND_PID=$!

echo "============================================================"
echo " FootballQuant Local Platform is running!"
echo " Frontend Terminal: http://localhost:5173"
echo " Backend OpenAPI:   http://localhost:8000/docs"
echo " Press Ctrl+C to stop both services."
echo "============================================================"

wait
