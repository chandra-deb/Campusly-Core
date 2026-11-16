from datetime import datetime, timedelta, timezone
import pytest
import pytest_asyncio
from app.models import Activity
from app.models.enums import ActivityStatus, ActivityType
from app.core.config import settings


@pytest.fixture(autouse=True)
def enable_teams(monkeypatch):
    monkeypatch.setattr(settings, 'TEAM_REGISTRATION_ENABLED', True)
    monkeypatch.setattr(settings, 'TEAM_MEMBERSHIP_GRACE_MINUTES', 30)


@pytest_asyncio.fixture
async def team_activity(db_session, test_organization, admin_user):
    now = datetime.now(timezone.utc)
    activity = Activity(org_id=test_organization.id, created_by=admin_user.id,
        title='Team competition', type=ActivityType.GENERAL,
        registration_mode='TEAM', team_size_min=2, team_size_max=4,
        max_teams=1, max_waitlisted_teams=3, team_grace_seconds=1800,
        has_waitlist=True, registration_open=now-timedelta(days=1),
        registration_close=now+timedelta(hours=1), start_date=now+timedelta(hours=2),
        end_date=now+timedelta(hours=3), status=ActivityStatus.PUBLISHED)
    db_session.add(activity)
    await db_session.commit()
    return activity


@pytest_asyncio.fixture
async def roster(db_session):
    from uuid import uuid4
    from app.models import User, Student
    from app.models.enums import UserType, Department
    students = []
    for i in range(9):
        identity = uuid4().hex
        user = User(id=str(uuid4()), email=f'{identity}@test.com', name=f'Test member {i}', password_hash='unused', user_type=UserType.STUDENT)
        db_session.add(user)
        await db_session.flush()
        student = Student(user_id=user.id, student_id=identity, department=Department.CST, year=2)
        db_session.add(student)
        await db_session.flush()
        student.user = user
        students.append(student)
    return students


@pytest_asyncio.fixture
async def db_session(test_engine, monkeypatch):
    """Real committed transactions: read recovery must own an independent session.

    The database is disposable and team tests run serially. Clean tables between
    tests instead of nesting all sessions into one connection's outer savepoint,
    which cannot validate commit ownership or survive a caller's rollback.
    """
    from app.core import database
    from app.services import notification_service
    from sqlmodel import SQLModel
    from sqlalchemy import text
    maker = database.async_session_maker
    original = maker.kw.copy()
    monkeypatch.setattr(database, 'engine', test_engine)
    notifications = []
    monkeypatch.setattr(notification_service, '_run_in_background', notifications.append)
    maker.configure(bind=test_engine)
    try:
        async with maker() as session:
            yield session
            await session.rollback()
            for notification in notifications:
                await notification
    finally:
        maker.kw.clear()
        maker.kw.update(original)
        async with test_engine.begin() as connection:
            tables = ', '.join('"'+name+'"' for name in SQLModel.metadata.tables)
            await connection.execute(text(f'TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE'))
