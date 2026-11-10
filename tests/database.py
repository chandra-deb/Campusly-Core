"""Disposable PostgreSQL for pytest; never use the application's DATABASE_URL."""

from contextlib import contextmanager
import os
import shutil
import subprocess
import time
import uuid

import psycopg2
from psycopg2 import sql
from sqlalchemy.engine import URL, make_url


def _docker(*args: str) -> str:
    result = subprocess.run(
        ["docker", *args], capture_output=True, text=True, timeout=180,
    )
    if result.returncode:
        raise RuntimeError(f"Docker test database operation failed: {result.stderr.strip()}")
    return result.stdout.strip()


@contextmanager
def temporary_postgres():
    """Create a unique database and drop it, including when setup/tests fail.

    By default also own a temporary PostgreSQL 15 container, with an ephemeral
    loopback port and no persistent volumes. CI may supply TEST_POSTGRES_ADMIN_URL
    for a dedicated server whose user has CREATEDB permission. Its existing
    databases are never used for tests or dropped.
    """
    container_name = None
    container_started = False
    database_name = f"cams_test_{uuid.uuid4().hex}"
    admin_connection = None
    database_created = False
    try:
        admin_url = os.environ.get("TEST_POSTGRES_ADMIN_URL")
        if admin_url:
            url = make_url(admin_url)
            if url.get_backend_name() != "postgresql":
                raise RuntimeError("TEST_POSTGRES_ADMIN_URL must be a PostgreSQL URL.")
        else:
            if not shutil.which("docker"):
                raise RuntimeError(
                    "Database tests require Docker, or TEST_POSTGRES_ADMIN_URL pointing "
                    "to a dedicated PostgreSQL server with CREATEDB permission."
                )
            container_name = f"cams-pytest-{uuid.uuid4().hex}"
            _docker(
                "run", "--detach", "--rm", "--name", container_name,
                "--publish", "127.0.0.1::5432",
                "--tmpfs", "/var/lib/postgresql/data",
                "--env", "POSTGRES_USER=cams_test",
                "--env", "POSTGRES_PASSWORD=cams_test",
                "postgres:15-alpine",
            )
            container_started = True
            port = int(_docker("port", container_name, "5432/tcp").rsplit(":", 1)[1])
            url = URL.create(
                "postgresql", username="cams_test", password="cams_test",
                host="127.0.0.1", port=port, database="postgres",
            )

        deadline = time.monotonic() + 30
        while True:
            try:
                admin_connection = psycopg2.connect(
                    url.set(drivername="postgresql").render_as_string(hide_password=False),
                    connect_timeout=2,
                )
                break
            except psycopg2.OperationalError:
                if time.monotonic() >= deadline:
                    raise RuntimeError(
                        "Test PostgreSQL was not ready within 30 seconds. Check Docker "
                        "or TEST_POSTGRES_ADMIN_URL; the application DATABASE_URL is ignored."
                    ) from None
                time.sleep(0.2)

        admin_connection.autocommit = True
        with admin_connection.cursor() as cursor:
            cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name)))
        database_created = True
        yield url.set(drivername="postgresql+asyncpg", database=database_name)
    finally:
        try:
            if admin_connection is not None:
                try:
                    if database_created:
                        with admin_connection.cursor() as cursor:
                            cursor.execute(
                                sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                                    sql.Identifier(database_name)
                                )
                            )
                finally:
                    admin_connection.close()
        finally:
            if container_started:
                _docker("rm", "--force", "--volumes", container_name)
