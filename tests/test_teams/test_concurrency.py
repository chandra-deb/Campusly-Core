"""Committed seeds and independent connections validate PostgreSQL serialization."""
import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy.pool import NullPool
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession
from app.models import Activity, Organization, Student, User
from app.models.enums import ActivityStatus, ActivityType, Department, UserType
from app.models.team_registration import ActivityTeam, ActivityTeamMembership
from app.services.team_registration_service import TeamRegistrationService as Service
from app.schemas.team_registration import TeamCreate, TeamVersion, TeamAddMembers
from app.exceptions import CAMSException


async def test_independent_connections_capacity_uniqueness_retries_and_lock_clock(postgres_url, monkeypatch):
    from app.services import notification_service
    monkeypatch.setattr(notification_service, 'notify_waitlist_promoted_background', lambda *args: None)
    schema = 'team_races_'+uuid4().hex
    admin_engine = create_async_engine(postgres_url, poolclass=NullPool)
    engine = create_async_engine(postgres_url, poolclass=NullPool, connect_args={'server_settings': {'search_path': schema}})
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with admin_engine.begin() as c:
            await c.execute(text(f'CREATE SCHEMA "{schema}"'))
        from tests.migrations import migrate
        async with engine.connect() as c:
            await c.run_sync(migrate)
        async with maker() as session:
            admin = User(id=str(uuid4()), email='admin@race.test', password_hash='unused', name='Admin', user_type=UserType.ADMIN)
            session.add(admin)
            await session.flush()
            org = Organization(name='Race organization', created_by=admin.id)
            session.add(org)
            students = []
            await session.flush()
            for i in range(8):
                user = User(id=str(uuid4()), email=f'race{i}@race.test', password_hash='unused', name=f'Race {i}', user_type=UserType.STUDENT)
                session.add(user)
                await session.flush()
                student = Student(user_id=user.id, student_id=f'RACE{i}', department=Department.CST, year=2)
                session.add(student)
                await session.flush()
                students.append((student.id,user.id))
            now = datetime.now(timezone.utc)
            activity = Activity(org_id=org.id, created_by=admin.id, title='Races', type=ActivityType.GENERAL,
                status=ActivityStatus.PUBLISHED, registration_mode='TEAM', team_size_min=2, team_size_max=4,
                max_teams=1, has_waitlist=True, max_waitlisted_teams=1, team_grace_seconds=1800,
                registration_open=now-timedelta(days=1), registration_close=now+timedelta(hours=1),
                start_date=now+timedelta(hours=2))
            session.add(activity)
            await session.commit()
            aid = activity.id
            other = Activity(**activity.model_dump(exclude={'id'}))
            session.add(other)
            await session.commit()
            other_aid = other.id

        async def create(indices, key, activity_id=None):
            target_aid = activity_id or aid
            async with maker() as session:
                actor = await session.get(User, students[indices[0]][1])
                try:
                    return await Service(session, actor).command(target_aid, 'create', TeamCreate(name=key,
                        member_student_ids=[students[i][0] for i in indices]), key, path=f'/activities/{target_aid}/teams')
                except CAMSException as exc:
                    return exc
        # Exactly one leader can reserve the overlapping member.
        results = await asyncio.gather(create([0,1], 'overlap-a'), create([2,1], 'overlap-b'))
        assert sum(not isinstance(r,CAMSException) for r in results) == 1
        assert next(r for r in results if isinstance(r,CAMSException)).details['code'] == 'STUDENT_ALREADY_IN_TEAM'
        confirmed = next(r for r in results if not isinstance(r,CAMSException))
        # Exactly one of these disjoint teams can occupy the final queue place.
        queued = await asyncio.gather(create([3,4], 'queue-a'), create([5,6], 'queue-b'))
        assert sum(not isinstance(r,CAMSException) for r in queued) == 1
        assert next(r for r in queued if isinstance(r,CAMSException)).details['code'] == 'TEAM_WAITLIST_FULL'
        waiting = next(r for r in queued if not isinstance(r,CAMSException))
        indices = [3,4] if waiting.name == 'queue-a' else [5,6]
        # Concurrent repeats replay the same durable response, without new rows.
        repeated = await asyncio.gather(create(indices, waiting.name), create(indices, waiting.name))
        assert all(r.team_id == waiting.team_id and r.version == waiting.version for r in repeated)
        async with maker() as session:
            teams = (await session.exec(select(ActivityTeam))).all()
            assert len(teams) == 2
            assert sum(t.status=='CONFIRMED' for t in teams) == 1
            assert len((await session.exec(select(ActivityTeamMembership).where(ActivityTeamMembership.left_at.is_(None)))).all()) == 4

        # Two disjoint rosters race for a genuinely free final confirmed slot.
        capacity = await asyncio.gather(create([0,1], 'capacity-a', other_aid), create([2,3], 'capacity-b', other_aid))
        assert sorted(result.status for result in capacity) == ['CONFIRMED','WAITLISTED']

        # Hold the activity row until the real withdrawal boundary has passed.
        # The requesting transaction starts before L and must read its decision
        # clock only AFTER the lock, not PostgreSQL's transaction-start now().
        async with maker() as blocker:
            locked = (await blocker.exec(select(Activity).where(Activity.id==aid).with_for_update())).one()
            cutoff = datetime.now(timezone.utc)+timedelta(milliseconds=350)
            locked.start_date = cutoff+timedelta(hours=1)
            locked.registration_close = cutoff
            await blocker.commit()
            await blocker.exec(select(Activity).where(Activity.id==aid).with_for_update())
            leader_user = next(uid for sid,uid in students if sid==confirmed.leader_student_id)
            started = asyncio.Event()
            async def withdraw():
                async with maker() as session:
                    actor = await session.get(User, leader_user)
                    started.set()
                    try:
                        return await Service(session, actor).command(aid, 'withdraw', TeamVersion(expected_version=confirmed.version),
                            'late-withdraw', path=f'/activities/{aid}/teams/{confirmed.team_id}/withdraw', team_id=confirmed.team_id)
                    except CAMSException as exc:
                        return exc
            task = asyncio.create_task(withdraw())
            await started.wait()
            await asyncio.sleep(max(0,(cutoff-datetime.now(timezone.utc)).total_seconds())+0.05)
            assert not task.done()
            await blocker.commit()
            outcome = await task
            assert isinstance(outcome,CAMSException)
            assert outcome.details['code'] in ('MEMBERSHIP_LOCKED','TEAM_VERSION_CONFLICT')
        async with maker() as session:
            activity = await session.get(Activity,aid)
            assert activity.team_boundary_effective_at == cutoff
            assert (await session.get(ActivityTeam,confirmed.team_id)).status == 'CONFIRMED'
        async def duplicate_boundary():
            async with maker() as session:
                service=Service(session)
                await service._lock(aid)
                await service.reconcile()
                await session.commit()
        await asyncio.gather(duplicate_boundary(),duplicate_boundary())
        from app.models.team_registration import TeamRegistrationEvent
        async with maker() as session:
            assert len((await session.exec(select(TeamRegistrationEvent).where(
                TeamRegistrationEvent.activity_id==aid,TeamRegistrationEvent.event_type=='BOUNDARY_FINALIZED'))).all())==1
    finally:
        await engine.dispose()
        async with admin_engine.begin() as c:
            await c.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin_engine.dispose()


async def test_concurrent_member_adds_use_fresh_version(postgres_url, monkeypatch):
    """Two independent connections cannot both act on the same stale team version."""
    from app.services import notification_service
    monkeypatch.setattr(notification_service, 'notify_waitlist_promoted_background', lambda *args: None)
    schema = 'team_member_races_'+uuid4().hex
    admin_engine = create_async_engine(postgres_url, poolclass=NullPool)
    engine = create_async_engine(postgres_url, poolclass=NullPool,
        connect_args={'server_settings': {'search_path': schema}})
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with admin_engine.begin() as c:
            await c.execute(text(f'CREATE SCHEMA "{schema}"'))
        from tests.migrations import migrate
        async with engine.connect() as c:
            await c.run_sync(migrate)
        async with maker() as session:
            admin = User(id=str(uuid4()), email='member-race-admin@test', password_hash='unused',
                name='Admin', user_type=UserType.ADMIN)
            session.add(admin)
            await session.flush()
            org = Organization(name='Member race org', created_by=admin.id)
            session.add(org)
            people = []
            for i in range(6):
                user = User(id=str(uuid4()), email=f'member-race-{i}@test', password_hash='unused',
                    name=f'Member {i}', user_type=UserType.STUDENT)
                session.add(user)
                await session.flush()
                student = Student(user_id=user.id, student_id=f'MR{i}',
                    department=Department.CST, year=2)
                session.add(student)
                await session.flush()
                people.append((student.id, user.id))
            now = datetime.now(timezone.utc)
            activity = Activity(org_id=org.id, created_by=admin.id, title='Member races',
                type=ActivityType.GENERAL, status=ActivityStatus.PUBLISHED, registration_mode='TEAM',
                team_size_min=2, team_size_max=4, max_teams=1, has_waitlist=False,
                team_grace_seconds=1800, registration_open=now-timedelta(days=1),
                registration_close=now+timedelta(hours=1), start_date=now+timedelta(hours=2))
            session.add(activity)
            await session.commit()
            aid = activity.id
        async with maker() as session:
            actor = await session.get(User, people[0][1])
            team = await Service(session, actor).command(aid, 'create',
                TeamCreate(name='base', member_student_ids=[people[0][0], people[1][0]]),
                'seed', path=f'/activities/{aid}/teams')
            tid, version = team.team_id, team.version

        async def add(index, key):
            async with maker() as session:
                actor = await session.get(User, people[0][1])
                try:
                    return await Service(session, actor).command(aid, 'add',
                        TeamAddMembers(expected_version=version, student_ids=[people[index][0]]),
                        key, path=f'/activities/{aid}/teams/{tid}/members', team_id=tid)
                except CAMSException as exc:
                    return exc

        results = await asyncio.gather(add(2, 'add-two'), add(3, 'add-three'))
        assert sum(not isinstance(r, CAMSException) for r in results) == 1
        rejected = next(r for r in results if isinstance(r, CAMSException))
        assert rejected.details['code'] == 'TEAM_VERSION_CONFLICT'
        assert rejected.details['current_version'] == version+1
        async with maker() as session:
            members = (await session.exec(select(ActivityTeamMembership).where(
                ActivityTeamMembership.team_id == tid,
                ActivityTeamMembership.left_at.is_(None)))).all()
            assert len(members) == 3
            assert (await session.get(ActivityTeam, tid)).version == version+1
    finally:
        await engine.dispose()
        async with admin_engine.begin() as c:
            await c.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin_engine.dispose()
