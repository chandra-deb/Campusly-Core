#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

WITH_FRONTEND_WEB=true
FRONTEND_API_BASE_URL="http://localhost:8000/api"
FRONTEND_WEB_PORT=19006

find_listening_pids() {
  local port="$1"

  if command -v lsof >/dev/null 2>&1; then
    lsof -tiTCP:"$port" -sTCP:LISTEN 2>/dev/null || true
    return
  fi

  if command -v ss >/dev/null 2>&1; then
    ss -ltnp "sport = :$port" 2>/dev/null \
      | awk -F 'pid=' 'NR>1 && NF>1 {split($2,a,","); print a[1]}' \
      | grep -E '^[0-9]+$' || true
    return
  fi
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --with-frontend-web)
      # Kept for backward compatibility; frontend web is now default.
      WITH_FRONTEND_WEB=true
      shift
      ;;
    --backend-only)
      WITH_FRONTEND_WEB=false
      shift
      ;;
    --frontend-api-base-url)
      if [[ -z "${2:-}" ]]; then
        echo "[ERROR] --frontend-api-base-url requires a value."
        exit 1
      fi
      FRONTEND_API_BASE_URL="$2"
      shift 2
      ;;
    --frontend-web-port)
      if [[ -z "${2:-}" ]]; then
        echo "[ERROR] --frontend-web-port requires a value."
        exit 1
      fi
      FRONTEND_WEB_PORT="$2"
      shift 2
      ;;
    --help|-h)
      echo "Usage: ./start-local.sh [--backend-only] [--frontend-api-base-url <url>] [--frontend-web-port <port>]"
      echo ""
      echo "Options:"
      echo "  --backend-only                  Start backend stack only (no frontend web)."
      echo "  --with-frontend-web             Backward-compatible no-op (frontend web is default)."
      echo "  --frontend-api-base-url <url>   API base URL for frontend web (default: http://localhost:8000/api)."
      echo "  --frontend-web-port <port>      Frontend web port (default: 19006)."
      echo "  --help, -h                      Show this help message."
      exit 0
      ;;
    *)
      echo "[ERROR] Unknown option: $1"
      echo "[USAGE] ./start-local.sh [--backend-only] [--frontend-api-base-url <url>] [--frontend-web-port <port>]"
      exit 1
      ;;
  esac
done

# Resolve docker compose command across environments.
if command -v docker-compose >/dev/null 2>&1; then
  COMPOSE_CMD=(docker-compose)
elif command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
  COMPOSE_CMD=(docker compose)
else
  echo "[ERROR] Docker Compose is not available. Install Docker with Compose support."
  exit 1
fi

if ! docker info >/dev/null 2>&1; then
  echo "[ERROR] Docker daemon is not running. Start Docker first, then retry."
  exit 1
fi

if [[ ! -f .env ]]; then
  if [[ -f .env.example ]]; then
    cp .env.example .env
    echo "[INFO] Created .env from .env.example. Review secrets if needed."
  else
    echo "[ERROR] Missing .env and .env.example in project root."
    exit 1
  fi
fi

echo "[INFO] Building and starting local CAMS stack (backend, db, redis, workers)..."
if ! "${COMPOSE_CMD[@]}" up -d --build; then
  echo "[ERROR] docker compose up failed. Showing recent backend logs for quick diagnosis:"
  "${COMPOSE_CMD[@]}" logs --tail=120 backend || true
  exit 1
fi

echo "[INFO] Waiting for backend health at http://localhost:8000/"
for i in {1..30}; do
  # Exit early if backend container crashed during startup.
  backend_cid="$("${COMPOSE_CMD[@]}" ps -aq backend 2>/dev/null | head -n 1 || true)"
  if [[ -n "$backend_cid" ]]; then
    backend_status="$(docker inspect -f '{{.State.Status}}' "$backend_cid" 2>/dev/null || true)"
    if [[ "$backend_status" != "running" ]]; then
      echo "[ERROR] Backend container is not running (status: ${backend_status:-unknown}). Recent logs:"
      "${COMPOSE_CMD[@]}" logs --tail=200 backend || true
      exit 1
    fi
  fi

  if curl -fsS http://localhost:8000/ >/dev/null 2>&1; then
    echo "[OK] Backend is up at http://localhost:8000"
    echo "[OK] API docs: http://localhost:8000/docs"

    if [[ "$WITH_FRONTEND_WEB" == true ]]; then
      FRONTEND_DIR="$SCRIPT_DIR/cams-react-native"
      FRONTEND_LOG="$SCRIPT_DIR/.frontend-web.log"
      FRONTEND_PID_FILE="$SCRIPT_DIR/.frontend-web.pid"

      if ! command -v npm >/dev/null 2>&1; then
        echo "[ERROR] npm is required for frontend web mode but is not installed."
        exit 1
      fi

      if [[ ! -d "$FRONTEND_DIR" ]]; then
        echo "[ERROR] Frontend directory not found at $FRONTEND_DIR"
        exit 1
      fi

      if [[ ! -d "$FRONTEND_DIR/node_modules" ]]; then
        echo "[INFO] Installing frontend dependencies..."
        (cd "$FRONTEND_DIR" && npm install)
      fi

      # Stop old frontend process if a stale PID file exists.
      if [[ -f "$FRONTEND_PID_FILE" ]]; then
        old_pid="$(cat "$FRONTEND_PID_FILE" 2>/dev/null || true)"
        if [[ -n "$old_pid" ]] && kill -0 "$old_pid" >/dev/null 2>&1; then
          kill "$old_pid" >/dev/null 2>&1 || true
        fi
      fi

      # Auto-kill any process that already listens on the target Expo web port.
      conflict_pids="$(find_listening_pids "$FRONTEND_WEB_PORT" | tr '\n' ' ')"
      if [[ -n "${conflict_pids// }" ]]; then
        echo "[WARN] Port $FRONTEND_WEB_PORT is already in use by PID(s): $conflict_pids"
        echo "[INFO] Stopping conflicting process(es)..."
        for pid in $conflict_pids; do
          kill "$pid" >/dev/null 2>&1 || true
        done
        sleep 1

        remaining_pids="$(find_listening_pids "$FRONTEND_WEB_PORT" | tr '\n' ' ')"
        if [[ -n "${remaining_pids// }" ]]; then
          echo "[WARN] Force killing remaining PID(s) on port $FRONTEND_WEB_PORT: $remaining_pids"
          for pid in $remaining_pids; do
            kill -9 "$pid" >/dev/null 2>&1 || true
          done
        fi
      fi

      echo "[INFO] Starting Expo web frontend in background on port $FRONTEND_WEB_PORT..."
      (
        cd "$FRONTEND_DIR"
        EXPO_PUBLIC_API_BASE_URL="$FRONTEND_API_BASE_URL" nohup npm run web -- --port "$FRONTEND_WEB_PORT" > "$FRONTEND_LOG" 2>&1 &
        echo $! > "$FRONTEND_PID_FILE"
      )

      echo "[OK] Frontend web start requested."
      echo "[INFO] Frontend URL (expected): http://localhost:$FRONTEND_WEB_PORT"
      echo "[INFO] Frontend logs: $FRONTEND_LOG"
      echo "[INFO] Frontend API base URL: $FRONTEND_API_BASE_URL"
      echo "[TIP] Stop all services with ./stop-local.sh"
    else
      echo "[NEXT] Start frontend (web): cd cams-react-native && EXPO_PUBLIC_API_BASE_URL=http://localhost:8000/api npm run web"
      echo "[NEXT] Start frontend (mobile): cd cams-react-native && npm start"
      echo "[TIP] Run ./start-local.sh without --backend-only to auto-start backend + web together."
    fi

    exit 0
  fi
  sleep 2
done

echo "[ERROR] Backend did not become healthy in time."
"${COMPOSE_CMD[@]}" ps
"${COMPOSE_CMD[@]}" logs --tail=200 backend
exit 1
