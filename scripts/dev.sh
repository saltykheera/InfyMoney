#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Load root .env if present
if [[ -f "$ROOT/.env" ]]; then
  set -a
  source "$ROOT/.env"
  set +a
fi

cleanup() {
  echo "Stopping InfyMoney services..."
  kill 0 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "Starting money-backend REST API (:8080)..."
(cd "$ROOT/money-backend" && go run ./cmd/api) &

echo "Starting money-backend MCP server (:8090)..."
(cd "$ROOT/money-backend" && go run ./cmd/mcp) &

echo "Starting voice-agent-server (:8000)..."
(cd "$ROOT/voice-agent-server" && .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload) &

echo "Starting Next.js frontend (:3000)..."
(cd "$ROOT/frontend" && pnpm dev) &

wait
