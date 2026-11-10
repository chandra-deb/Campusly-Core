#!/usr/bin/env bash
# Run from the server's CAMS directory:
#   bash scripts/deploy-server.sh staging ghcr.io/chandra-deb/cams-backend:sha-abcdef0
#   bash scripts/deploy-server.sh production ghcr.io/chandra-deb/cams-backend@sha256:...
set -euo pipefail
umask 077

ENVIRONMENT="${1:?Usage: deploy-server.sh staging|production IMMUTABLE_IMAGE}"
IMAGE="${2:?Supply an immutable image tag or digest}"
BACKUP_DIR="${BACKUP_DIR:-./backups/database}"

if [[ "${IMAGE}" != *@sha256:* && "${IMAGE##*/}" != *:* ]]; then
  echo "Supply an explicit immutable image tag or digest" >&2
  exit 2
fi
case "${IMAGE##*:}" in
  latest|staging|prod)
    echo "Use a commit-specific image tag or digest instead of ${IMAGE}" >&2
    exit 2
    ;;
esac

set_image() {
  if [[ "${ENVIRONMENT}" == "staging" ]]; then
    export STAGING_BACKEND_IMAGE="$1"
  else
    export BACKEND_IMAGE="$1"
  fi
}

case "${ENVIRONMENT}" in
  staging)
    COMPOSE=(docker compose -f docker-compose.infra.yml -f docker-compose.staging.yml --profile staging)
    BACKEND=backend_staging
    WORKER=worker_staging
    DATABASE=postgres_staging
    HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8001/}"
    ;;
  production)
    COMPOSE=(docker compose -f docker-compose.infra.yml -f docker-compose.yml -f docker-compose.prod.yml)
    BACKEND=backend
    WORKER=worker
    DATABASE=db
    HEALTH_URL="${HEALTH_URL:-}"
    ;;
  *) echo "Unknown environment: ${ENVIRONMENT}" >&2; exit 2 ;;
esac

# Serialize the whole release, including the service replacement after migrations.
exec 9>".deploy-${ENVIRONMENT}.lock"
flock -n 9 || { echo "Another ${ENVIRONMENT} deployment is running" >&2; exit 1; }
set_image "${IMAGE}"

PREVIOUS="${IMAGE%%@*}"
if [[ "${PREVIOUS##*/}" == *:* ]]; then
  PREVIOUS="${PREVIOUS%:*}"
fi
PREVIOUS="${PREVIOUS}:previous-${ENVIRONMENT}"
OLD_CONTAINER="$("${COMPOSE[@]}" ps -q "${BACKEND}")"
OLD_ID=""
if [[ -n "${OLD_CONTAINER}" ]]; then
  OLD_ID="$(docker inspect --format '{{.Image}}' "${OLD_CONTAINER}")"
  docker tag "${OLD_ID}" "${PREVIOUS}"
fi

echo "==> Pulling ${IMAGE}"
"${COMPOSE[@]}" pull "${BACKEND}" "${WORKER}"

echo "==> Checking candidate image against the server database before replacing services"
"${COMPOSE[@]}" run --rm --no-deps -T --interactive=false --entrypoint python "${BACKEND}" -m app.migrations check < /dev/null

mkdir -p "${BACKUP_DIR}"
BACKUP="$(mktemp "${BACKUP_DIR}/${ENVIRONMENT}-$(date -u +%Y%m%d-%H%M%S)-XXXXXX.dump")"
if ! "${COMPOSE[@]}" exec -T "${DATABASE}" sh -c \
  'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' < /dev/null > "${BACKUP}"; then
  rm -f "${BACKUP}"
  echo "Database backup failed; deployment stopped" >&2
  exit 1
fi
# Check the archive format before allowing any migration to run.
"${COMPOSE[@]}" exec -T "${DATABASE}" pg_restore --list < "${BACKUP}" >/dev/null
echo "==> Database backup: ${BACKUP}"

# A failed migration leaves the existing services in place. Some migrations may
# commit changes, so never downgrade the database automatically on failure.
echo "==> Applying release migrations"
"${COMPOSE[@]}" run --rm --no-deps -T --interactive=false --entrypoint python "${BACKEND}" -m app.migrations upgrade < /dev/null
"${COMPOSE[@]}" run --rm --no-deps -T --interactive=false --entrypoint python "${BACKEND}" -m app.migrations verify < /dev/null

echo "==> Replacing backend and worker"
"${COMPOSE[@]}" up -d --no-deps "${BACKEND}" "${WORKER}"

healthy=0
for _ in $(seq 1 30); do
  if { [[ -n "${HEALTH_URL}" ]] && curl -fsS --connect-timeout 2 --max-time 3 "${HEALTH_URL}" >/dev/null; } || \
     { [[ -z "${HEALTH_URL}" ]] && "${COMPOSE[@]}" exec -T "${BACKEND}" python -c \
       'import urllib.request; urllib.request.urlopen("http://127.0.0.1:8000/", timeout=2).read()' < /dev/null >/dev/null; }; then
    healthy=1
    break
  fi
  sleep 2
done
if [[ "${healthy}" != "1" ]]; then
  echo "Health check failed. Checking whether the previous image supports the current schema." >&2
  "${COMPOSE[@]}" logs --tail=40 "${BACKEND}"
  if [[ -n "${OLD_ID}" ]]; then
    set_image "${PREVIOUS}"
    if "${COMPOSE[@]}" run --rm --no-deps -T --interactive=false --entrypoint python "${BACKEND}" -m app.migrations verify < /dev/null; then
      "${COMPOSE[@]}" up -d --no-deps "${BACKEND}" "${WORKER}"
      echo "Previous image restored; database schema was unchanged." >&2
      exit 1
    fi
  fi
  echo "Automatic image rollback blocked by schema compatibility. Inspect the failure and use backup ${BACKUP} if recovery is needed." >&2
  exit 1
fi

echo "==> ${ENVIRONMENT} is running ${IMAGE}"
