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


def test_inquiry_upgrade_and_guarded_downgrade():
    import pytest
    from sqlalchemy.exc import IntegrityError

    with temporary_postgres() as url:
        engine = create_engine(url.set(drivername="postgresql+psycopg2"))
        try:
            with engine.connect() as db:
                migrate(db, "f013ac420001")
                seed_individual_history(db)
                db.execute(text("INSERT INTO chat_rooms VALUES (gen_random_uuid(),1,gen_random_uuid(),'digest',1)"))
                db.execute(text("INSERT INTO chat_members(room_id,student_id,last_seen_sequence) SELECT id,1,1 FROM chat_rooms"))
                db.execute(text("INSERT INTO chat_messages(id,room_id,sender_id,president_post,client_message_id,sequence,kind,body) SELECT gen_random_uuid(),id,1,false,gen_random_uuid(),1,'text','legacy' FROM chat_rooms"))
                db.commit()
                migrate(db)
                assert db.execute(text("SELECT body, private_owner_id, reply_to_message_id FROM chat_messages")).one() == ("legacy", None, None)
                for update in ("private_owner_id=77", "reply_to_message_id=gen_random_uuid()"):
                    with pytest.raises(IntegrityError), db.begin_nested():
                        db.execute(text("UPDATE chat_messages SET " + update))
                db.execute(text("INSERT INTO chat_responder_changes(room_id, student_id, actor_id, enabled) "
                                "SELECT id,1,1,true FROM chat_rooms"))
                db.commit()
                with pytest.raises(RuntimeError, match="assignment history"):
                    downgrade(db, "f013ac420002")
                db.rollback()
                db.execute(text("DELETE FROM chat_responder_changes"))
                db.execute(text("UPDATE chat_messages SET private_owner_id=1"))
                db.commit()
                with pytest.raises(RuntimeError, match="Downgrade would discard"):
                    downgrade(db, "f013ac420001")
                db.rollback()
                db.execute(text("UPDATE chat_messages SET private_owner_id=NULL"))
                db.commit()
                downgrade(db, "f013ac420001")
                assert db.scalar(text("SELECT body FROM chat_messages")) == "legacy"
        finally:
            engine.dispose()
