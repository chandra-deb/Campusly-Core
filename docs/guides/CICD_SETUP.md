# CI/CD Setup (GitHub Actions + Azure VM)

This project uses branch-based deployment:
- `main` -> production deploy
- `staging` -> staging deploy

## Workflows
- `.github/workflows/ci.yml`
  - Runs on pull requests to `main` and `staging`
  - Runs tests and validates merged Docker Compose configs
- `.github/workflows/cd.yml`
  - Runs on push to `main` and `staging`
  - Builds and pushes backend image to GHCR
  - SSH deploys to the VM

## Required GitHub Secrets
Set these in repository settings: **Settings -> Secrets and variables -> Actions**

- `VM_HOST` - Public IP or hostname of your Azure VM
- `VM_USER` - SSH user on VM
- `VM_SSH_KEY` - Private key for SSH auth
- `VM_PORT` - SSH port (usually `22`)
- `VM_DEPLOY_PATH` - Absolute path to repo on VM (example: `/home/chandra/Projects/CAMS`)
- `GHCR_USERNAME` - GHCR username (often your GitHub username)
- `GHCR_PAT` - Personal Access Token with `read:packages` (VM pull) and optionally `write:packages`

## VM Prerequisites
- Docker + Docker Compose plugin installed
- Repo cloned at `VM_DEPLOY_PATH`
- `.env.prod` and `.env.staging` present and configured
- Caddy and compose files present

## Deployment Behavior
### Push to `main`
- Builds image: `ghcr.io/<owner>/<repo>-backend:prod`
- SSH to VM
- Checks out `main`
- Pulls and restarts production services:
  - `backend`, `worker`, `db`, `redis`, `frontend`, `caddy`
  - Compose command uses `--env-file .env.prod`

### Push to `staging`
- Builds image: `ghcr.io/<owner>/<repo>-backend:staging`
- SSH to VM
- Checks out `staging`
- Starts staging profile services:
  - `backend_staging`, `worker_staging`, `postgres_staging`, `redis_staging`, `frontend_staging`, `caddy`
  - Compose command uses `--env-file .env.prod` and staging services load `.env.staging` via `env_file`

## First-Time Verification
1. Push a small change to `staging`
2. Verify workflow success in GitHub Actions
3. On VM, run:
  - `docker compose --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.staging.yml --profile staging ps`
4. Check logs:
  - `docker compose --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml -f docker-compose.staging.yml --profile staging logs backend_staging --tail=100`

## Notes
- Staging basic auth is controlled in `Caddyfile` via env vars:
  - `STAGING_BASIC_AUTH_USER`
  - `STAGING_BASIC_AUTH_HASH`
- Keep prod and staging secrets different.
