"""Release guards must fail before migrations change an incompatible database."""
from pathlib import Path
import asyncio
import os
import shutil
import subprocess
import sys
import uuid

from alembic.config import Config
from alembic.util import CommandError
import pytest
from sqlalchemy import create_engine, inspect, text

from app.migrations import (
    MIGRATION_LOCK, check_database, load_graph, upgrade_database,
    run_database_command,
)


ROOT = Path(__file__).resolve().parents[1]


def test_graph_cli_does_not_load_application_settings():
    env = {**os.environ, "ENVIRONMENT": "production", "CAMS_ENV_FILE": os.devnull}
    result = subprocess.run(
        [sys.executable, "-m", "app.migrations", "graph"], cwd=ROOT,
        env=env, capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    assert "Migration graph valid" in result.stdout


@pytest.fixture
def migration_config(tmp_path):
    (tmp_path / "versions").mkdir()
    shutil.copyfile(ROOT / "alembic/env.py", tmp_path / "env.py")
    config = Config()
    config.set_main_option("script_location", str(tmp_path))
    return config


def revision(config, name, parent=None, body="pass"):
    path = Path(config.get_main_option("script_location")) / "versions" / f"{name}.py"
    path.write_text(
        f"from alembic import op\nimport sqlalchemy as sa\nrevision = {name!r}\n"
        f"down_revision = {parent!r}\n\ndef upgrade():\n"
        + "\n".join("    " + line for line in body.splitlines()) + "\n",
    )
    return path


@pytest.mark.parametrize("problem", ["missing", "multiple", "duplicate", "cycle", "empty"])
def test_rejects_invalid_release_graph(migration_config, problem):
    config = migration_config
    if problem == "missing":
        revision(config, "next", "absent")
    elif problem == "multiple":
        revision(config, "first")
        revision(config, "left", "first")
        revision(config, "right", "first")
    elif problem == "duplicate":
        path = revision(config, "first")
        path.with_name("duplicate.py").write_text(path.read_text())
    elif problem == "cycle":
        revision(config, "first", "second")
        revision(config, "second", "first")
    with pytest.raises(CommandError):
        load_graph(config)


def test_read_only_checks_and_missing_database_revision(migration_config):
    revision(migration_config, "first")
    revision(migration_config, "next", "first")
    graph = load_graph(migration_config)
    with create_engine("sqlite://").connect() as connection:
        assert check_database(connection, graph) == ()
        assert inspect(connection).get_table_names() == []
        with pytest.raises(CommandError, match="expected next"):
            check_database(connection, graph, require_head=True)
        connection.execute(text("CREATE TABLE alembic_version (version_num varchar(32))"))
        connection.execute(text("INSERT INTO alembic_version VALUES ('first')"))
        assert check_database(connection, graph) == ("first",)
        connection.execute(text("UPDATE alembic_version SET version_num='other_branch'"))
        with pytest.raises(CommandError, match="other_branch.*absent"):
            check_database(connection, graph)
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "other_branch"


def test_rejects_unversioned_existing_database(migration_config):
    revision(migration_config, "first")
    graph = load_graph(migration_config)
    with create_engine("sqlite://").connect() as connection:
        connection.execute(text("CREATE TABLE existing_data (id integer)"))
        with pytest.raises(CommandError, match="no Alembic revision"):
            check_database(connection, graph)


@pytest.fixture
def migration_connection(postgres_url):
    """Use a new schema in the suite's disposable database, never the app database."""
    schema = "migration_guard_" + uuid.uuid4().hex
    engine = create_engine(postgres_url.set(drivername="postgresql+psycopg2"))
    try:
        with engine.connect() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.commit()
            try:
                yield connection
            finally:
                connection.rollback()
                connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
                connection.commit()
    finally:
        engine.dispose()


def test_upgrade_shares_connection_handles_autocommit_and_is_repeatable(migration_config, migration_connection, monkeypatch):
    from app.core.config import settings

    encoded_url = "postgresql+asyncpg://test:percent%25password@localhost/unused"
    monkeypatch.setattr(settings, "DATABASE_URL", encoded_url)
    config, connection = migration_config, migration_connection
    revision(config, "first", body=(
        'op.execute("CREATE TYPE guard_status AS ENUM (\'OLD\')")\n'
        'op.execute("CREATE TABLE guard_data (status guard_status)")'
    ))
    revision(config, "next", "first", body=(
        'with op.get_context().autocommit_block():\n'
        '    op.execute("ALTER TYPE guard_status ADD VALUE \'NEW\'")\n'
        'op.execute("INSERT INTO guard_data VALUES (\'NEW\')")'
    ))
    graph = load_graph(config)
    upgrade_database(connection, config, graph)
    assert check_database(connection, graph, require_head=True) == ("next",)
    connection.commit()
    upgrade_database(connection, config, graph)
    assert connection.scalar(text("SELECT count(*) FROM guard_data")) == 1
    assert "connection" not in config.attributes
    assert config.get_main_option("sqlalchemy.url") == encoded_url


def test_upgrade_rejects_unknown_revision_before_ddl(migration_config, migration_connection):
    config, connection = migration_config, migration_connection
    revision(config, "first", body='op.execute("CREATE TABLE must_not_exist (id integer)")')
    connection.execute(text("CREATE TABLE alembic_version (version_num varchar(32))"))
    connection.execute(text("INSERT INTO alembic_version VALUES ('other_branch')"))
    connection.commit()
    with pytest.raises(CommandError, match="other_branch.*absent"):
        upgrade_database(connection, config, load_graph(config))
    assert "must_not_exist" not in inspect(connection).get_table_names()
    assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "other_branch"


def test_concurrent_upgrade_is_rejected(migration_config, migration_connection):
    config, connection = migration_config, migration_connection
    revision(config, "first")
    with connection.engine.connect() as other:
        other.execute(text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_LOCK})
        other.commit()
        try:
            with pytest.raises(CommandError, match="Another CAMS migration"):
                upgrade_database(connection, config, load_graph(config))
        finally:
            other.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK})
            other.commit()
    assert inspect(connection).get_table_names() == []


def test_async_runner_checks_upgrades_and_verifies_disposable_database(migration_config, monkeypatch):
    from app.core.config import settings
    from tests.database import temporary_postgres

    revision(migration_config, "first", body=(
        'op.execute("CREATE TYPE async_guard_status AS ENUM (\'OLD\')")\n'
        'op.execute("CREATE TABLE async_guard_data (status async_guard_status)")'
    ))
    revision(migration_config, "next", "first", body=(
        'with op.get_context().autocommit_block():\n'
        '    op.execute("ALTER TYPE async_guard_status ADD VALUE \'NEW\'")\n'
        'op.execute("INSERT INTO async_guard_data VALUES (\'NEW\')")'
    ))
    graph = load_graph(migration_config)
    with temporary_postgres() as url:
        monkeypatch.setattr(settings, "DATABASE_URL", url.render_as_string(hide_password=False))
        asyncio.run(run_database_command("check", migration_config, graph))
        with pytest.raises(CommandError, match="expected next"):
            asyncio.run(run_database_command("verify", migration_config, graph))
        asyncio.run(run_database_command("upgrade", migration_config, graph))
        asyncio.run(run_database_command("verify", migration_config, graph))
        asyncio.run(run_database_command("upgrade", migration_config, graph))
