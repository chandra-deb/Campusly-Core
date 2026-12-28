"""Isolated-schema PostgreSQL migration & deterministic concurrency tests for ADR 0030.

Covers:
1. Forward Alembic upgrade (`a9d4e7c2f510` -> `b7e2c9d4a108`), same-release
   `matched_activity_id` backfill + `NOT NULL`, Alembic vs SQLModel metadata catalog
   equivalence, downgrade refusal when linked children exist, and clean downgrade/re-upgrade.
2. Deterministic multi-connection barrier concurrency tests (zero deadlocks, strict 1 winner):
   - Concurrent `link(A, B)` vs `link(B, A)`
   - Concurrent `register(Host)` vs `register(Child)` via Redis + Worker `process_message`
     with `OTHER_ROLE_CONFLICT` rollback (`HDEL` + `DECR`, NO permanent `CANCELLED` tombstone)
   - Concurrent `withdraw(Child)` vs `cancel_activity(Host)` (both `INDIVIDUAL` & `TEAM`)
   - Concurrent `register(Individual Child)` vs `create_team(Team Host)`
   - Concurrent `walk_in_scan(Audience)` vs `register(Participant)`
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import fakeredis.aioredis
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import MetaData, Table, create_engine, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import database as app_database
from app.core.config import settings
from app.exceptions import CAMSException, ConflictError, NotFoundError, ValidationError
from app.models import (
    Activity,
    ActivityRegistration,
    ActivitySession,
    AttendanceCheck,
    AttendanceWindow,
    Organization,
    SessionVolunteer,
    Student,
    User,
)
from app.models.enums import (
    ActivityEntryMode,
    ActivityStatus,
    ActivityType,
    AttendanceMode,
    Department,
    RegistrationMode,
    RegistrationStatus,
    UserType,
)
from app.models.team_registration import ActivityTeam
from app.schemas.activity import ActivityRoleLinkRequest
from app.schemas.team_registration import TeamActivityCancellation, TeamCreate, TeamVersion
from app.services import activity_cluster_service, attendance_service, notification_service
from app.services.activity_cluster_service import link_role
from app.services.activity_service import ActivityService
from app.services.attendance_service import AttendanceService
from app.services.registration_service import RegistrationService
from app.services.team_activity_commands import TeamActivityCommandService
from app.services.team_registration_service import TeamRegistrationService
from app.utils.volunteer_token import generate_current_token, generate_secret_key
from app.workers import registration_worker
from tests.migrations import downgrade, migrate

PREVIOUS_REV = "b4c8e1f3a920"
NEW_REV = "b7e2c9d4a108"

RELACT_TABLES = {"activity_session_roles"}
RELACT_COLUMNS = {
    "activities": {"parent_activity_id", "role_label"},
    "activity_sessions": {"applies_to_all_roles"},
    "attendance_checks": {"matched_activity_id"},
}


def _include_relact_object(obj, name, kind, reflected, compare_to):
    if kind == "table":
        return name in RELACT_TABLES or name in RELACT_COLUMNS
    table = getattr(obj, "table", None)
    if table is None:
        return True
    return (
        table.name in RELACT_TABLES
        or name in RELACT_COLUMNS.get(table.name, set())
        or "cluster" in (name or "")
        or "role_label" in (name or "")
        or "parent_id" in (name or "")
        or "asr_" in (name or "")
        or "matched_activity" in (name or "")
    )


def _insert_reflected(connection, model):
    table = Table(model.__tablename__, MetaData(), autoload_with=connection)
    values = {k: v for k, v in model.model_dump().items() if k in table.c}
    connection.execute(table.insert().values(**values))


def _relact_catalog(connection, schema: str):
    connection.execute(text(f'SET search_path TO "{schema}"'))
    checks = connection.execute(
        text(
            """SELECT c.relname, con.conname, pg_get_constraintdef(con.oid)
            FROM pg_constraint con
            JOIN pg_class c ON c.oid = con.conrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = :schema"""
        ),
        {"schema": schema},
    ).all()
    checks = {
        (t, n): d
        for t, n, d in checks
        if t in RELACT_TABLES
        or n
        in {
            "ck_activity_not_self_parent",
            "ck_activity_role_label_nonblank",
            "ck_activity_child_has_role_label",
        }
    }
    indexes = connection.execute(
        text("SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = :schema"),
        {"schema": schema},
    ).all()
    indexes = {
        (t, n): d.replace(f"{schema}.", "")
        for t, n, d in indexes
        if t in RELACT_TABLES
        or n in {"idx_activities_parent_id", "idx_asr_activity_id", "idx_attendance_checks_matched_activity_student"}
    }
    triggers = connection.execute(
        text(
            """SELECT c.relname, t.tgname, pg_get_triggerdef(t.oid), t.tgenabled
            FROM pg_trigger t
            JOIN pg_class c ON c.oid = t.tgrelid
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = :schema AND NOT t.tgisinternal AND t.tgname IN (
                'related_activity_invariants_activities',
                'activity_sessions_no_child',
                'activity_sessions_role_attendance_guard',
                'activity_session_roles_membership',
                'activity_session_roles_delete_attendance_guard',
                'attendance_checks_matched_activity_guard',
                'cluster_single_role_registrations',
                'cluster_single_role_waitlist',
                'cluster_single_role_team_memberships'
            )"""
        ),
        {"schema": schema},
    ).all()
    triggers = {
        (t, n): (d.replace(f"{schema}.", ""), e) for t, n, d, e in triggers
    }
    functions = connection.execute(
        text(
            """SELECT p.proname, p.prosrc
            FROM pg_proc p
            JOIN pg_namespace n ON n.oid = p.pronamespace
            WHERE n.nspname = :schema AND p.proname IN (
                'check_related_activity_invariants',
                'check_child_no_sessions',
                'check_session_role_membership',
                'check_attendance_check_attribution',
                'check_session_role_attendance_guard',
                'check_cluster_single_active_role'
            )"""
        ),
        {"schema": schema},
    ).all()
    return checks, indexes, triggers, dict(functions)


# =============================================================================
# 1. Migration Upgrade, Backfill, Catalog Equivalence & Downgrade Guard
# =============================================================================


def test_related_activities_migration_backfill_catalog_and_downgrade_guard(postgres_url):
    engine = create_engine(postgres_url.set(drivername="postgresql+psycopg2"))
    deployed = f"relact_deployed_{uuid4().hex}"
    expected = f"relact_expected_{uuid4().hex}"
    now = datetime.now(timezone.utc)
    try:
        with engine.connect() as conn:
            conn.execute(text(f'CREATE SCHEMA "{deployed}"'))
            conn.execute(text(f'SET search_path TO "{deployed}"'))
            conn.commit()

            # Upgrade to previous head and seed legacy attendance_checks row (no matched_activity_id yet)
            migrate(conn, PREVIOUS_REV)
            _insert_reflected(
                conn,
                User(
                    id="mig-u1",
                    email="mig1@test.edu",
                    password_hash="unused",
                    name="Legacy Student",
                    user_type=UserType.STUDENT,
                ),
            )
            _insert_reflected(conn, Organization(id=1, name="Legacy Org", created_by="mig-u1"))
            _insert_reflected(
                conn, Student(id=1, user_id="mig-u1", student_id="MIG001", department=Department.CST, year=2)
            )
            _insert_reflected(
                conn,
                Activity(
                    id=10,
                    org_id=1,
                    created_by="mig-u1",
                    title="Legacy Event",
                    type=ActivityType.GENERAL,
                    status=ActivityStatus.PUBLISHED,
                ),
            )
            _insert_reflected(
                conn,
                ActivitySession(
                    id=100,
                    activity_id=10,
                    session_number=1,
                    session_date=now.date(),
                    start_time=now,
                    end_time=now + timedelta(hours=1),
                ),
            )
            _insert_reflected(
                conn,
                AttendanceWindow(
                    id=1000,
                    session_id=100,
                    window_number=1,
                    qr_token="legacy-qr-token",
                    opens_at=now,
                    closes_at=now + timedelta(minutes=15),
                ),
            )
            conn.execute(
                text(
                    "INSERT INTO attendance_checks (id, window_id, student_id, scanned_at, is_valid, verification_mode) "
                    "VALUES (500, 1000, 1, :ts, TRUE, 'SELF_SCAN')"
                ),
                {"ts": now},
            )
            conn.commit()

            # Upgrade to new head -> matched_activity_id backfilled & NOT NULL enforced
            migrate(conn, NEW_REV)
            assert MigrationContext.configure(conn).get_current_revision() == NEW_REV
            backfilled = conn.execute(
                text("SELECT matched_activity_id FROM attendance_checks WHERE id = 500")
            ).scalar_one()
            assert backfilled == 10

            # Verify NOT NULL enforced on matched_activity_id
            with pytest.raises(Exception):
                conn.execute(
                    text(
                        "INSERT INTO attendance_checks (window_id, student_id, scanned_at, is_valid, verification_mode, matched_activity_id) "
                        "VALUES (1000, 1, :ts, TRUE, 'SELF_SCAN', NULL)"
                    ),
                    {"ts": now},
                )
            conn.rollback()
            conn.execute(text(f'SET search_path TO "{deployed}"'))

            # Verify Alembic catalog matches SQLModel.metadata.create_all
            context = MigrationContext.configure(
                conn,
                opts={
                    "include_object": _include_relact_object,
                    "compare_type": True,
                    "compare_server_default": True,
                },
            )
            assert compare_metadata(context, SQLModel.metadata) == []
            actual_catalog = _relact_catalog(conn, deployed)
            conn.commit()

            conn.execute(text(f'CREATE SCHEMA "{expected}"'))
            conn.execute(text(f'SET search_path TO "{expected}"'))
            SQLModel.metadata.create_all(conn)
            assert _relact_catalog(conn, expected) == actual_catalog
            conn.commit()

            # Verify UPDATE OF activity_id on activity_session_roles is also guarded when attendance checks exist!
            conn.execute(text(f'SET search_path TO "{deployed}"'))
            conn.execute(text("UPDATE activities SET role_label = 'Participant' WHERE id = 10"))
            _insert_reflected(
                conn,
                Activity(
                    id=11,
                    org_id=1,
                    created_by="mig-u1",
                    parent_activity_id=10,
                    role_label="Audience",
                    title="Legacy Event",
                    type=ActivityType.GENERAL,
                    status=ActivityStatus.DRAFT,
                ),
            )
            conn.execute(text("UPDATE activity_sessions SET applies_to_all_roles = FALSE WHERE id = 100"))
            conn.execute(
                text(
                    "INSERT INTO activity_session_roles (session_id, activity_id) VALUES (100, 10)"
                )
            )
            conn.commit()
            with pytest.raises(Exception, match="Cannot remove session role eligibility"):
                conn.execute(
                    text(
                        "UPDATE activity_session_roles SET activity_id = 11 WHERE session_id = 100 AND activity_id = 10"
                    )
                )
                conn.commit()
            conn.rollback()

            # Insert linked child -> downgrade MUST refuse!
            conn.execute(text(f'SET search_path TO "{deployed}"'))
            with pytest.raises(Exception, match="Cannot downgrade b7e2c9d4a108 while linked child role activities exist"):
                downgrade(conn, PREVIOUS_REV)
            conn.rollback()

            # Clean linked child and ASR rows, then create a fresh session with applies_to_all_roles=FALSE
            # (no attendance checks) -> downgrade MUST still refuse!
            conn.execute(text(f'SET search_path TO "{deployed}"'))
            conn.execute(text("UPDATE activity_sessions SET applies_to_all_roles = TRUE WHERE id = 100"))
            conn.execute(text("DELETE FROM activity_session_roles WHERE session_id = 100"))
            conn.execute(text("DELETE FROM activities WHERE id = 11"))
            _insert_reflected(
                conn,
                ActivitySession(
                    id=101,
                    activity_id=10,
                    session_number=2,
                    session_date=(now + timedelta(days=1)).date(),
                    start_time=now + timedelta(days=1),
                    end_time=now + timedelta(days=1, hours=2),
                    location="Hall B",
                    applies_to_all_roles=False,
                ),
            )
            conn.commit()
            with pytest.raises(Exception, match="Cannot downgrade b7e2c9d4a108 while role-restricted sessions exist"):
                downgrade(conn, PREVIOUS_REV)
            conn.rollback()

            # Reset applies_to_all_roles -> downgrade succeeds cleanly, then re-upgrade succeeds!
            conn.execute(text(f'SET search_path TO "{deployed}"'))
            conn.execute(text("DELETE FROM activity_sessions WHERE id = 101"))
            conn.commit()

            downgrade(conn, PREVIOUS_REV)
            assert MigrationContext.configure(conn).get_current_revision() == PREVIOUS_REV
            conn.commit()

            migrate(conn, NEW_REV)
            assert MigrationContext.configure(conn).get_current_revision() == NEW_REV
            assert (
                conn.execute(
                    text("SELECT matched_activity_id FROM attendance_checks WHERE id = 500")
                ).scalar_one()
                == 10
            )
    finally:
        with engine.begin() as conn:
            for s in (deployed, expected):
                conn.execute(text(f'DROP SCHEMA IF EXISTS "{s}" CASCADE'))
        engine.dispose()


# =============================================================================
# Helper for Isolated-Schema Multi-Connection Concurrency Tests
# =============================================================================


async def _setup_isolated_schema(postgres_url):
    schema = f"relact_race_{uuid4().hex}"
    admin_engine = create_async_engine(postgres_url, poolclass=NullPool)
    engine = create_async_engine(
        postgres_url,
        poolclass=NullPool,
        connect_args={"server_settings": {"search_path": schema}},
    )
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with admin_engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    async with engine.connect() as conn:
        await conn.run_sync(migrate)
    return schema, admin_engine, engine, maker


async def _teardown_isolated_schema(schema, admin_engine, engine):
    await engine.dispose()
    async with admin_engine.begin() as conn:
        await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
    await admin_engine.dispose()


async def _seed_org_and_students(maker, count: int = 4):
    async with maker() as s:
        admin = User(
            id=str(uuid4()),
            email=f"admin-{uuid4().hex[:6]}@race.edu",
            password_hash="unused",
            name="Admin",
            user_type=UserType.ADMIN,
        )
        s.add(admin)
        await s.flush()
        org = Organization(name=f"Race Org {uuid4().hex[:6]}", created_by=admin.id)
        s.add(org)
        await s.flush()
        students = []
        for i in range(count):
            u = User(
                id=str(uuid4()),
                email=f"stu{i}-{uuid4().hex[:6]}@race.edu",
                password_hash="unused",
                name=f"Race Student {i}",
                user_type=UserType.STUDENT,
            )
            s.add(u)
            await s.flush()
            st = Student(user_id=u.id, student_id=f"RACE{i}{uuid4().hex[:4]}", department=Department.CST, year=2)
            s.add(st)
            await s.flush()
            students.append((st.id, u.id, st.student_id))
        await s.commit()
        return admin.id, org.id, students


# =============================================================================
# 2. Deterministic Barrier Concurrency & Deadlock Tests (§9)
# =============================================================================


async def test_concurrent_bidirectional_retroactive_link_zero_deadlock(postgres_url):
    schema, admin_engine, engine, maker = await _setup_isolated_schema(postgres_url)
    try:
        admin_id, org_id, _ = await _seed_org_and_students(maker, count=1)
        now = datetime.now(timezone.utc)
        async with maker() as s:
            act_a = Activity(
                org_id=org_id,
                created_by=admin_id,
                title="Activity A",
                type=ActivityType.GENERAL,
                status=ActivityStatus.DRAFT,
            )
            act_b = Activity(
                org_id=org_id,
                created_by=admin_id,
                title="Activity B",
                type=ActivityType.GENERAL,
                status=ActivityStatus.DRAFT,
            )
            s.add(act_a)
            s.add(act_b)
            await s.flush()
            s.add(
                ActivitySession(
                    activity_id=act_a.id,
                    session_number=1,
                    session_date=(now + timedelta(days=5)).date(),
                    start_time=now + timedelta(days=5),
                    end_time=now + timedelta(days=5, hours=2),
                )
            )
            s.add(
                ActivitySession(
                    activity_id=act_b.id,
                    session_number=1,
                    session_date=(now + timedelta(days=5)).date(),
                    start_time=now + timedelta(days=5),
                    end_time=now + timedelta(days=5, hours=2),
                )
            )
            await s.commit()
            aid, bid = act_a.id, act_b.id

        barrier = asyncio.Barrier(2)

        async def do_link(h_id, c_id, label):
            async with maker() as s:
                await barrier.wait()
                try:
                    return await link_role(
                        s,
                        None,
                        host_id=h_id,
                        request=ActivityRoleLinkRequest(
                            child_activity_id=c_id, role_label=label
                        ),
                    )
                except CAMSException as exc:
                    return exc

        results = await asyncio.gather(
            do_link(aid, bid, "Role B"),
            do_link(bid, aid, "Role A"),
        )
        successes = [r for r in results if not isinstance(r, CAMSException)]
        failures = [r for r in results if isinstance(r, CAMSException)]
        assert len(successes) == 1
        assert len(failures) == 1
    finally:
        await _teardown_isolated_schema(schema, admin_engine, engine)


async def test_concurrent_redis_and_worker_cross_role_race_no_tombstone(
    postgres_url, monkeypatch
):
    """Concurrent worker persistence on Host vs Child -> strictly 1 wins, loser gets
    HDEL + DECR (NO permanent CANCELLED tombstone), allowing later role switch."""
    schema, admin_engine, engine, maker = await _setup_isolated_schema(postgres_url)
    fake_redis = fakeredis.aioredis.FakeRedis(decode_responses=True, version=(7,))
    monkeypatch.setattr(registration_worker, "async_session_maker", maker)
    try:
        admin_id, org_id, students = await _seed_org_and_students(maker, count=1)
        stu_id = students[0][0]
        now = datetime.now(timezone.utc)

        async with maker() as s:
            host = Activity(
                org_id=org_id,
                created_by=admin_id,
                title="Race Event",
                role_label="Participant",
                type=ActivityType.GENERAL,
                status=ActivityStatus.PUBLISHED,
                max_participants=10,
                start_date=now + timedelta(days=5),
                end_date=now + timedelta(days=5, hours=2),
                registration_open=now - timedelta(days=1),
                registration_close=now + timedelta(days=3),
            )
            s.add(host)
            await s.flush()
            child = Activity(
                org_id=org_id,
                created_by=admin_id,
                parent_activity_id=host.id,
                role_label="Helper",
                title="Race Event",
                type=ActivityType.GENERAL,
                status=ActivityStatus.PUBLISHED,
                max_participants=10,
                start_date=now + timedelta(days=5),
                end_date=now + timedelta(days=5, hours=2),
                registration_open=now - timedelta(days=1),
                registration_close=now + timedelta(days=3),
            )
            s.add(child)
            await s.commit()
            host_id, child_id = host.id, child.id

            await ActivityService.warm_activity_cache(s, fake_redis, host_id)
            await ActivityService.warm_activity_cache(s, fake_redis, child_id)

        # Simulate rare race where both Host & Child receipts were accepted into Redis & Stream
        await registration_worker.create_consumer_group(fake_redis)
        ts_sec = int(now.timestamp())
        p_host = json.dumps(
            {
                "status": "REGISTERED",
                "ticket_number": 1,
                "registered_at_sec": ts_sec,
                "registered_at_micro": 0,
                "activity_id": host_id,
                "student_id": stu_id,
            }
        )
        p_child = json.dumps(
            {
                "status": "REGISTERED",
                "ticket_number": 1,
                "registered_at_sec": ts_sec,
                "registered_at_micro": 0,
                "activity_id": child_id,
                "student_id": stu_id,
            }
        )
        await fake_redis.hset(f"activity:{host_id}:participants", str(stu_id), p_host)
        await fake_redis.set(f"activity:{host_id}:count", "1")
        await fake_redis.hset(f"activity:{child_id}:participants", str(stu_id), p_child)
        await fake_redis.set(f"activity:{child_id}:count", "1")
        mid_host = await fake_redis.xadd(registration_worker.STREAM_KEY, {"payload": p_host})
        mid_child = await fake_redis.xadd(registration_worker.STREAM_KEY, {"payload": p_child})

        barrier = asyncio.Barrier(2)

        async def run_worker_msg(mid, payload_str):
            await barrier.wait()
            await registration_worker.process_message(fake_redis, mid, {"payload": payload_str})

        await asyncio.gather(
            run_worker_msg(mid_host, p_host),
            run_worker_msg(mid_child, p_child),
        )

        # Verify strictly 1 DB registration exists!
        async with maker() as s:
            regs = (
                await s.exec(
                    select(ActivityRegistration).where(ActivityRegistration.student_id == stu_id)
                )
            ).all()
            assert len(regs) == 1
            winner_id = regs[0].activity_id
            loser_id = child_id if winner_id == host_id else host_id

        # Verify loser receipt was HDEL'd (NO CANCELLED tombstone!) and count DECR'd to 0
        assert await fake_redis.hget(f"activity:{loser_id}:participants", str(stu_id)) is None
        assert await fake_redis.get(f"activity:{loser_id}:count") == "0"
        assert await fake_redis.hget(f"activity:{winner_id}:participants", str(stu_id)) is not None

        # Verify student can withdraw from winner and IMMEDIATELY register for loser!
        async with maker() as s:
            await RegistrationService.withdraw_registration(
                s, fake_redis, winner_id, stu_id
            )
            switched = await RegistrationService.register_atomic(
                fake_redis, loser_id, stu_id, session=s
            )
            assert switched.status == "REGISTERED"
    finally:
        await fake_redis.aclose()
        await _teardown_isolated_schema(schema, admin_engine, engine)


async def test_concurrent_withdraw_child_vs_cancel_host_individual_and_team_zero_deadlock(
    postgres_url, monkeypatch
):
    monkeypatch.setattr(settings, "TEAM_REGISTRATION_ENABLED", True)
    monkeypatch.setattr(settings, "TEAM_MEMBERSHIP_GRACE_MINUTES", 30)
    monkeypatch.setattr(notification_service, "notify_waitlist_promoted_background", lambda *a: None)
    schema, admin_engine, engine, maker = await _setup_isolated_schema(postgres_url)
    monkeypatch.setattr(app_database, "async_session_maker", maker)
    fake_redis = fakeredis.aioredis.FakeRedis(decode_responses=True, version=(7,))
    try:
        admin_id, org_id, students = await _seed_org_and_students(maker, count=4)
        now = datetime.now(timezone.utc)

        # --- Case A: INDIVIDUAL child withdraw vs Host cancel ---
        async with maker() as s:
            host_a = Activity(
                org_id=org_id,
                created_by=admin_id,
                title="Cancel Race Ind",
                role_label="Participant",
                type=ActivityType.GENERAL,
                status=ActivityStatus.PUBLISHED,
                start_date=now + timedelta(days=5),
                end_date=now + timedelta(days=5, hours=2),
            )
            s.add(host_a)
            await s.flush()
            child_a = Activity(
                org_id=org_id,
                created_by=admin_id,
                parent_activity_id=host_a.id,
                role_label="Helper",
                title="Cancel Race Ind",
                type=ActivityType.GENERAL,
                status=ActivityStatus.PUBLISHED,
                start_date=now + timedelta(days=5),
                end_date=now + timedelta(days=5, hours=2),
            )
            s.add(child_a)
            await s.flush()
            s.add(
                ActivityRegistration(
                    activity_id=child_a.id,
                    student_id=students[0][0],
                    status=RegistrationStatus.REGISTERED,
                )
            )
            await s.commit()
            ha_id, ca_id = host_a.id, child_a.id

        barrier_a = asyncio.Barrier(2)

        async def do_withdraw_ind():
            async with maker() as s:
                await asyncio.wait_for(barrier_a.wait(), timeout=10.0)
                try:
                    return await RegistrationService.withdraw_registration(
                        s, fake_redis, ca_id, students[0][0]
                    )
                except CAMSException as exc:
                    return exc

        async def do_cancel_host_ind():
            async with maker() as s:
                admin = await s.get(User, admin_id)
                await asyncio.wait_for(barrier_a.wait(), timeout=10.0)
                return await ActivityService.cancel_activity(
                    s, fake_redis, ha_id, reason="Race cancel", actor=admin
                )

        res_a = await asyncio.gather(do_withdraw_ind(), do_cancel_host_ind())
        assert isinstance(res_a[0], (dict, ValidationError, NotFoundError, ConflictError))
        assert isinstance(res_a[1], Activity) and res_a[1].status == ActivityStatus.CANCELLED
        async with maker() as s:
            assert (await s.get(Activity, ha_id)).status == ActivityStatus.CANCELLED
            assert (await s.get(Activity, ca_id)).status == ActivityStatus.CANCELLED
            reg = (
                await s.exec(
                    select(ActivityRegistration).where(
                        ActivityRegistration.activity_id == ca_id,
                        ActivityRegistration.student_id == students[0][0],
                    )
                )
            ).one()
            assert reg.status in (RegistrationStatus.WITHDRAWN, RegistrationStatus.CANCELLED)

        # --- Case B: TEAM child withdraw vs TEAM Host cancel_activity ---
        async with maker() as s:
            host_b = Activity(
                org_id=org_id,
                created_by=admin_id,
                title="Cancel Race Team",
                role_label="Main Team",
                type=ActivityType.GENERAL,
                registration_mode=RegistrationMode.TEAM,
                team_size_min=2,
                team_size_max=4,
                max_teams=3,
                team_grace_seconds=1800,
                status=ActivityStatus.PUBLISHED,
                registration_open=now - timedelta(days=1),
                registration_close=now + timedelta(days=3),
                start_date=now + timedelta(days=5),
                end_date=now + timedelta(days=5, hours=2),
            )
            s.add(host_b)
            await s.flush()
            child_b = Activity(
                org_id=org_id,
                created_by=admin_id,
                parent_activity_id=host_b.id,
                role_label="Side Team",
                title="Cancel Race Team",
                type=ActivityType.GENERAL,
                registration_mode=RegistrationMode.TEAM,
                team_size_min=2,
                team_size_max=4,
                max_teams=3,
                team_grace_seconds=1800,
                status=ActivityStatus.PUBLISHED,
                registration_open=now - timedelta(days=1),
                registration_close=now + timedelta(days=3),
                start_date=now + timedelta(days=5),
                end_date=now + timedelta(days=5, hours=2),
            )
            s.add(child_b)
            await s.commit()
            hb_id, cb_id = host_b.id, child_b.id

            leader_user = await s.get(User, students[1][1])
            team_created = await TeamRegistrationService(s, leader_user).command(
                cb_id,
                "create",
                TeamCreate(name="Barrier Team", member_student_ids=[students[1][0], students[2][0]]),
                f"idem-{uuid4().hex}",
                path=f"/api/activities/{cb_id}/teams",
            )
            tid, tver = team_created.team_id, team_created.version

        barrier_b = asyncio.Barrier(2)

        async def do_withdraw_team():
            async with maker() as s:
                leader = await s.get(User, students[1][1])
                await asyncio.wait_for(barrier_b.wait(), timeout=10.0)
                try:
                    return await TeamRegistrationService(s, leader).command(
                        cb_id,
                        "withdraw",
                        TeamVersion(expected_version=tver),
                        f"idem-wd-{uuid4().hex}",
                        path=f"/api/activities/{cb_id}/teams/{tid}/withdraw",
                        team_id=tid,
                    )
                except CAMSException as exc:
                    return exc

        async def do_cancel_team_host():
            async with maker() as s:
                admin = await s.get(User, admin_id)
                await asyncio.wait_for(barrier_b.wait(), timeout=10.0)
                return await TeamActivityCommandService(s, admin).command(
                    hb_id,
                    "cancel_activity",
                    TeamActivityCancellation(reason="Race host cancel"),
                    f"idem-can-{uuid4().hex}",
                    path=f"/api/activities/{hb_id}/cancel-team-activity",
                )

        res_b = await asyncio.gather(do_withdraw_team(), do_cancel_team_host())
        assert not isinstance(res_b[0], Exception) or isinstance(
            res_b[0], (ValidationError, NotFoundError, ConflictError)
        )
        assert not isinstance(res_b[1], Exception) and res_b[1].status == ActivityStatus.CANCELLED
        async with maker() as s:
            assert (await s.get(Activity, hb_id)).status == ActivityStatus.CANCELLED
            assert (await s.get(Activity, cb_id)).status == ActivityStatus.CANCELLED
            t_final = await s.get(ActivityTeam, tid)
            assert t_final.status in ("WITHDRAWN", "CANCELLED")
    finally:
        await fake_redis.aclose()
        await _teardown_isolated_schema(schema, admin_engine, engine)


async def test_concurrent_register_individual_child_vs_create_team_host_strictly_one_wins(
    postgres_url, monkeypatch
):
    monkeypatch.setattr(settings, "TEAM_REGISTRATION_ENABLED", True)
    monkeypatch.setattr(settings, "TEAM_MEMBERSHIP_GRACE_MINUTES", 30)
    schema, admin_engine, engine, maker = await _setup_isolated_schema(postgres_url)
    monkeypatch.setattr(app_database, "async_session_maker", maker)
    try:
        admin_id, org_id, students = await _seed_org_and_students(maker, count=2)
        now = datetime.now(timezone.utc)
        async with maker() as s:
            host = Activity(
                org_id=org_id,
                created_by=admin_id,
                title="Team vs Ind Race",
                role_label="Team",
                type=ActivityType.GENERAL,
                registration_mode=RegistrationMode.TEAM,
                team_size_min=2,
                team_size_max=4,
                max_teams=3,
                team_grace_seconds=1800,
                status=ActivityStatus.PUBLISHED,
                registration_open=now - timedelta(days=1),
                registration_close=now + timedelta(days=3),
                start_date=now + timedelta(days=5),
                end_date=now + timedelta(days=5, hours=2),
            )
            s.add(host)
            await s.flush()
            child = Activity(
                org_id=org_id,
                created_by=admin_id,
                parent_activity_id=host.id,
                role_label="Solo Helper",
                title="Team vs Ind Race",
                type=ActivityType.GENERAL,
                registration_mode=RegistrationMode.INDIVIDUAL,
                max_participants=10,
                status=ActivityStatus.PUBLISHED,
                registration_open=now - timedelta(days=1),
                registration_close=now + timedelta(days=3),
                start_date=now + timedelta(days=5),
                end_date=now + timedelta(days=5, hours=2),
            )
            s.add(child)
            await s.commit()
            host_id, child_id = host.id, child.id

        barrier = asyncio.Barrier(2)

        async def do_ind_reg():
            async with maker() as s:
                await barrier.wait()
                try:
                    return await RegistrationService.register_for_activity(
                        s, child_id, students[0][0]
                    )
                except CAMSException as exc:
                    return exc

        async def do_team_create():
            async with maker() as s:
                leader = await s.get(User, students[0][1])
                await barrier.wait()
                try:
                    return await TeamRegistrationService(s, leader).command(
                        host_id,
                        "create",
                        TeamCreate(
                            name="Racing Team",
                            member_student_ids=[students[0][0], students[1][0]],
                        ),
                        f"idem-{uuid4().hex}",
                        path=f"/api/activities/{host_id}/teams",
                    )
                except CAMSException as exc:
                    return exc

        results = await asyncio.gather(do_ind_reg(), do_team_create())
        successes = [r for r in results if not isinstance(r, CAMSException)]
        failures = [r for r in results if isinstance(r, CAMSException)]
        assert len(successes) == 1
        assert len(failures) == 1
        assert failures[0].details.get("error_code") == "ALREADY_IN_OTHER_ROLE" or failures[
            0
        ].details.get("code") == "ALREADY_IN_OTHER_ROLE"
    finally:
        await _teardown_isolated_schema(schema, admin_engine, engine)


async def test_concurrent_walk_in_scan_vs_register_participant_strictly_one_wins(
    postgres_url, monkeypatch
):
    schema, admin_engine, engine, maker = await _setup_isolated_schema(postgres_url)
    monkeypatch.setattr(app_database, "async_session_maker", maker)
    try:
        admin_id, org_id, students = await _seed_org_and_students(maker, count=2)
        vol_stu_id, _, _ = students[0]
        racer_stu_id, _, _ = students[1]
        now = datetime.now(timezone.utc)

        async with maker() as s:
            host = Activity(
                org_id=org_id,
                created_by=admin_id,
                title="Walk-In vs Reg Race",
                role_label="Participant",
                type=ActivityType.GENERAL,
                entry_mode=ActivityEntryMode.REGISTERED,
                max_participants=10,
                status=ActivityStatus.PUBLISHED,
                registration_open=now - timedelta(days=1),
                registration_close=now + timedelta(days=3),
                start_date=now + timedelta(days=5),
                end_date=now + timedelta(days=5, hours=2),
            )
            s.add(host)
            await s.flush()
            aud = Activity(
                org_id=org_id,
                created_by=admin_id,
                parent_activity_id=host.id,
                role_label="Audience",
                title="Walk-In vs Reg Race",
                type=ActivityType.GENERAL,
                entry_mode=ActivityEntryMode.WALK_IN,
                status=ActivityStatus.PUBLISHED,
                start_date=now + timedelta(days=5),
                end_date=now + timedelta(days=5, hours=2),
            )
            s.add(aud)
            await s.flush()
            sess = ActivitySession(
                activity_id=host.id,
                session_number=1,
                session_date=now.date(),
                start_time=now - timedelta(minutes=10),
                end_time=now + timedelta(hours=2),
                applies_to_all_roles=True,
            )
            s.add(sess)
            await s.flush()
            secret = generate_secret_key()
            s.add(
                SessionVolunteer(
                    session_id=sess.id,
                    student_id=vol_stu_id,
                    assigned_by_user_id=admin_id,
                    secret_key=secret,
                    shift_started_at=now,
                    is_active=True,
                )
            )
            win = AttendanceWindow(
                session_id=sess.id,
                window_number=1,
                qr_token=f"tok-{uuid4().hex}",
                opens_at=now - timedelta(minutes=5),
                closes_at=now + timedelta(minutes=25),
                attendance_mode=AttendanceMode.VOLUNTEER,
                is_active=True,
            )
            s.add(win)
            await s.commit()
            host_id, aud_id, win_id = host.id, aud.id, win.id

        barrier = asyncio.Barrier(2)

        async def do_walk_in_scan():
            async with maker() as s:
                token = generate_current_token(secret, vol_stu_id, win_id)
                await barrier.wait()
                try:
                    return await AttendanceService.mark_attendance_volunteer(
                        s, racer_stu_id, win_id, vol_stu_id, token
                    )
                except CAMSException as exc:
                    return exc

        async def do_register_participant():
            async with maker() as s:
                await barrier.wait()
                try:
                    return await RegistrationService.register_for_activity(
                        s, host_id, racer_stu_id
                    )
                except CAMSException as exc:
                    return exc

        results = await asyncio.gather(do_walk_in_scan(), do_register_participant())
        # Note: if Participant registration wins BEFORE walk-in scan starts,
        # the walk-in scan matches Participant (NOT dual enrollment!) — so in ALL
        # interleavings the student MUST hold strictly 1 active ActivityRegistration in DB!
        async with maker() as s:
            regs = (
                await s.exec(
                    select(ActivityRegistration).where(
                        ActivityRegistration.student_id == racer_stu_id,
                        ActivityRegistration.status == RegistrationStatus.REGISTERED,
                    )
                )
            ).all()
            assert len(regs) == 1
            assert regs[0].activity_id in (host_id, aud_id)
            checks = (
                await s.exec(
                    select(AttendanceCheck).where(AttendanceCheck.student_id == racer_stu_id)
                )
            ).all()
            if checks:
                assert checks[0].matched_activity_id == regs[0].activity_id
    finally:
        await _teardown_isolated_schema(schema, admin_engine, engine)


async def test_concurrent_link_existing_smaller_child_vs_cluster_lock_zero_deadlock_and_no_receipt_rollback(
    postgres_url,
):
    """Verify Blocker 2 & 3: root-first lock prevents deadlocks when child.id < host.id and preserves Core SQL writes."""
    schema, admin_engine, engine, maker = await _setup_isolated_schema(postgres_url)
    fake_redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    try:
        admin_id, org_id, _ = await _seed_org_and_students(maker, count=1)
        async with maker() as s:
            # Create child FIRST so child.id < host.id!
            child = Activity(
                org_id=org_id,
                created_by=admin_id,
                title="Smaller ID Child",
                role_label="Audience",
                type=ActivityType.GENERAL,
                status=ActivityStatus.DRAFT,
            )
            s.add(child)
            await s.flush()
            host = Activity(
                org_id=org_id,
                created_by=admin_id,
                title="Larger ID Host",
                role_label="Participant",
                type=ActivityType.GENERAL,
                status=ActivityStatus.DRAFT,
            )
            s.add(host)
            await s.flush()
            assert child.id < host.id
            child.parent_activity_id = host.id
            s.add(child)
            await s.commit()
            child_id, host_id = child.id, host.id

        # Race 1: stale link_role(host=host_id, child=child_id) vs lock_cluster_activity(host_id, lock_all_children=True)
        barrier = asyncio.Barrier(2)

        async def do_stale_link():
            async with maker() as s:
                await asyncio.wait_for(barrier.wait(), timeout=10.0)
                try:
                    await link_role(
                        s,
                        fake_redis,
                        host_id=host_id,
                        request=ActivityRoleLinkRequest(
                            child_activity_id=child_id,
                            role_label="Duplicate",
                        ),
                    )
                    return "unexpected_ok"
                except ValidationError as exc:
                    return exc

        async def do_cluster_lock():
            async with maker() as s:
                await asyncio.wait_for(barrier.wait(), timeout=10.0)
                h, t, children = await activity_cluster_service.lock_cluster_activity(
                    s, host_id, lock_all_children=True
                )
                return (h.id, t.id, [c.id for c in children])

        stale_res, lock_res = await asyncio.wait_for(
            asyncio.gather(do_stale_link(), do_cluster_lock()),
            timeout=15.0,
        )
        assert isinstance(stale_res, ValidationError)
        assert "already linked" in stale_res.message.lower()
        assert lock_res == (host_id, host_id, [child_id])

        # Race 2: allow_rollback=False raises ConflictError on concurrent re-parenting
        # WITHOUT rolling back a prior Core SQL write in the same transaction!
        async with maker() as s:
            solo = Activity(
                org_id=org_id,
                created_by=admin_id,
                title="Concurrent Re-parent Target",
                type=ActivityType.GENERAL,
                status=ActivityStatus.DRAFT,
            )
            s.add(solo)
            await s.commit()
            solo_id = solo.id

        # Commit re-parenting BEFORE opening s_outer so the deferred trigger's Host row lock
        # cannot contend with s_outer's Core SQL write!
        async with maker() as s_reparent:
            solo_row = await s_reparent.get(Activity, solo_id)
            solo_row.parent_activity_id = host_id
            solo_row.role_label = "Latecomer"
            s_reparent.add(solo_row)
            await s_reparent.commit()

        async def _run_race2():
            async with maker() as s_outer:
                await s_outer.exec(
                    text("UPDATE activities SET title = 'Core SQL Touch' WHERE id = :id").bindparams(
                        id=host_id
                    )
                )
                orig_exec = s_outer.exec
                peek_done = False

                async def _stale_peek_exec(statement, *args, **kwargs):
                    nonlocal peek_done
                    if not peek_done and "FOR UPDATE" not in str(statement):
                        peek_done = True

                        class _FakeRes:
                            def all(self):
                                return [(solo_id, None)]

                        return _FakeRes()
                    return await orig_exec(statement, *args, **kwargs)

                s_outer.exec = _stale_peek_exec  # type: ignore[method-assign]
                with pytest.raises(ConflictError) as exc_race:
                    await activity_cluster_service.lock_cluster_activities_root_first(
                        s_outer, [solo_id], allow_rollback=False
                    )
                assert exc_race.value.details.get("error_code") == "CLUSTER_CONCURRENT_MODIFICATION"
                # Verify prior Core SQL write was NOT rolled back!
                s_outer.exec = orig_exec  # type: ignore[method-assign]
                seen_title = (
                    await s_outer.exec(
                        text("SELECT title FROM activities WHERE id = :id").bindparams(id=host_id)
                    )
                ).scalar_one()
                assert seen_title == "Core SQL Touch"
                await s_outer.rollback()

        await asyncio.wait_for(_run_race2(), timeout=15.0)
    finally:
        await fake_redis.aclose()
        await _teardown_isolated_schema(schema, admin_engine, engine)
