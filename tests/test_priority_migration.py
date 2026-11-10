"""Exercise the new migration against an isolated PostgreSQL schema."""
import importlib.util
import uuid
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text


def test_priority_migration_upgrade_and_guarded_downgrade(postgres_url):
    path = Path(__file__).resolve().parents[1] / "alembic/versions/d41c82f790ab_shared_priority_allocation.py"
    spec = importlib.util.spec_from_file_location("priority_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    schema = "priority_migration_" + uuid.uuid4().hex
    engine = create_engine(postgres_url.set(drivername="postgresql+psycopg2"))
    try:
        with engine.connect() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.execute(text("CREATE TYPE registrationstatus AS ENUM ('REGISTERED', 'WITHDRAWN', 'CANCELLED')"))
            connection.execute(text("CREATE TABLE activities (id integer primary key)"))
            connection.execute(text("CREATE TABLE activity_registrations (id integer primary key, status registrationstatus)"))
            connection.execute(text("CREATE TABLE registration_waitlist (id integer primary key)"))
            connection.commit()
            context = MigrationContext.configure(connection)
            with context.begin_transaction(), Operations.context(context):
                migration.upgrade()
            columns = {column["name"] for column in inspect(connection).get_columns("activities", schema=schema)}
            assert {"priority_academic_levels", "priority_finalized_at"} <= columns
            connection.execute(text("INSERT INTO activities (id) VALUES (1)"))
            assert connection.execute(text("SELECT priority_academic_levels FROM activities")).scalar_one() == []
            connection.execute(text("INSERT INTO activity_registrations (id, status, ticket_number) VALUES (1, 'PENDING_PRIORITY', 7)"))
            connection.commit()
            # Downgrade must refuse to discard accepted applications.
            import pytest
            with pytest.raises(Exception, match="Reconcile priority applications"):
                with context.begin_transaction(), Operations.context(context):
                    migration.downgrade()
            connection.rollback()
            connection.execute(text("UPDATE activity_registrations SET status='REGISTERED'"))
            connection.commit()
            with context.begin_transaction(), Operations.context(context):
                migration.downgrade()
            columns = {column["name"] for column in inspect(connection).get_columns("activities", schema=schema)}
            assert "priority_academic_levels" not in columns
    finally:
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()
