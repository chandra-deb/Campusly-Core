#!/usr/bin/env bash
# Repoint the EXISTING local CAMS dev stack at the checkout you run this from.
#
# Why this exists: docker-compose.override.yml bind-mounts "." into the backend
# and worker containers. The containers were started from your main checkout,
# so a new worktree's code is invisible to them until the containers are
# recreated. Reusing the running compose project name (instead of letting
# compose derive one from the worktree folder) keeps the same DB/Redis volumes
# and avoids port conflicts on 8000/5432/6379.
#
# Usage (from a worktree with a .env copied from your main checkout):
#   ./scripts/repoint-dev-stack.sh
set -euo pipefail

if [ ! -f .env ]; then
  echo "No .env in $(pwd). Copy one from your main checkout first:" >&2
  echo "  cp /path/to/main/checkout/.env ." >&2
  exit 1
fi

project="$(docker ps \
  --filter 'label=com.docker.compose.service=backend' \
  --format '{{.Label "com.docker.compose.project"}}' | head -n1)"

if [ -z "$project" ]; then
  echo "No running compose backend found. Start the stack normally first:" >&2
  echo "  docker compose up -d" >&2
  exit 1
fi

echo "Repointing compose project '$project' backend/worker at: $(pwd)"
# --no-deps: do not recreate db/redis (keeps their data volumes and ports)
# --no-build: bind mount supplies the code; the existing image is fine
docker compose -p "$project" up -d --no-deps --no-build backend worker

docker ps \
  --filter "label=com.docker.compose.project=$project" \
  --format '{{.Names}}\t{{.Status}}'
