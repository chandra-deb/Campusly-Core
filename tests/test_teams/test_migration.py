"""Release checks against the real migration chain and the model contract."""
from datetime import datetime, timezone
from uuid import uuid4
import pytest
from sqlalchemy import create_engine, text, MetaData, Table
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlmodel import SQLModel
from app.models import User, Student, Organization, Activity, ActivityRegistration
from app.models.team_registration import TeamRegistrationEvent
from tests.migrations import migrate, downgrade, migration_config

TEAM_TABLES = {'activity_teams', 'activity_team_memberships', 'team_registration_events', 'team_registration_requests'}
TEAM_COLUMNS = {
    'activities': {'registration_mode', 'team_size_min', 'team_size_max', 'max_teams', 'max_waitlisted_teams',
                   'team_grace_seconds', 'team_boundary_resolved_at', 'team_boundary_effective_at'},
    'activity_registrations': {'team_id'},
}


def include_team_object(obj, name, kind, reflected, compare_to):
    if kind == 'table':
        return name in TEAM_TABLES or name in TEAM_COLUMNS
    table = getattr(obj, 'table', None)
    if table is None:
        return True
    return table.name in TEAM_TABLES or name in TEAM_COLUMNS.get(table.name, set()) or 'team' in (name or '')


def insert_model(connection, model):
    # Reflect the actual previous-head table; current models may contain columns
    # that do not exist yet. No model metadata creates the deployed test schema.
    table = Table(model.__tablename__, MetaData(), autoload_with=connection)
    values = {key:value for key,value in model.model_dump().items() if key in table.c}
    connection.execute(table.insert().values(**values))


def seed_individual_history(connection):
    insert_model(connection, User(id='migration-user', email='migration@example.com',password_hash='unused',name='Existing student',user_type='STUDENT'))
    insert_model(connection, Organization(id=1,name='Existing organization',created_by='migration-user'))
    insert_model(connection, Student(id=1,user_id='migration-user',student_id='MIGRATION01',department='CST',year=2))
    insert_model(connection, Activity(id=1,org_id=1,created_by='migration-user',title='Existing individual event',type='GENERAL',status='PUBLISHED',max_participants=30))
    insert_model(connection, ActivityRegistration(id=1,activity_id=1,student_id=1,status='REGISTERED'))


def catalog(connection, schema):
    connection.execute(text(f'SET search_path TO "{schema}"'))
    checks = connection.execute(text('''SELECT c.relname, con.conname, pg_get_constraintdef(con.oid)
        FROM pg_constraint con JOIN pg_class c ON c.oid=con.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname=:schema'''), {'schema':schema}).all()
    checks = {(table,name):definition for table,name,definition in checks if table in TEAM_TABLES or 'team' in name or name == 'ck_activity_registration_mode'}
    indexes = connection.execute(text('SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname=:schema'),{'schema':schema}).all()
    indexes = {(table,name):definition.replace(f'{schema}.','') for table,name,definition in indexes if table in TEAM_TABLES or 'team' in name}
    triggers = connection.execute(text('''SELECT c.relname,t.tgname,pg_get_triggerdef(t.oid),t.tgenabled
        FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname=:schema AND NOT t.tgisinternal AND t.tgname LIKE 'team_%' '''),{'schema':schema}).all()
    triggers = {(table,name):(definition.replace(f'{schema}.',''),enabled) for table,name,definition,enabled in triggers}
    functions = connection.execute(text('''SELECT p.proname,p.prosrc FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname=:schema AND p.proname IN ('check_team_invariants','protect_team_audit')'''),{'schema':schema}).all()
    sequences = set(connection.execute(text("SELECT sequencename FROM pg_sequences WHERE schemaname=:schema AND sequencename IN ('team_waitlist_sequence','team_registration_event_sequence')"),{'schema':schema}).scalars())
    return checks,indexes,triggers,dict(functions),sequences


@pytest.mark.parametrize('upgrade_existing', [False, True], ids=['fresh-head', 'previous-head-with-history'])
def test_real_alembic_chain_matches_team_models(postgres_url, upgrade_existing):
    engine = create_engine(postgres_url.set(drivername='postgresql+psycopg2'))
    deployed, expected = 'team_deployed_'+uuid4().hex, 'team_expected_'+uuid4().hex
    try:
        with engine.connect() as connection:
            connection.execute(text(f'CREATE SCHEMA "{deployed}"'))
            connection.execute(text(f'SET search_path TO "{deployed}"'))
            connection.commit()
            if upgrade_existing:
                migrate(connection,'f24a7b9c103e')
                seed_individual_history(connection)
                before = connection.execute(text('SELECT id,activity_id,student_id,status,registered_at FROM activity_registrations')).one()
                connection.commit()
            migrate(connection)
            scripts = ScriptDirectory.from_config(migration_config(connection))
            head = scripts.get_current_head()
            assert MigrationContext.configure(connection).get_current_revision() == head
            assert 'b5e9f2a4c7d1' in {revision.revision for revision in scripts.walk_revisions()}
            if upgrade_existing:
                assert connection.execute(text('SELECT id,activity_id,student_id,status,registered_at FROM activity_registrations')).one() == before
                assert connection.execute(text('SELECT registration_mode FROM activities')).scalar_one() == 'INDIVIDUAL'
                assert connection.execute(text('SELECT team_id FROM activity_registrations')).scalar_one() is None
                assert connection.execute(text('SELECT entry_mode FROM activities')).scalar_one() == 'REGISTERED'
                assert connection.execute(text('SELECT source FROM activity_registrations')).scalar_one() == 'REGISTRATION'
            # Alembic's full autogenerate comparison issues `json = json` for
            # pre-existing JSON columns, which PostgreSQL rejects; scope the
            # comparison to team objects and compare the whole catalog below.
            context = MigrationContext.configure(connection, opts={'include_object':include_team_object, 'compare_type':True, 'compare_server_default':True})
            assert compare_metadata(context,SQLModel.metadata) == []
            actual_catalog = catalog(connection,deployed)
            connection.commit()
            # Metadata is used only as an independent catalog reference. All
            # application/HTTP/concurrency fixtures run on migrated databases.
            connection.execute(text(f'CREATE SCHEMA "{expected}"'))
            connection.execute(text(f'SET search_path TO "{expected}"'))
            SQLModel.metadata.create_all(connection)
            assert catalog(connection,expected) == actual_catalog
    finally:
        with engine.begin() as connection:
            for schema in [deployed,expected]:
                connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()


def test_walk_in_migration_rollback_preserves_mode_history(postgres_url):
    engine = create_engine(postgres_url.set(drivername="postgresql+psycopg2"))
    schema = f"walk_in_upgrade_{uuid4().hex}"
    previous = "b5e9f2a4c7d1"
    try:
        with engine.connect() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.commit()
            migrate(connection, previous)
            seed_individual_history(connection)
            connection.commit()
            migrate(connection)
            assert connection.execute(text("SELECT entry_mode FROM activities")).scalar_one() == "REGISTERED"
            assert connection.execute(text("SELECT source FROM activity_registrations")).scalar_one() == "REGISTRATION"
            connection.commit()
            downgrade(connection, previous)
            assert MigrationContext.configure(connection).get_current_revision() == previous
            connection.commit()
            migrate(connection)
            connection.execute(text("UPDATE activities SET entry_mode = 'WALK_IN', max_participants = NULL"))
            connection.execute(text("UPDATE activity_registrations SET source = 'WALK_IN'"))
            connection.commit()
            with pytest.raises(Exception, match="Retain walk-in activity and attendance history"):
                downgrade(connection, previous)
            connection.rollback()
            assert connection.execute(text("SELECT entry_mode FROM activities")).scalar_one() == "WALK_IN"
            assert connection.execute(text("SELECT source FROM activity_registrations")).scalar_one() == "WALK_IN"
    finally:
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()


def test_audit_sequence_upgrade_preserves_history_and_immutability(postgres_url):
    engine=create_engine(postgres_url.set(drivername='postgresql+psycopg2'))
    schema='team_audit_upgrade_'+uuid4().hex
    try:
        with engine.connect() as connection:
            connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            connection.execute(text(f'SET search_path TO "{schema}"'))
            connection.commit()
            migrate(connection,'e81f0ac2d903')
            seed_individual_history(connection)
            at=datetime.now(timezone.utc)
            for event_id in ['old-b','old-a']:
                insert_model(connection,TeamRegistrationEvent(id=event_id,activity_id=1,team_id=None,event_type='EXISTING',
                    actor_snapshot={'origin':'migration-test'},before_state={},after_state={},effective_at=at,recorded_at=at))
            historical = connection.execute(text('SELECT to_jsonb(e) FROM team_registration_events e ORDER BY id')).scalars().all()
            connection.commit()
            migrate(connection)
            assert connection.execute(text("SELECT to_jsonb(e)-'event_sequence' FROM team_registration_events e ORDER BY id")).scalars().all() == historical
            rows=connection.execute(text('SELECT id,event_sequence FROM team_registration_events ORDER BY event_sequence')).all()
            assert rows==[('old-a',1),('old-b',2)]
            connection.commit()
            with pytest.raises(Exception,match='append-only'):
                connection.execute(text("DELETE FROM team_registration_events WHERE id='old-a'"))
            connection.rollback()
            assert connection.execute(text("SELECT nextval('team_registration_event_sequence')")).scalar_one()==3
            connection.commit()
            with pytest.raises(Exception,match='Retain ordered team audit history'):
                downgrade(connection,'e81f0ac2d903')
            connection.rollback()
            # The downgrade to e81f0 is rejected by f271's history guard after
            # b5e9's own downgrade has already committed; the DB stays at f271.
            assert MigrationContext.configure(connection).get_current_revision()=='f271a6c84e90'

    finally:
        with engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()
