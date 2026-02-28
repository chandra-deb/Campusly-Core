# The Hidden Traps of Docker Compose Overrides: A DevOps Debugging Journey

If you've ever stared at your terminal wondering why Docker Compose is trying to pull a `latest` image when you explicitly told it to deploy `staging`, you're not alone. 

Recently, while deploying the staging environment for the Campus Activity Management System (CAMS), I ran into a classic DevOps gotcha involving Docker Compose profiles, environment variable substitution, and private container registries. 

Here is a breakdown of the problem, why it happens, and how to fix it.

## The Setup

We have a standard multi-file Docker Compose setup:
- `docker-compose.yml`: The base configuration containing our core services (backend, database, redis, workers).
- `docker-compose.staging.yml`: The override file containing staging-specific configurations, using the `profiles: ["staging"]` directive.
- `.env.staging`: The environment file holding our staging secrets and image tags.

The deployment command looked like this:
```bash
docker compose --env-file .env.staging -f docker-compose.yml -f docker-compose.staging.yml --profile staging pull
```

## The Symptoms

When running the pull command on the staging server, two strange things happened:

1. **The Phantom `latest` Tag:** Docker attempted to pull `cams-backend:latest`, even though our staging override file explicitly referenced `ghcr.io/chandra-deb/cams-backend:staging`.
2. **The 403 Forbidden Error:** Docker failed to pull the staging images from GitHub Container Registry (GHCR) with a `403 Forbidden` error.

## Unpacking the Mystery

### Mystery 1: Why is it pulling `latest`?

In our base `docker-compose.yml`, the backend service was defined like this:
```yaml
services:
  backend:
    image: ${BACKEND_IMAGE:-cams-backend:latest}
```

When you run `docker compose` with multiple files, it merges them. **Crucially, services without a `profiles` directive are always included in the merged configuration.** 

Because our base `backend` service didn't have a profile, it was included alongside our `backend_staging` service. Since `.env.staging` didn't define `BACKEND_IMAGE`, Compose fell back to the default: `cams-backend:latest`. 

**The Fix:**
There are two ways to solve this:
1. **Add Profiles to Base Services:** Add `profiles: ["infra"]` (or similar) to the base services so they don't automatically start unless explicitly requested.
2. **Explicit Environment Variables:** Define the base variables in your `.env.staging` file so that even if the base service is evaluated, it points to the correct image:
   ```dotenv
   BACKEND_IMAGE=ghcr.io/chandra-deb/cams-backend:staging
   FRONTEND_IMAGE=ghcr.io/chandra-deb/cams-frontend:staging
   ```

### Mystery 2: The 403 Forbidden Error on GHCR

The second issue was a classic authentication failure:
```text
Error response from daemon: unknown: failed to resolve reference "ghcr.io/chandra-deb/cams-frontend:staging": unexpected status from HEAD request to https://ghcr.io/v2/chandra-deb/cams-frontend/manifests/staging: 403 Forbidden
```

Even though the images were hosted on GHCR, the server's Docker daemon wasn't authenticated to pull private packages. 

**The Fix:**
You must authenticate the server's Docker client using a GitHub Personal Access Token (PAT) that has the `read:packages` scope.

```bash
export GHCR_USER="your-github-username"
export GHCR_PAT="your-personal-access-token"

echo "$GHCR_PAT" | docker login ghcr.io -u "$GHCR_USER" --password-stdin
```
*Note: Never use your actual GitHub password for this; always use a PAT.*

## Key Takeaways for DevOps Engineers

1. **Understand Compose Merging:** When using multiple `-f` flags, remember that unprofiled services in the base file are *always* included. Use `docker compose config` to preview the final merged configuration before running `up` or `pull`.
2. **Variable Substitution Scope:** The `env_file` directive inside a `docker-compose.yml` service only injects variables *into the container at runtime*. It does **not** substitute variables in the `docker-compose.yml` file itself. For substitution, you must use the `--env-file` CLI flag or export the variables in your shell.
3. **Registry Authentication:** Always ensure your deployment servers are authenticated to your private registries, and verify that your tokens have the correct scopes (`read:packages` for GHCR).

By understanding how Docker Compose merges files and handles variable substitution, you can avoid these phantom image pulls and keep your deployments clean and predictable.
