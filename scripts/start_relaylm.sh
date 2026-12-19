#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source .venv/bin/activate

if ! curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
  ollama serve >/tmp/relaylm-ollama.log 2>&1 &
  OLLAMA_PID=$!
  trap 'kill $OLLAMA_PID 2>/dev/null || true' EXIT
fi

exec uvicorn relaylm.main:app --host 127.0.0.1 --port 8000 --workers 1
