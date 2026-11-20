"""Exercise M1 upgrade and downgrade with a previously published activity."""
from sqlalchemy import MetaData, Table, create_engine, inspect, text

from tests.migrations import downgrade, migrate
from tests.database import temporary_postgres
from tests.test_teams.test_migration import seed_individual_history


def test_existing_activity_stays_outside_provisioning():
    with temporary_postgres() as url:
        engine = create_engine(url.set(drivername="postgresql+psycopg2"))
        try:
            with engine.connect() as db:
                migrate(db, "b5e9f2a4c7d1")
                seed_individual_history(db)
                registration = db.scalar(text("SELECT to_jsonb(r) FROM activity_registrations r"))
                db.commit()
                migrate(db)
                assert db.scalar(text("SELECT discussion_pending FROM activities")) is False
                assert db.scalar(text("SELECT count(*) FROM chat_rooms")) == 0
                assert db.scalar(text("SELECT to_jsonb(r) FROM activity_registrations r")) == registration
                db.commit()
                downgrade(db, "b5e9f2a4c7d1")
                assert not inspect(db).has_table("chat_rooms")
                assert "discussion_pending" not in Table("activities", MetaData(), autoload_with=db).c
                assert db.scalar(text("SELECT to_jsonb(r) FROM activity_registrations r")) == registration
        finally:
            engine.dispose()
