#!/usr/bin/env bash
# Deploy or update the dev server stack in one command.
# Usage: ./scripts/deploy-dev.sh [--no-login] [--skip-pull] [--logs] [--down] [--down-volumes]

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

ENV_FILE=".env.dev"
ENV_TEMPLATE=".env.dev.example"
COMPOSE_FILES=(-f docker-compose.infra.yml -f docker-compose.dev.yml)
PROFILE_ARGS=(--profile dev)

NO_LOGIN=0
SKIP_PULL=0
SHOW_LOGS=0
DO_DOWN=0
DOWN_VOLUMES=0

usage() {
        cat <<'EOF'
Usage: ./scripts/deploy-dev.sh [options]

Options:
    --no-login    Do not attempt docker login fallback if pull fails
    --skip-pull   Skip pulling images and just run compose up
    --logs        Follow logs after deployment
    --down        Stop and remove the dev stack containers
    --down-volumes  Use with --down to also remove dev volumes (data reset)
    -h, --help    Show this help message

Environment variables:
    GHCR_PAT      Optional PAT for non-interactive ghcr.io login
    GHCR_USER     GHCR username (default: chandra-deb)
EOF
}

detect_compose() {
    if command -v docker-compose >/dev/null 2>&1; then
        COMPOSE_CMD=(docker-compose)
        return
    fi

    if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
        COMPOSE_CMD=(docker compose)
        return
    fi

    echo "Error: docker compose is not available."
    exit 1
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --no-login)
            NO_LOGIN=1
            ;;
        --skip-pull)
            SKIP_PULL=1
            ;;
        --logs)
            SHOW_LOGS=1
            ;;
        --down)
            DO_DOWN=1
            ;;
        --down-volumes)
            DOWN_VOLUMES=1
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1"
            usage
            exit 1
            ;;
    esac
    shift
done

cd "$ROOT_DIR"
detect_compose

if [[ ! -f "$ENV_FILE" ]]; then
    if [[ -f "$ENV_TEMPLATE" ]]; then
        cp "$ENV_TEMPLATE" "$ENV_FILE"
        echo "Created $ENV_FILE from template."
        echo "Please edit $ENV_FILE with real secrets, then run this script again."
        exit 1
    fi

    echo "Error: $ENV_FILE not found and template $ENV_TEMPLATE is missing."
    exit 1
fi

run_compose() {
    "${COMPOSE_CMD[@]}" --env-file "$ENV_FILE" "${COMPOSE_FILES[@]}" "${PROFILE_ARGS[@]}" "$@"
}

if [[ $DOWN_VOLUMES -eq 1 && $DO_DOWN -eq 0 ]]; then
    echo "--down-volumes can only be used together with --down"
    exit 1
fi

if [[ $DO_DOWN -eq 1 ]]; then
    echo "Stopping/removing dev stack"
    if [[ $DOWN_VOLUMES -eq 1 ]]; then
        run_compose down -v --remove-orphans
        echo "Dev stack removed, including volumes."
    else
        run_compose down --remove-orphans
        echo "Dev stack removed."
    fi
    exit 0
fi

upsert_bashrc_export() {
    local key="$1"
    local value="$2"
    local bashrc="${HOME}/.bashrc"
    local escaped

    printf -v escaped "%q" "$value"
    touch "$bashrc"

    if grep -q "^export ${key}=" "$bashrc"; then
        sed -i "s|^export ${key}=.*$|export ${key}=${escaped}|" "$bashrc"
    else
        printf "\nexport %s=%s\n" "$key" "$escaped" >> "$bashrc"
    fi
}

persist_ghcr_to_bashrc() {
    local answer="Y"

    if [[ -t 0 ]]; then
        read -r -p "Persist GHCR_PAT and GHCR_USER in ~/.bashrc for future deploys? [Y/n]: " answer
    fi

    if [[ -z "$answer" || "$answer" =~ ^[Yy]$ ]]; then
        upsert_bashrc_export "GHCR_USER" "$GHCR_USER"
        upsert_bashrc_export "GHCR_PAT" "$GHCR_PAT"
        echo "Saved GHCR_USER and GHCR_PAT in ~/.bashrc"
        echo "Run 'source ~/.bashrc' or open a new shell to load them."
    fi
}

login_if_needed() {
    GHCR_USER="${GHCR_USER:-chandra-deb}"
    GHCR_PAT="${GHCR_PAT:-}"

    if [[ -z "$GHCR_PAT" ]]; then
        if [[ ! -t 0 ]]; then
            echo "Image pull needs authentication but no interactive terminal is available."
            echo "Export GHCR_PAT and rerun, or run docker login ghcr.io manually first."
            return 1
        fi

        read -r -p "GHCR username [${GHCR_USER}]: " input_user
        GHCR_USER="${input_user:-$GHCR_USER}"
        read -r -s -p "Enter GHCR PAT (needs read:packages): " GHCR_PAT
        echo
    fi

    echo "Logging into ghcr.io as ${GHCR_USER}"
    echo "$GHCR_PAT" | docker login ghcr.io -u "$GHCR_USER" --password-stdin
    export GHCR_USER GHCR_PAT
    persist_ghcr_to_bashrc
}

if [[ $SKIP_PULL -eq 0 ]]; then
    echo "Pulling latest images for backend_dev, worker_dev, and evaluation_worker_dev"

    if ! run_compose pull backend_dev worker_dev evaluation_worker_dev; then
        if [[ $NO_LOGIN -eq 1 ]]; then
            echo "Pull failed and --no-login is enabled."
            exit 1
        fi

        echo "Initial pull failed, likely due to missing GHCR auth."
        login_if_needed
        echo "Retrying pull after login"
        run_compose pull backend_dev worker_dev evaluation_worker_dev
    fi
fi

echo "Starting/updating dev stack"
run_compose up -d

echo "Current service status"
run_compose ps

echo "Dev endpoints"
echo "- https://dev.nuistcams.me/api/"
echo "- https://dev.nuistcams.me/docs"
echo "- https://dev.nuistcams.me/redoc"
echo "- https://dev.nuistcams.me/openapi.json"

if [[ $SHOW_LOGS -eq 1 ]]; then
    run_compose logs -f
fi
