#!/usr/bin/env bash
# Local vertical slice: API on 127.0.0.1:8000 + Vite on 127.0.0.1:5173, fake model, synthetic seed.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="/opt/homebrew/opt/node@22/bin:$PATH"
export DD_ENV=local DD_MODEL_MODE=fake DD_STORAGE=local
export DD_LOCAL_DIR="${DD_LOCAL_DIR:-$PWD/.localdata}"
export PYTHONPATH="$PWD/backend:$PWD"
mkdir -p "$DD_LOCAL_DIR/logs"
uv run python scripts/seed_local.py
uv run uvicorn api.handler:local_app --factory --host 127.0.0.1 --port 8000 --no-access-log &
API=$!
trap 'kill $API 2>/dev/null || true' EXIT INT TERM
(cd frontend && VITE_AUTH_MODE=local VITE_API_BASE=http://127.0.0.1:8000 npm run dev)
