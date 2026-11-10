# Database migration releases

A database keeps its Alembic revision when code changes branches. Every release
image must contain the exact migrations already applied to its target database.
Use separate databases/Compose projects for experimental branches; do not migrate
a shared staging or production database from a feature branch.

## Release checks

- CI rejects edits and deletions of existing migration files relative to the PR
  base or the previous release-branch commit. Add new migrations instead.
- Image builds reject missing parents, duplicate revision IDs and multiple heads.
  Merge concurrent migration histories with a reviewed `alembic merge` revision.
- Publishing with `scripts/deploy-local.sh` requires committed migration files
  and a `main` or `staging` checkout, matching the CD workflow's release branches.
  `--push-only` also checks the existing image's commit label against the checkout.
  `--build-only` still supports local work in progress.
- Server preflight reads the database revision using the candidate image before
  replacing the backend or worker. An unknown revision blocks deployment while
  the running services remain in place.
- The server helper backs up PostgreSQL, validates the archive, then applies
  migrations using a PostgreSQL session advisory lock. The lock survives enum
  migrations' autocommit blocks. A second migration runner exits and can be retried.
- Workers verify the database is at their image's head before processing jobs.

The checks validate migration history and revision compatibility. They cannot prove
that arbitrary migration SQL is correct, that manually changed schema matches its
stamp, or that old application code tolerates new schema. Test migration SQL on a
restored database and use compatible, additive changes while old services run.
Alembic's [connection sharing and async guidance](https://alembic.sqlalchemy.org/en/latest/cookbook.html#using-asyncio-with-alembic)
and [autocommit transaction guidance](https://alembic.sqlalchemy.org/en/latest/api/runtime.html#alembic.runtime.migration.MigrationContext.autocommit_block)
describe the connection and per-migration transaction setup used by the runner.

## Deploy on a server

Run from the CAMS directory with its existing environment files and database/cache
services running. Explicit Compose files avoid the development override that mounts
local source code. Use the same immutable backend image for backend and worker:

```bash
bash scripts/deploy-server.sh staging ghcr.io/chandra-deb/cams-backend:sha-abcdef0
bash scripts/deploy-server.sh production ghcr.io/chandra-deb/cams-backend@sha256:IMAGE_DIGEST
```

Set `HEALTH_URL` to check a particular endpoint. Staging defaults to host port 8001;
production checks port 8000 inside the backend container without requiring a host
port mapping. Set `BACKUP_DIR` to a durable directory with enough
space; its default is `./backups/database`. Restrict access and arrange backup
retention and off-server copies for your environment. The helper does not prune
backups or automatically restore/downgrade a database.

`scripts/deploy-local.sh --deploy` sends this helper to staging over SSH and deploys
the immutable image it just published. Copy the updated helper/Compose files to
production before using the production command. Changes in this checkout do not
change any running server until deployed.

## Inspect a candidate without changing schema

For staging, use the actual candidate image reference:

```bash
export STAGING_BACKEND_IMAGE=ghcr.io/chandra-deb/cams-backend:sha-abcdef0
docker compose -f docker-compose.infra.yml -f docker-compose.staging.yml --profile staging \
  run --rm --no-deps --entrypoint python backend_staging -m app.migrations check
```

The module also provides `graph` (no database connection), `upgrade` (check and
apply migrations), and `verify` (require the exact image head). Normal container
startup uses the guarded upgrade as a fallback, but direct `compose up` replaces
containers before its startup checks. Use the server helper for deployments.

## If preflight rejects a revision

Find the applied migration in Git history or the deployed image. Restore the exact
revision file and its ancestors in the candidate, then merge migration heads if
both histories must be retained. Preserve these files even if the feature code is
removed. A database downgrade or backup restore is a separate, reviewed operation
with its own data-loss assessment. Never use `alembic stamp head`, delete the
version row, or reset the database volume to bypass a deployment failure.

If a health check fails after migration, automatic image rollback is allowed only
when the previous image can verify the database is at its own head. Otherwise the
helper stops and reports the backup location; choose a forward fix or an explicit
recovery plan. An image rollback does not undo a schema migration.
