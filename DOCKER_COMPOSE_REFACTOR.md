# Docker Compose Refactoring: Infrastructure Layer

## Overview
The docker-compose setup has been refactored to separate infrastructure (reverse proxy, networking) from application services.

### Architecture
- **`docker-compose.infra.yml`** - Infrastructure layer (Caddy, shared network)
- **`docker-compose.yml`** - Base services (postgres, redis, backend, worker)
- **`docker-compose.prod.yml`** - Production environment overrides
- **`docker-compose.staging.yml`** - Staging environment overrides
- **`docker-compose.dev.yml`** - Dev server overrides (backend + db + redis + worker)

## Usage

### Local Development (Default - No Caddy)
```bash
docker compose up -d
```
- Runs backend, postgres, redis, worker
- Direct access to services on localhost
- No reverse proxy needed
- Uses network defined in base `docker-compose.yml`

### Production Environment (Only)
```bash
docker compose -f docker-compose.infra.yml -f docker-compose.yml -f docker-compose.prod.yml up -d
```
- Includes Caddy reverse proxy on ports 80/443
- All traffic routed through Caddy
- Production environment variables applied

### Dev Environment (Only)
```bash
docker compose --env-file .env.dev -f docker-compose.infra.yml -f docker-compose.dev.yml --profile dev up -d
```
- Runs isolated dev backend/worker/db/redis services
- Routes `dev.nuistcams.me` to `backend_dev` via Caddy
- Keeps staging and production untouched

### Production + Staging Environment (Combined)
```bash
docker compose -f docker-compose.infra.yml -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.staging.yml --profile staging up -d
```
- Runs both production and staging services side-by-side
- Caddy routes traffic based on domain (nuistcams.me vs staging.nuistcams.me)
- Staging-specific environment variables applied to staging services

### Production + Staging + Dev Environment (Combined)
```bash
docker compose \
	-f docker-compose.infra.yml \
	-f docker-compose.yml \
	-f docker-compose.prod.yml \
	-f docker-compose.staging.yml \
	-f docker-compose.dev.yml \
	--profile staging \
	--profile dev \
	up -d
```
- Runs dev side-by-side without changing staging behavior
- Caddy routes `dev.nuistcams.me` to `backend_dev`
- Dev services use isolated `postgres_dev` and `redis_dev`

## Benefits of This Structure

| Concern | Before | After |
|---------|--------|-------|
| Caddy coupling | Tightly bound to prod | Independent infrastructure |
| Staging reverse proxy | Missing | Now included |
| Network definition | In base file | Centralized in infra |
| Code reuse | Caddy duplicated conceptually | Single source of truth |
| Environment switching | Less clear | Explicit file composition |

## Key Points

1. **Network**: The `cams_network` is now defined once in `docker-compose.infra.yml`
2. **Caddy**: Runs in the infra layer, routes to all application layers
3. **Composability**: Files are stacked together, not replacement-based
4. **Service Names**: Caddy can reach `backend_prod` (prod), `backend_staging` (staging), and `backend_dev` (dev) via aliases defined in environment files

## Verifying the Setup

```bash
# Check what services will start
docker compose -f docker-compose.infra.yml -f docker-compose.yml -f docker-compose.prod.yml config | grep "service:"

# Inspect network connectivity
docker network ls | grep cams
docker network inspect <network-name>
```
