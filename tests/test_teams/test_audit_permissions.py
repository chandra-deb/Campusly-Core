"""Exercise the operations grant template with an actual non-owner role."""
from pathlib import Path
from uuid import uuid4
import pytest
from sqlalchemy import create_engine, text
from tests.migrations import migrate


def test_runtime_role_can_append_and_read_but_cannot_modify_audit(postgres_url):
    engine=create_engine(postgres_url.set(drivername='postgresql+psycopg2'))
    schema='team_roles_'+uuid4().hex
    role='team_runtime_'+uuid4().hex
    script=(Path(__file__).resolve().parents[2]/'ops/team-audit-permissions.sql').read_text()
    try:
        with engine.connect() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.execute(text(f'CREATE ROLE "{role}" NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT'))
            owner=connection.execute(text('SELECT current_user')).scalar_one()
            quote=connection.dialect.identifier_preparer.quote
            connection.exec_driver_sql(f'GRANT {quote(role)} TO {quote(owner)}')

            connection.commit()
            migrate(connection)
            connection.execute(text(f'GRANT USAGE ON SCHEMA "{schema}" TO "{role}"'))
            # The template contains only trusted SQL; quote the generated role
            # exactly as psql's :"runtime_role" identifier interpolation does.
            connection.exec_driver_sql(script.replace(':"runtime_role"', '"'+role+'"'))
            connection.commit()
            connection.execute(text(f'SET ROLE "{role}"'))
            privileges=connection.execute(text('''SELECT
                has_table_privilege(current_user,'team_registration_events','SELECT'),
                has_table_privilege(current_user,'team_registration_events','INSERT'),
                has_table_privilege(current_user,'team_registration_events','UPDATE'),
                has_table_privilege(current_user,'team_registration_events','DELETE'),
                has_table_privilege(current_user,'team_registration_events','TRUNCATE'),
                has_sequence_privilege(current_user,'team_registration_event_sequence','USAGE')''')).one()
            assert privileges==(True,True,False,False,False,True)
            assert connection.execute(text("SELECT has_table_privilege(current_user,'activity_teams','INSERT'), has_table_privilege(current_user,'activity_teams','UPDATE'), has_table_privilege(current_user,'activity_team_memberships','UPDATE'), has_table_privilege(current_user,'team_registration_requests','INSERT'), has_sequence_privilege(current_user,'team_waitlist_sequence','USAGE'), has_table_privilege(current_user,'alembic_version','SELECT')")).one()==(True,True,True,True,True,True)
            assert not connection.execute(text("SELECT has_table_privilege(current_user,'activity_team_memberships','DELETE')")).scalar_one()

            connection.commit()
            for operation in ['UPDATE team_registration_events SET reason=reason','DELETE FROM team_registration_events','TRUNCATE team_registration_events']:
                with pytest.raises(Exception,match='permission denied'):
                    connection.execute(text(operation))
                connection.rollback()
            connection.execute(text('RESET ROLE'))
            connection.commit()
    finally:
        with engine.begin() as connection:
            connection.execute(text('RESET ROLE'))
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            connection.execute(text(f'DROP ROLE IF EXISTS "{role}"'))
        engine.dispose()
