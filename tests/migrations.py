"""Run the real Alembic environment on an explicitly supplied test connection."""
from pathlib import Path
from alembic import command
from alembic.config import Config

ROOT = Path(__file__).resolve().parents[1]


def migration_config(connection):
    config = Config(str(ROOT / 'alembic.ini'))
    config.set_main_option('script_location', str(ROOT / 'alembic'))
    config.attributes['connection'] = connection
    return config


def migrate(connection, revision='head'):
    command.upgrade(migration_config(connection), revision)


def downgrade(connection, revision):
    command.downgrade(migration_config(connection), revision)
