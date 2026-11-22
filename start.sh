#!/bin/bash
# RivalIQ — Competitive Research Copilot
# Start both backend and frontend servers

set -e

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "============================================"
echo "  RivalIQ — Competitive Research Copilot"
echo "============================================"
echo ""

# Check for .env
if [ ! -f "$ROOT_DIR/.env" ]; then
  echo "No .env file found. Creating from .env.example..."
  cp "$ROOT_DIR/.env.example" "$ROOT_DIR/.env"
  echo "Edit .env to add your ANTHROPIC_API_KEY for live mode."
  echo "Tip: set USE_FIXTURES=1 to demo with golden fixtures (no API credits)."
  echo ""
fi

# Load ports from .env
set -a
# shellcheck disable=SC1090
source "$ROOT_DIR/.env" 2>/dev/null || true
set +a
BACKEND_PORT="${BACKEND_PORT:-8001}"

# Backend
echo "[1/2] Starting backend (FastAPI) on port $BACKEND_PORT..."
cd "$ROOT_DIR/backend"

run_uvicorn() {
  if command -v uv &> /dev/null; then
    uv sync --quiet
    uv run python -m uvicorn main:app --host 0.0.0.0 --port "$BACKEND_PORT" --reload "$@"
  else
    echo "  'uv' not found — using backend/.venv (pip)"
    if [ ! -d .venv ]; then
      python3 -m venv .venv
      .venv/bin/pip install -q fastapi 'uvicorn[standard]' sqlalchemy pydantic pydantic-settings \
        anthropic httpx beautifulsoup4 python-dotenv aiosqlite python-multipart greenlet pypdf langfuse
    fi
    .venv/bin/python -m uvicorn main:app --host 0.0.0.0 --port "$BACKEND_PORT" --reload "$@"
  fi
}

if curl -sf "http://localhost:${BACKEND_PORT}/api/health" 2>/dev/null | grep -q '"status"'; then
  echo "  RivalIQ backend already running on port $BACKEND_PORT"
  BACKEND_PID=""
else
  if curl -sf "http://localhost:${BACKEND_PORT}/api/health" > /dev/null 2>&1; then
    echo "  Warning: port $BACKEND_PORT is in use by another app. Set BACKEND_PORT in .env (e.g. 8002)."
  fi
  run_uvicorn &
  BACKEND_PID=$!
  echo "  Backend PID: $BACKEND_PID (http://localhost:$BACKEND_PORT)"

  echo "  Waiting for backend..."
  for i in $(seq 1 30); do
    if curl -sf "http://localhost:${BACKEND_PORT}/api/health" 2>/dev/null | grep -q '"status"'; then
      echo "  Backend ready!"
      break
    fi
    sleep 1
  done
fi

# Frontend
echo ""
echo "[2/2] Starting frontend (Vite + React)..."
cd "$ROOT_DIR/frontend"
npm install --silent 2>/dev/null
npm run dev &
FRONTEND_PID=$!
echo "  Frontend PID: $FRONTEND_PID (http://localhost:5173)"

echo ""
echo "============================================"
echo "  RivalIQ is running!"
echo "  Frontend: http://localhost:5173"
echo "  Backend:  http://localhost:${BACKEND_PORT}"
echo "  API Docs: http://localhost:${BACKEND_PORT}/docs"
echo "============================================"
echo ""
echo "Press Ctrl+C to stop both servers."

# Trap Ctrl+C to kill both
trap "echo ''; echo 'Stopping servers...'; kill $BACKEND_PID $FRONTEND_PID 2>/dev/null; exit 0" INT TERM
wait
