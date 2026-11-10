"""Run the actual Alembic chain and preserve legacy registration data."""
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from tests.database import temporary_postgres


def test_academic_migration_upgrade_downgrade_and_legacy_rows(monkeypatch):
    with temporary_postgres() as url:
        monkeypatch.setattr(settings, "DATABASE_URL", url.render_as_string(hide_password=False))
        config = Config("alembic.ini")
        command.upgrade(config, "a7c3d91e5b20")
        engine = create_engine(url.set(drivername="postgresql+psycopg2"))
        try:
            with engine.begin() as connection:
                connection.execute(text("""
                    INSERT INTO users (id, email, password_hash, name, user_type, is_active, email_verified)
                    VALUES ('migration-user', 'migration@example.test', 'test-only', 'Test', 'ADMIN', true, true)
                """))
                connection.execute(text("""
                    INSERT INTO organizations (id, name, created_by, is_active)
                    VALUES (1, 'Migration org', 'migration-user', true)
                """))
                connection.execute(text("""
                    INSERT INTO activities (id, org_id, created_by, title, type, status, has_waitlist,
                        priority_departments, requires_approval, questionnaire_schema, reviewer_emails)
                    VALUES (1, 1, 'migration-user', 'Legacy major', 'GENERAL', 'PUBLISHED', true,
                        '["AI"]', false, '{}', '{}')
                """))
                connection.execute(text("""
                    INSERT INTO students (id, user_id, student_id, department, year)
                    VALUES (1, 'migration-user', '202552010001', 'AI', 2)
                """))
                connection.execute(text("""
                    INSERT INTO activity_registrations (activity_id, student_id, status, is_priority, used_member_invite)
                    VALUES (1, 1, 'REGISTERED', true, true)
                """))
            command.upgrade(config, "head")
            with engine.connect() as connection:
                assert connection.execute(text("SELECT priority_departments, priority_academic_levels, "
                                               "academic_priority_finalized_at FROM activities")).one() == (["AI"], [], None)
                assert connection.execute(text("SELECT status, is_priority, used_member_invite "
                                               "FROM activity_registrations")).one() == ("REGISTERED", True, True)
            # The DB, not just Pydantic, prevents mixed modes.
            with pytest.raises(IntegrityError):
                with engine.begin() as connection:
                    connection.execute(text("UPDATE activities SET priority_academic_levels = '[\"MASTER\"]'"))
            command.downgrade(config, "a7c3d91e5b20")
            command.upgrade(config, "head")
            with engine.begin() as connection:
                connection.execute(text("""
                    INSERT INTO academic_priority_applications
                        (activity_id, student_id, academic_level, is_priority, status, submitted_at)
                    VALUES (1, 1, 'MASTER', true, 'PENDING_PRIORITY', now())
                """))
            with pytest.raises(RuntimeError, match="reconcile/export"):
                command.downgrade(config, "a7c3d91e5b20")
            with engine.connect() as connection:
                assert connection.execute(text("SELECT count(*) FROM academic_priority_applications")).scalar() == 1
        finally:
            engine.dispose()
