#!/usr/bin/env bash
#
# Build the CAMS backend locally and publish it to GitHub Container Registry.
# The server deploy step is opt-in with --deploy.
#
#   ./scripts/deploy-local.sh                # build + push to GHCR
#   ./scripts/deploy-local.sh --deploy       # build + push + update debLH
#   ./scripts/deploy-local.sh --build-only   # build only
#   ./scripts/deploy-local.sh --push-only    # push the existing local image
#   RUN_TESTS=1 ./scripts/deploy-local.sh    # run pytest first
#
# Overridables:
#   REPO=ghcr.io/suvro-66/cams-backend
#   TAG=staging
#   REMOTE=debLH REMOTE_DIR=/home/ubuntu/cams
#   SERVICES="backend_staging worker_staging"
#
set -euo pipefail

REPO="${REPO:-ghcr.io/suvro-66/cams-backend}"
TAG="${TAG:-staging}"
IMAGE="${REPO}:${TAG}"
REMOTE="${REMOTE:-debLH}"
REMOTE_DIR="${REMOTE_DIR:-/home/ubuntu/cams}"
SERVICES="${SERVICES:-backend_staging worker_staging}"
HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8001/}"

cd "$(dirname "${BASH_SOURCE[0]}")/.."

BUILD_ONLY=0
PUSH_ONLY=0
DEPLOY=0
for arg in "$@"; do
  case "$arg" in
    --build-only) BUILD_ONLY=1 ;;
    --push-only)  PUSH_ONLY=1 ;;
    --deploy)     DEPLOY=1 ;;
    -h|--help)    sed -n '2,21p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

if [[ "${BUILD_ONLY}" == "1" && "${PUSH_ONLY}" == "1" ]]; then
  echo "--build-only and --push-only are mutually exclusive" >&2
  exit 2
fi

if [[ "${RUN_TESTS:-0}" == "1" ]]; then
  echo "==> Running tests"
  pytest
fi

SHORT_SHA="$(git rev-parse --short HEAD 2>/dev/null || echo nogit)"
STAMP="$(date -u +%Y%m%d-%H%M%S)"
IMMUTABLE="${REPO}:${TAG}-${STAMP}-${SHORT_SHA}"

if [[ "${PUSH_ONLY}" == "1" ]]; then
  if ! docker image inspect "${IMAGE}" >/dev/null 2>&1; then
    echo "!! ${IMAGE} does not exist locally; run without --push-only first" >&2
    exit 1
  fi
  echo "==> Using existing local image ${IMAGE}"
else
  echo "==> Building ${IMAGE} (linux/amd64)"
  docker build \
    --platform linux/amd64 \
    --label "org.opencontainers.image.revision=$(git rev-parse HEAD 2>/dev/null || echo unknown)" \
    --label "org.opencontainers.image.source=https://github.com/chandra-deb/CAMS" \
    -t "${IMAGE}" \
    .
fi

docker tag "${IMAGE}" "${IMMUTABLE}"

if [[ "${BUILD_ONLY}" == "1" ]]; then
  echo "==> Built ${IMAGE} and ${IMMUTABLE}. Not pushing."
  exit 0
fi

# Push the immutable tag first so the :staging tag only moves if everything succeeded.
echo "==> Pushing ${IMMUTABLE}"
docker push "${IMMUTABLE}"

echo "==> Pushing ${IMAGE}"
docker push "${IMAGE}"

echo "==> Published:"
docker inspect --format '    {{index .RepoDigests 0}}' "${IMAGE}" 2>/dev/null || true

if [[ "${DEPLOY}" != "1" ]]; then
  echo "==> Push complete. Run with --deploy to update ${REMOTE}."
  exit 0
fi

echo "==> Deploying to ${REMOTE}:${REMOTE_DIR}"

# shellcheck disable=SC2029
ssh "${REMOTE}" "cd '${REMOTE_DIR}' && STAGING_BACKEND_IMAGE='${IMAGE}' HEALTH_URL='${HEALTH_URL}' bash -s" <<'REMOTE_SCRIPT'
set -euo pipefail

COMPOSE=(docker compose -f docker-compose.infra.yml -f docker-compose.staging.yml --profile staging)
PREVIOUS="${STAGING_BACKEND_IMAGE%:*}:previous"

echo "==> Tagging the current image as ${PREVIOUS} (rollback)"
OLD_ID="$(docker image inspect --format '{{.Id}}' "${STAGING_BACKEND_IMAGE}" 2>/dev/null || true)"
if [[ -n "${OLD_ID}" ]]; then
  docker tag "${OLD_ID}" "${PREVIOUS}"
fi

echo "==> Pulling ${STAGING_BACKEND_IMAGE}"
"${COMPOSE[@]}" pull backend_staging worker_staging

echo "==> Recreating backend_staging and worker_staging"
"${COMPOSE[@]}" up -d --no-deps backend_staging worker_staging

echo "==> Waiting for ${HEALTH_URL}"
healthy=0
for _ in $(seq 1 30); do
  if curl -fsS "${HEALTH_URL}" >/dev/null; then
    healthy=1
    break
  fi
  sleep 2
done

if [[ "${healthy}" != "1" ]]; then
  echo "!! Health check failed; rolling back to ${PREVIOUS}"
  if docker image inspect "${PREVIOUS}" >/dev/null 2>&1; then
    docker tag "${PREVIOUS}" "${STAGING_BACKEND_IMAGE}"
    "${COMPOSE[@]}" up -d --no-deps backend_staging worker_staging
  fi
  "${COMPOSE[@]}" logs --tail=40 backend_staging
  exit 1
fi

echo "==> Staging is up"
docker inspect --format '    {{index .RepoDigests 0}}' "${STAGING_BACKEND_IMAGE}" 2>/dev/null || true
docker image prune -f >/dev/null
REMOTE_SCRIPT
