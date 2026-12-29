#!/usr/bin/env bash
# Development launcher: backend uvicorn --reload + frontend Vite dev server.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${QF_PORT:-8765}"

bash "$ROOT/scripts/start.sh" --install-only

cleanup() {
  if [ -n "${BACKEND_PID:-}" ] && kill -0 "$BACKEND_PID" 2>/dev/null; then
    kill "$BACKEND_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT INT TERM

export QF_HOST="${QF_HOST:-127.0.0.1}"
export QF_PORT="$PORT"
(cd "$ROOT/backend" && exec "$ROOT/.venv/bin/python" -m uvicorn app.main:app --host "$QF_HOST" --port "$PORT" --reload) &
BACKEND_PID=$!
echo "[QuotaForge] backend (reload) pid=$BACKEND_PID -> http://127.0.0.1:$PORT"

if [ -f "$ROOT/frontend/package.json" ]; then
  cd "$ROOT/frontend"
  if [ ! -d node_modules ]; then npm install --no-audit --no-fund; fi
  npm run dev
else
  echo "[QuotaForge] frontend/package.json not found; backend is running. Press Ctrl+C to stop."
  wait "$BACKEND_PID"
fi
