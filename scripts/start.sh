#!/usr/bin/env bash
# QuotaForge one-click launcher for Linux / macOS.
# Usage: bash scripts/start.sh [--no-build] [--install-only] [--port=8765]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${QF_PORT:-8765}"
NO_BUILD=0
INSTALL_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --no-build) NO_BUILD=1 ;;
    --install-only) INSTALL_ONLY=1 ;;
    --port=*) PORT="${arg#*=}" ;;
    *) echo "[QuotaForge][ERROR] unknown option: $arg"; exit 2 ;;
  esac
done

cd "$ROOT"
echo "[QuotaForge] workspace: $ROOT"

PY="$(command -v python3 || command -v python || true)"
if [ -z "$PY" ]; then
  echo "[QuotaForge][ERROR] Python 3.11+ not found. Install Python and re-run."
  exit 1
fi
if ! "$PY" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo "[QuotaForge][ERROR] Python 3.11 or newer is required."
  exit 1
fi
if ! command -v git >/dev/null 2>&1; then
  echo "[QuotaForge][ERROR] git not found in PATH. Install Git first."
  exit 1
fi

VENV="$ROOT/.venv"
VPY="$VENV/bin/python"
if [ ! -x "$VPY" ]; then
  echo "[QuotaForge] creating virtual environment .venv ..."
  "$PY" -m venv "$VENV"
fi

REQ="$ROOT/backend/requirements.txt"
HASHFILE="$VENV/.requirements.sha256"
if command -v sha256sum >/dev/null 2>&1; then
  NEWHASH="$(sha256sum "$REQ" | awk '{print $1}')"
else
  NEWHASH="$(shasum -a 256 "$REQ" | awk '{print $1}')"
fi
OLDHASH=""
if [ -f "$HASHFILE" ]; then OLDHASH="$(cat "$HASHFILE")"; fi
if [ "$NEWHASH" != "$OLDHASH" ]; then
  echo "[QuotaForge] installing backend dependencies ..."
  "$VPY" -m pip install --upgrade pip --quiet
  "$VPY" -m pip install -r "$REQ" --quiet
  echo "$NEWHASH" > "$HASHFILE"
else
  echo "[QuotaForge] backend dependencies are up to date."
fi

if [ "$NO_BUILD" -eq 0 ] && [ "$INSTALL_ONLY" -eq 0 ] && [ ! -f "$ROOT/frontend/dist/index.html" ] && [ -f "$ROOT/frontend/package.json" ]; then
  if command -v npm >/dev/null 2>&1; then
    echo "[QuotaForge] building frontend (npm install + npm run build) ..."
    if ! (cd "$ROOT/frontend" && npm install --no-audit --no-fund && npm run build); then
      echo "[QuotaForge][WARN] frontend build failed; starting in API-only mode."
    fi
  else
    echo "[QuotaForge][WARN] npm not found; skipping frontend build (API-only mode)."
  fi
fi

if [ "$INSTALL_ONLY" -eq 1 ]; then
  echo "[QuotaForge] dependencies installed."
  exit 0
fi

export QF_HOST="${QF_HOST:-127.0.0.1}"
export QF_PORT="$PORT"
echo "[QuotaForge] starting on http://127.0.0.1:$PORT  (API docs: http://127.0.0.1:$PORT/docs)"
cd "$ROOT/backend"
exec "$VPY" -m uvicorn app.main:app --host "$QF_HOST" --port "$PORT"
