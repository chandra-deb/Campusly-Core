# Docker Compose Refactoring: Infrastructure Layer

## Overview
The docker-compose setup has been refactored to separate infrastructure (reverse proxy, networking) from application services.

### Architecture
- **`docker-compose.infra.yml`** - Infrastructure layer (Caddy, shared network)
- **`docker-compose.yml`** - Base services (postgres, redis, backend, worker)
- **`docker-compose.prod.yml`** - Production environment overrides
- **`docker-compose.staging.yml`** - Staging environment overrides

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

### Production + Staging Environment (Combined)
```bash
docker compose -f docker-compose.infra.yml -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.staging.yml --profile staging up -d
```
- Runs both production and staging services side-by-side
- Caddy routes traffic based on domain (nuistcams.me vs staging.nuistcams.me)
- Staging-specific environment variables applied to staging services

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
4. **Service Names**: Caddy can reach `backend_prod` (prod) or backend services in staging via aliases defined in respective compose files

## Verifying the Setup

```bash
# Check what services will start
docker compose -f docker-compose.infra.yml -f docker-compose.yml -f docker-compose.prod.yml config | grep "service:"

# Inspect network connectivity
docker network ls | grep cams
docker network inspect <network-name>
```
