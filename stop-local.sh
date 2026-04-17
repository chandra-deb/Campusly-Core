#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

REMOVE_VOLUMES=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h)
      echo "Usage: ./stop-local.sh [--volumes]"
      echo ""
      echo "Options:"
      echo "  --volumes   Stop stack and remove volumes (full DB/Redis reset)."
      echo "  --help, -h  Show this help message."
      exit 0
      ;;
    --volumes)
      REMOVE_VOLUMES=true
      shift
      ;;
    *)
      echo "[ERROR] Unknown option: $1"
      echo "[USAGE] ./stop-local.sh [--volumes]"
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

if [[ "$REMOVE_VOLUMES" == true ]]; then
  echo "[INFO] Stopping CAMS stack and removing volumes..."
  "${COMPOSE_CMD[@]}" down --remove-orphans --volumes
  echo "[OK] Stack stopped and volumes removed."
else
  echo "[INFO] Stopping CAMS stack..."
  "${COMPOSE_CMD[@]}" down --remove-orphans
  echo "[OK] Stack stopped."
  echo "[TIP] Use ./stop-local.sh --volumes for a full DB/Redis reset."
fi

FRONTEND_PID_FILE="$SCRIPT_DIR/.frontend-web.pid"
if [[ -f "$FRONTEND_PID_FILE" ]]; then
  frontend_pid="$(cat "$FRONTEND_PID_FILE" 2>/dev/null || true)"
  if [[ -n "$frontend_pid" ]] && kill -0 "$frontend_pid" >/dev/null 2>&1; then
    echo "[INFO] Stopping frontend web process ($frontend_pid)..."
    kill "$frontend_pid" >/dev/null 2>&1 || true
    echo "[OK] Frontend web process stopped."
  fi
  rm -f "$FRONTEND_PID_FILE"
fi
