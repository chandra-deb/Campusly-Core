#!/bin/bash
#
# CAMS Admin CLI Helper
# ======================
# Unified admin CLI for local, staging, and production environments.
#
# Usage:
#   # Development (local containers)
#   ./admin.sh org list
#   ./admin.sh org create "Tech Club"
#   ./admin.sh president assign --org-id 1 --student-email jane@uni.edu
#
#   # Staging environment
#   ./admin.sh --env staging org list
#
#   # Local development (without Docker)
#   ./admin.sh --local org list
#
#   # Show help
#   ./admin.sh --help
#
# Available Environments:
#   - dev      : Local development Docker containers (default)
#   - staging  : Staging Docker containers
#   - prod     : Production (requires direct DB access or remote setup)
#   - local    : Local venv (no Docker)
#

set -e

# Get the directory where this script is located
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

# Color codes for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Detect Docker Compose command (docker compose or docker-compose)
detect_docker_compose() {
    if command -v docker-compose &> /dev/null; then
        echo "docker-compose"
    elif command -v docker &> /dev/null && docker compose version &> /dev/null 2>&1; then
        echo "docker"  # Will use "docker compose" with space
    else
        return 1
    fi
}

DOCKER_CMD=$(detect_docker_compose)
if [ -z "$DOCKER_CMD" ]; then
    echo -e "${RED}Error: Docker or Docker Compose not found.${NC}"
    echo "Please install Docker with Docker Compose:"
    echo "  - Docker Desktop: https://www.docker.com/products/docker-desktop"
    echo "  - Docker Engine + Compose: https://docs.docker.com/engine/install/"
    exit 1
fi

# Use correct docker compose syntax
if [ "$DOCKER_CMD" = "docker" ]; then
    COMPOSE_CMD="docker compose"
else
    COMPOSE_CMD="docker-compose"
fi

# Default environment
ENVIRONMENT="dev"
USE_DOCKER=true

# Parse environment flag
if [[ "$1" == "--env" && -n "$2" ]]; then
    ENVIRONMENT="$2"
    shift 2
elif [[ "$1" == "--local" ]]; then
    USE_DOCKER=false
    shift
elif [[ "$1" == "--help" || "$1" == "-h" ]]; then
    cat << EOF
${BLUE}CAMS Admin CLI${NC}
================

USAGE:
  admin.sh [OPTIONS] [COMMAND]

OPTIONS:
  --env ENV           Set environment: dev, staging, prod, local (default: dev)
  --local             Use local Python venv instead of Docker
  --help, -h          Show this help message

EXAMPLES:
  # Development (Docker)
  ./admin.sh org list
  ./admin.sh org create "Tech Club"

  # Staging environment
  ./admin.sh --env staging org list
  ./admin.sh --env staging president assign --org-id 1 --student-email test@uni.edu

  # Local venv (no Docker)
  ./admin.sh --local org list

EOF
    exit 0
fi

# Function to run command locally (venv)
run_local() {
    if [[ ! -d "${SCRIPT_DIR}/.venv" ]]; then
        echo -e "${RED}Error: Virtual environment not found at ${SCRIPT_DIR}/.venv${NC}"
        exit 1
    fi
    exec "${SCRIPT_DIR}/.venv/bin/python" "${SCRIPT_DIR}/admin_cli.py" "$@"
}

# Function to run command in Docker container
run_docker() {
    local env=$1
    shift
    local service_name="backend"
    local compose_args=""
    local env_file=""
    local profile_arg=""

    case "$env" in
        dev)
            service_name="backend"
            compose_args="-f docker-compose.infra.yml -f docker-compose.yml"
            ;;
        staging)
            service_name="backend_staging"
            compose_args="-f docker-compose.infra.yml -f docker-compose.yml -f docker-compose.staging.yml"
            env_file="--env-file .env.staging"
            profile_arg="--profile staging"
            ;;
        prod)
            echo -e "${RED}Error: Production requires direct database access.${NC}"
            echo "For production, you need to:"
            echo "  1. Set DATABASE_URL to production database"
            echo "  2. Run: DATABASE_URL=... python admin_cli.py"
            exit 1
            ;;
        *)
            echo -e "${RED}Unknown environment: $env${NC}"
            echo "Valid options: dev, staging, prod, local"
            exit 1
            ;;
    esac

    # Check if Docker container is running
    if ! $COMPOSE_CMD $env_file $compose_args $profile_arg ps "$service_name" 2>/dev/null | grep -q "Up"; then
        echo -e "${YELLOW}Container '$service_name' is not running.${NC}"
        echo -e "${BLUE}Starting containers...${NC}"
        $COMPOSE_CMD $env_file $compose_args $profile_arg up -d --no-deps "$service_name" 2>/dev/null || true
        sleep 2
    fi

    # Run command in the container
    echo -e "${BLUE}Running admin CLI in ${env} environment (${service_name})...${NC}"
    $COMPOSE_CMD $env_file $compose_args $profile_arg exec -T "$service_name" python admin_cli.py "$@"
}

# Main execution
if [ $USE_DOCKER = true ]; then
    run_docker "$ENVIRONMENT" "$@"
else
    run_local "$@"
fi
