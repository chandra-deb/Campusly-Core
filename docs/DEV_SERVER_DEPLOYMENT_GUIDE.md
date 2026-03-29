# Dev Server Deployment Guide

This guide is for deploying a dedicated development API server for frontend collaboration at `dev.nuistcams.me`.

## What This Setup Does

- Uses a dedicated dev backend image tag: `ghcr.io/chandra-deb/cams-backend:dev`
- Runs isolated dev services: `backend_dev`, `worker_dev`, `postgres_dev`, `redis_dev`
- Routes traffic with Caddy:
  - `https://dev.nuistcams.me/api/*` -> FastAPI dev backend
  - `https://dev.nuistcams.me/docs` -> Swagger UI
  - `https://dev.nuistcams.me/redoc` -> ReDoc
  - `https://dev.nuistcams.me/openapi.json` -> OpenAPI spec

## 1. Build and Push Dev Image to GHCR

### Option A: Automatic (recommended)

Push to the `dev` branch. GitHub Actions builds and pushes:

- `ghcr.io/chandra-deb/cams-backend:dev`
- `ghcr.io/chandra-deb/cams-backend:sha-<shortsha>`

Workflow file: `.github/workflows/cd.yml`

### Option B: Manual push from local machine

```bash
# From project root
export IMAGE=ghcr.io/chandra-deb/cams-backend:dev

docker build -t "$IMAGE" .
echo "$GHCR_PAT" | docker login ghcr.io -u chandra-deb --password-stdin
docker push "$IMAGE"
```

Required PAT scopes:
- `write:packages` for pushing
- `read:packages` for pulling

## 2. Prepare Dev Server

```bash
# On server
cd /path/to/CAMS
cp .env.dev.example .env.dev
```

Edit `.env.dev` and set at least:

- `DEV_BACKEND_IMAGE=ghcr.io/chandra-deb/cams-backend:dev`
- `DEV_POSTGRES_PASSWORD=<strong-password>`
- `SECRET_KEY=<strong-random-secret>`
- `ALLOWED_ORIGINS=https://dev.nuistcams.me`

Also ensure DNS points to this server:

- `A` record for `dev.nuistcams.me` -> server public IP

## 3. Pull and Start Dev Stack

### One-command deployment (recommended)

```bash
./scripts/deploy-dev.sh
```

How auth works now:

- The script first tries `docker compose pull` directly.
- If you already ran `docker login ghcr.io`, it will just work.
- If pull fails due to private image auth, it prompts for GHCR username/PAT, logs in, retries pull, and offers to save credentials to `~/.bashrc`.

Optional flags:

```bash
./scripts/deploy-dev.sh --no-login
./scripts/deploy-dev.sh --skip-pull
./scripts/deploy-dev.sh --logs
./scripts/deploy-dev.sh --down
./scripts/deploy-dev.sh --down --down-volumes
```

Set `GHCR_PAT` only for non-interactive/automation usage:

```bash
export GHCR_PAT=<your-ghcr-token>
./scripts/deploy-dev.sh
```

### Manual commands (equivalent)

```bash
# Login once (or when token rotates)
echo "$GHCR_PAT" | docker login ghcr.io -u chandra-deb --password-stdin

# Pull latest dev image and start services
docker compose --env-file .env.dev \
  -f docker-compose.infra.yml \
  -f docker-compose.dev.yml \
  --profile dev pull

docker compose --env-file .env.dev \
  -f docker-compose.infra.yml \
  -f docker-compose.dev.yml \
  --profile dev up -d
```

## 4. Verify

```bash
docker compose --env-file .env.dev \
  -f docker-compose.infra.yml \
  -f docker-compose.dev.yml \
  --profile dev ps
```

Check endpoints:

- `https://dev.nuistcams.me/api/`
- `https://dev.nuistcams.me/docs`
- `https://dev.nuistcams.me/redoc`
- `https://dev.nuistcams.me/openapi.json`

## 5. Update Workflow (Pull New Image and Restart)

```bash
docker compose --env-file .env.dev \
  -f docker-compose.infra.yml \
  -f docker-compose.dev.yml \
  --profile dev pull backend_dev worker_dev

docker compose --env-file .env.dev \
  -f docker-compose.infra.yml \
  -f docker-compose.dev.yml \
  --profile dev up -d backend_dev worker_dev
```

## 6. Stop Dev Server

Stop and remove dev containers:

```bash
./scripts/deploy-dev.sh --down
```

Stop and remove containers plus dev data volumes (full dev reset):

```bash
./scripts/deploy-dev.sh --down --down-volumes
```

Manual equivalent:

```bash
docker compose --env-file .env.dev \
  -f docker-compose.infra.yml \
  -f docker-compose.dev.yml \
  --profile dev down --remove-orphans
```

With volume cleanup:

```bash
docker compose --env-file .env.dev \
  -f docker-compose.infra.yml \
  -f docker-compose.dev.yml \
  --profile dev down -v --remove-orphans
```

## 7. Logs and Troubleshooting

```bash
# All dev services
docker compose --env-file .env.dev \
  -f docker-compose.infra.yml \
  -f docker-compose.dev.yml \
  --profile dev logs -f

# Backend only
docker compose --env-file .env.dev \
  -f docker-compose.infra.yml \
  -f docker-compose.dev.yml \
  --profile dev logs -f backend_dev

# Caddy only
docker compose --env-file .env.dev \
  -f docker-compose.infra.yml \
  -f docker-compose.dev.yml \
  --profile dev logs -f caddy
```
