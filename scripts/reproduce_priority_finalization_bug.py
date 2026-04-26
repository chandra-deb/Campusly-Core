"""
Reproduce the priority finalization ordering bug caused by pre-finalization withdrawals.

This script is intentionally self-contained:
- It creates a temporary SQLite database.
- It does not touch the real Postgres database from .env.
- It does not require Redis.

Scenario:
1. Some students from the OTHERS department are already registered before the
   activity fills up, alongside priority (CST) registrations.
2. Some of the OTHERS registered students withdraw before finalization.
3. The system promotes waitlist #1 and #2 before finalization.
4. The promotion code writes registered_at=datetime.now(), losing their original
   waitlist joined_at order.
5. Priority finalization then compares promoted students' new registered_at
   against still-waiting students' old joined_at, so later waitlisters can beat
   earlier promoted waitlisters.

Run:
    uv run python scripts/reproduce_priority_finalization_bug.py
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
os.environ["DEBUG"] = "false"

from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.ext.asyncio.session import async_sessionmaker
from sqlalchemy.pool import NullPool
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import *  # noqa: F401,F403 - register all SQLModel tables
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.enums import ActivityStatus, ActivityType, Department, RegistrationStatus, UserType, WaitlistStatus
from app.models.organization import Organization
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.student import Student
from app.models.user import User
from app.services.registration_service import RegistrationService
import app.services.scheduler_service as scheduler_service


class DummyRedis:
    """Small Redis stand-in for _promote_from_waitlist(), which only calls hset."""

    async def hset(self, *args, **kwargs):
        return 1


async def create_student(session: AsyncSession, label: str, department: Department = Department.CST) -> Student:
    user = User(
        id=str(uuid.uuid4()),
        email=f"{label.lower().replace(' ', '_')}@example.test",
        password_hash="not-used",
        name=label,
        user_type=UserType.STUDENT,
        is_active=True,
    )
    session.add(user)
    await session.flush()

    student = Student(
        user_id=user.id,
        student_id=label,
        department=department,
        year=2,
    )
    session.add(student)
    await session.flush()
    return student


async def seed(session: AsyncSession) -> tuple[Activity, list[ActivityRegistration], list[RegistrationWaitlist]]:
    admin = User(
        id=str(uuid.uuid4()),
        email="admin@example.test",
        password_hash="not-used",
        name="Admin User",
        user_type=UserType.ADMIN,
        is_active=True,
    )
    session.add(admin)
    await session.flush()

    org = Organization(
        name="Priority Repro Org",
        description="Reproduction organization",
        created_by=admin.id,
        is_active=True,
    )
    session.add(org)
    await session.flush()

    activity = Activity(
        org_id=org.id,
        created_by=admin.id,
        title="Priority Finalization Repro",
        description="Reproduces waitlist ordering bug",
        type=ActivityType.GENERAL,
        max_participants=5,
        has_waitlist=True,
        waitlist_max=20,
        registration_open=datetime(2026, 1, 1, 9, 0, 0),
        registration_close=datetime(2026, 1, 1, 10, 0, 0),
        start_date=datetime(2026, 1, 2, 9, 0, 0),
        end_date=datetime(2026, 1, 2, 12, 0, 0),
        status=ActivityStatus.PUBLISHED,
        priority_departments=[Department.CST.value],
    )
    session.add(activity)
    await session.flush()

    base = datetime(2026, 1, 1, 9, 0, 0)

    registrations: list[ActivityRegistration] = []
    for index in range(1, 6):
        department = Department.OTHERS if index in (1, 3) else Department.CST
        student = await create_student(session, f"REG-{index}", department=department)
        reg = ActivityRegistration(
            student_id=student.id,
            activity_id=activity.id,
            status=RegistrationStatus.REGISTERED,
            registered_at=base + timedelta(seconds=index),
            is_priority=(department == Department.CST),
            used_member_invite=False,
        )
        session.add(reg)
        registrations.append(reg)

    waitlist_entries: list[RegistrationWaitlist] = []
    for position in range(1, 11):
        department = Department.OTHERS if position <= 4 else Department.CST
        student = await create_student(session, f"WL-{position:02d}", department=department)
        entry = RegistrationWaitlist(
            student_id=student.id,
            activity_id=activity.id,
            status=WaitlistStatus.WAITING,
            joined_at=base + timedelta(seconds=5 + position),
        )
        session.add(entry)
        waitlist_entries.append(entry)

    # Add a few additional non-priority waitlist students to simulate a broader mixed pool.
    for position in range(11, 15):
        student = await create_student(session, f"WL-{position:02d}", department=Department.OTHERS)
        entry = RegistrationWaitlist(
            student_id=student.id,
            activity_id=activity.id,
            status=WaitlistStatus.WAITING,
            joined_at=base + timedelta(seconds=5 + position),
        )
        session.add(entry)
        waitlist_entries.append(entry)

    await session.commit()
    return activity, registrations, waitlist_entries


async def print_state(session: AsyncSession, activity_id: int, title: str) -> None:
    print(f"\n{title}")
    print("-" * len(title))

    reg_stmt = (
        select(ActivityRegistration, Student.student_id, Student.department)
        .join(Student, ActivityRegistration.student_id == Student.id)
        .where(ActivityRegistration.activity_id == activity_id)
        .order_by(ActivityRegistration.registered_at)
    )
    reg_rows = (await session.exec(reg_stmt)).all()
    print("REGISTERED rows, ordered by registered_at:")
    for reg, student_code, department in reg_rows:
        print(f"  {student_code:>6} | {reg.status.value:<10} | dept={department.value:<3} | registered_at={reg.registered_at}")

    wait_stmt = (
        select(RegistrationWaitlist, Student.student_id, Student.department)
        .join(Student, RegistrationWaitlist.student_id == Student.id)
        .where(RegistrationWaitlist.activity_id == activity_id)
        .order_by(RegistrationWaitlist.joined_at)
    )
    wait_rows = (await session.exec(wait_stmt)).all()
    print("WAITLIST rows, ordered by joined_at:")
    for entry, student_code, department in wait_rows:
        print(f"  {student_code:>6} | {entry.status.value:<10} | dept={department.value:<3} | joined_at={entry.joined_at}")


async def main() -> None:
    temp_dir = tempfile.TemporaryDirectory(prefix="cams-priority-repro-")
    db_path = Path(temp_dir.name) / "repro.db"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        echo=False,
        poolclass=NullPool,
    )
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)

    # finalize_priority_registrations opens its own session through this module-level factory.
    scheduler_service.async_session_maker = session_maker

    async with session_maker() as session:
        activity, registrations, _ = await seed(session)
        activity_id = activity.id
        assert activity_id is not None

        await print_state(session, activity_id, "Initial state")

        print("\nSimulating two pre-finalization withdrawals and manual OTHERS promotions...")
        for reg in registrations[:2]:
            reg.status = RegistrationStatus.WITHDRAWN
            session.add(reg)

        await session.flush()

        waitlist_stmt = (
            select(RegistrationWaitlist)
            .where(
                RegistrationWaitlist.activity_id == activity_id,
                RegistrationWaitlist.status == WaitlistStatus.WAITING,
            )
            .order_by(RegistrationWaitlist.joined_at)
            .limit(2)
        )
        waitlist_rows = (await session.exec(waitlist_stmt)).all()

        for entry in waitlist_rows:
            entry.status = WaitlistStatus.PROMOTED
            entry.promoted_at = datetime.now(timezone.utc)
            session.add(entry)

            registration = ActivityRegistration(
                activity_id=activity_id,
                student_id=entry.student_id,
                status=RegistrationStatus.REGISTERED,
                registered_at=entry.joined_at,
                is_priority=False,
            )
            session.add(registration)

        await session.commit()
        await print_state(session, activity_id, "After withdrawals/promotions, before finalization")

    print("\nRunning finalize_priority_registrations()...")
    summary = await scheduler_service.finalize_priority_registrations(activity_id)
    print(f"Finalizer summary: {summary}")

    async with session_maker() as session:
        await print_state(session, activity_id, "After finalization")

        print("\nSimulating two post-finalization withdrawals...")
        post_withdraw_stmt = (
            select(ActivityRegistration)
            .where(
                ActivityRegistration.activity_id == activity_id,
                ActivityRegistration.status == RegistrationStatus.REGISTERED,
            )
            .order_by(ActivityRegistration.registered_at)
            .limit(2)
        )
        post_withdraw_regs = (await session.exec(post_withdraw_stmt)).all()

        for reg in post_withdraw_regs:
            reg.status = RegistrationStatus.WITHDRAWN
            session.add(reg)

        await session.flush()

        await RegistrationService._promote_from_waitlist(session, activity_id, DummyRedis())
        await RegistrationService._promote_from_waitlist(session, activity_id, DummyRedis())
        await session.commit()

        await print_state(session, activity_id, "After post-finalization withdrawals/promotions")

        registered_codes_stmt = (
            select(Student.student_id)
            .join(ActivityRegistration, ActivityRegistration.student_id == Student.id)
            .where(ActivityRegistration.activity_id == activity_id)
            .where(ActivityRegistration.status == RegistrationStatus.REGISTERED)
            .order_by(ActivityRegistration.registered_at)
        )
        registered_codes = list((await session.exec(registered_codes_stmt)).all())

    expected_still_waiting = {"WL-01", "WL-02", "WL-03", "WL-04"}
    expected_promoted = {"WL-05", "WL-06"}
    still_waiting_stmt = (
        select(Student.student_id)
        .join(RegistrationWaitlist, RegistrationWaitlist.student_id == Student.id)
        .where(RegistrationWaitlist.activity_id == activity_id)
        .where(RegistrationWaitlist.status == WaitlistStatus.WAITING)
    )
    still_waiting_codes = set((await session.exec(still_waiting_stmt)).all())

    if expected_promoted.issubset(set(registered_codes)) and expected_still_waiting.issubset(still_waiting_codes):
        print(
            "\nResult:\n"
            "  Fixed: OTHERS students at the front of the waitlist were not promoted.\n"
            "  Priority CST waitlist entries WL-05 and WL-06 were promoted and\n"
            "  remained registered after finalization.\n"
        )
    else:
        print(
            "\nBug reproduced or test mismatch:\n"
            "  The non-priority waitlist ordering did not behave as expected.\n"
            "  Expected WL-05/WL-06 promoted and WL-01..WL-04 remaining WAITING.\n"
        )

    await engine.dispose()
    temp_dir.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
