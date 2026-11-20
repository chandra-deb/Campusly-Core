"""Validate release migrations and upgrade using one locked connection.

Run with ``python -m app.migrations graph|check|upgrade|verify``.
``check`` and ``verify`` only read the database; neither runs Alembic env.py.
"""
import argparse
import asyncio
from dataclasses import dataclass
from pathlib import Path
import sys
import warnings

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.script.revision import RevisionError
from alembic.util import CommandError
from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool


ROOT = Path(__file__).resolve().parents[1]
MIGRATION_LOCK = 72418343


@dataclass(frozen=True)
class MigrationGraph:
    head: str
    revisions: frozenset[str]


def load_graph(config: Config) -> MigrationGraph:
    """Reject missing parents, duplicate revisions, cycles and multiple heads."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", UserWarning)
            scripts = ScriptDirectory.from_config(config)
            revisions = frozenset(revision.revision for revision in scripts.walk_revisions())
            heads = scripts.get_heads()
    except (CommandError, RevisionError, KeyError, UserWarning) as exc:
        raise CommandError(f"Invalid migration history: {exc}") from exc
    if len(heads) != 1:
        raise CommandError(
            f"Release images need exactly one migration head; found {heads}. "
            "Restore missing history or add a reviewed Alembic merge revision."
        )
    return MigrationGraph(heads[0], revisions)


def check_database(
    connection: Connection, graph: MigrationGraph, *, require_head: bool = False,
) -> tuple[str, ...]:
    """Check the database stamp without creating a version table or running DDL."""
    current = MigrationContext.configure(connection).get_current_heads()
    missing = set(current) - graph.revisions
    if missing:
        raise CommandError(
            f"Database revisions {sorted(missing)} are absent from this image. "
            "Deployment blocked: use an image containing the applied migrations, "
            "or recover their exact files and merge the histories. "
            "Do not stamp or downgrade the server as an automatic fix."
        )
    if not current:
        tables = set(inspect(connection).get_table_names()) - {"alembic_version"}
        if tables:
            raise CommandError(
                "Database contains tables but has no Alembic revision. "
                "Reconcile its schema and migration history before deploying."
            )
    if require_head and set(current) != {graph.head}:
        raise CommandError(
            f"Database is at {current or ('base',)}, expected {graph.head}. "
            "Run the release migration step before starting this service."
        )
    return current


def check_team_permissions(connection: Connection) -> None:
    """Fail fast when the runtime role cannot write team audit/receipt history.

    The migration owner is not necessarily the API/worker role. Without this
    check a missing grant surfaces as a 500 on the first team write instead of
    at deploy time. See ops/team-audit-permissions.sql.
    """
    from app.core.config import settings

    if connection.dialect.name != "postgresql" or not settings.TEAM_REGISTRATION_ENABLED:
        return
    sequences = (
        "team_waitlist_sequence", "team_registration_event_sequence",
        "activity_teams_id_seq", "activity_team_memberships_id_seq",
        "team_registration_requests_id_seq",
    )
    tables = (
        "activity_teams", "activity_team_memberships",
        "team_registration_events", "team_registration_requests",
    )
    missing = [
        f"USAGE ON SEQUENCE {name}" for name in sequences
        if not connection.scalar(text("SELECT has_sequence_privilege(current_user, :name, 'USAGE')"),
                                 {"name": name})
    ]
    missing += [
        "INSERT, UPDATE ON TABLE " + name for name in tables
        if not connection.scalar(text("SELECT has_table_privilege(current_user, :name, 'INSERT')"),
                                 {"name": name})
    ]
    if missing:
        raise CommandError(
            "Runtime role lacks team registration privileges: " + ", ".join(missing) +
            ". If the API/worker role differs from the migration owner, apply "
            "ops/team-audit-permissions.sql as the owner before enabling TEAM_REGISTRATION_ENABLED."
        )


def upgrade_database(connection: Connection, config: Config, graph: MigrationGraph) -> None:
    """Own the connection and keep a session lock across migration commits."""
    locked = False
    previous_connection = config.attributes.get("connection")
    try:
        if connection.dialect.name == "postgresql":
            locked = bool(connection.scalar(
                text("SELECT pg_try_advisory_lock(:key)"), {"key": MIGRATION_LOCK},
            ))
            connection.commit()
            if not locked:
                raise CommandError("Another CAMS migration is running; retry after it completes.")

        check_database(connection, graph)
        # End the read transaction so Alembic owns its migration transactions,
        # including migrations that need an autocommit block for PostgreSQL enums.
        connection.commit()
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
        check_database(connection, graph, require_head=True)
        connection.commit()
    finally:
        if previous_connection is None:
            config.attributes.pop("connection", None)
        else:
            config.attributes["connection"] = previous_connection
        if connection.in_transaction():
            connection.rollback()
        if locked:
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK})
            connection.commit()


async def run_database_command(action: str, config: Config, graph: MigrationGraph) -> None:
    # Graph checks work during image builds without loading application settings.
    from app.core.config import settings

    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            if action == "upgrade":
                await connection.run_sync(upgrade_database, config, graph)
            else:
                if connection.dialect.name == "postgresql":
                    await connection.execute(text("SET TRANSACTION READ ONLY"))
                current = await connection.run_sync(
                    lambda conn: check_database(conn, graph, require_head=action == "verify"),
                )
                if action == "verify":
                    await connection.run_sync(check_team_permissions)
                print(f"Database revision: {', '.join(current) or 'base'}; image head: {graph.head}")
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("graph", "check", "upgrade", "verify"))
    args = parser.parse_args()
    try:
        config = Config(str(ROOT / "alembic.ini"))
        graph = load_graph(config)
        if args.action == "graph":
            print(f"Migration graph valid: {len(graph.revisions)} revisions, head {graph.head}")
        else:
            asyncio.run(run_database_command(args.action, config, graph))
        return 0
    except CommandError as exc:
        print(f"Migration safety check failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
