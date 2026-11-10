"""Academic lifecycle contracts plus isolation from existing major allocation."""
import asyncio
import itertools
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError as SchemaError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel import SQLModel, select, func
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.security import create_access_token
from app.core.config import settings
from app.exceptions import AuthorizationError, ConflictError, ValidationError
from app.models.academic_priority_application import AcademicPriorityApplication as Application
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.competition import CompetitionProfile
from app.models.enums import ActivityStatus, Department, PlatformType, RegistrationStatus, WaitlistStatus
from app.models.registration_waitlist import RegistrationWaitlist
from app.schemas.activity import ActivityCreateRequest, ActivityResponse, PrioritizationSettings
from app.services.academic_priority_service import AcademicPriorityService as Academic
from app.services.activity_service import ActivityService
from app.services.registration_service import RegistrationService
from app.utils.academic_level import infer_academic_level
from tests.database import temporary_postgres
from tests.factories import create_activity, create_student, create_registration, create_waitlist_entry


@pytest.mark.parametrize("student_id,expected", [
    ("202553010001", "BACHELOR"), ("202552010001", "MASTER"), ("202551010001", "PHD"),
    ("202513010001", "BACHELOR"), ("202582010001", "MASTER"),
    ("202555010001", None), ("202556010001", None), ("202559010001", None),
    ("202503010001", None), ("202563010001", None), ("STU-001", None),
    ("20255201001", None), ("2025520100010", None), ("２０２５５２０１０００１", None),
    (" 202552010001", None), ("000052010001", None), ("210052010001", None),
    (None, None), ("", None),
])
def test_verified_id_inference(student_id, expected):
    assert infer_academic_level(student_id) == expected


@pytest.mark.parametrize("levels", [list(c) for size in (1, 2, 3)
                                    for c in itertools.combinations(["BACHELOR", "MASTER", "PHD"], size)])
def test_all_equal_priority_subsets(levels):
    request = PrioritizationSettings(prioritization_mode="ACADEMIC_LEVEL", priority_academic_levels=levels)
    assert request.priority_academic_levels == levels


@pytest.mark.parametrize("settings", [
    {"prioritization_mode": "NONE", "priority_departments": ["CST"]},
    {"prioritization_mode": "MAJOR"}, {"prioritization_mode": "ACADEMIC_LEVEL"},
    {"priority_academic_levels": ["MASTER"], "priority_departments": ["AI"]},
    {"priority_academic_levels": ["UNKNOWN"]}, {"priority_departments": ["invalid"]},
])
def test_invalid_or_mixed_priority_settings(settings):
    with pytest.raises(SchemaError):
        PrioritizationSettings(**settings)


def test_old_clients_infer_major_and_academic_requires_window():
    assert PrioritizationSettings(priority_departments=["AI"]).prioritization_mode == "MAJOR"
    assert PrioritizationSettings().prioritization_mode == "NONE"
    with pytest.raises(SchemaError, match="registration_open"):
        ActivityCreateRequest(org_id=1, title="Activity", type="GENERAL", priority_academic_levels=["MASTER"])


async def academic_activity(session, **kwargs):
    activity = await create_activity(session, **kwargs)
    activity.priority_academic_levels = ["MASTER", "PHD"]
    session.add(activity)
    await session.flush()
    return activity


async def close(session, activity):
    activity.registration_close = datetime.now(timezone.utc) - timedelta(seconds=1)
    session.add(activity)
    await session.commit()


async def apply_students(session, redis_client, activity, ids):
    students = [await create_student(session, student_id=student_id) for student_id in ids]
    for student in students:
        result = await Academic.submit(session, redis_client, activity.id, student.id)
        assert result.status == "PENDING_PRIORITY"
    return students


async def test_pending_http_is_durable_visible_and_ignores_stale_redis(client, db_session, fake_redis):
    activity = await academic_activity(db_session, max_participants=1)
    student = await create_student(db_session, student_id="202552010001")
    token = create_access_token({"sub": student.user_id, "student_id": student.id})
    headers = {"Authorization": f"Bearer {token}"}
    response = await client.post(f"/api/activities/{activity.id}/register", headers=headers)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "PENDING_PRIORITY"
    assert "no" in body["message"] or "not" in body["message"]
    assert body["is_student_priority"] is True
    assert await fake_redis.xlen(settings.REDIS_REGISTRATION_STREAM) == 0
    assert (await db_session.exec(select(func.count()).select_from(ActivityRegistration))).one() == 0
    duplicate = await client.post(f"/api/activities/{activity.id}/register", headers=headers)
    assert duplicate.json()["ticket_number"] == body["ticket_number"]
    # An old receipt must never turn a pending academic application into a confirmation.
    await fake_redis.hset(f"activity:{activity.id}:participants", str(student.id), '{"status":"REGISTERED"}')
    details = (await client.get(f"/api/activities/{activity.id}/for-student", headers=headers)).json()
    status = details["registration_status"]
    assert status["user_state"] == "PENDING_PRIORITY"
    assert status["is_pending"] is False
    assert status["actions"]["can_withdraw"] is True
    mine = await RegistrationService.get_student_registrations(db_session, student.id)
    assert mine.total_registered == 0
    assert mine.priority_applications[0].status == "PENDING_PRIORITY"
    president = await RegistrationService.get_activity_registrations(db_session, activity.id)
    assert president.pending_priority_count == 1
    assert president.registered_count == 0
    await close(db_session, activity)
    await Academic.finalize(db_session, activity.id)
    details = (await client.get(f"/api/activities/{activity.id}/for-student", headers=headers)).json()
    assert details["registration_status"]["user_state"] == "REGISTERED"
    assert details["registration_status"]["allocation_finalized"] is True


async def test_create_and_publish_academic_activity_via_api(client, admin_token, test_organization, fake_redis):
    from app.core.scheduler import scheduler
    from app.services.academic_priority_scheduler import finalize_academic_registrations
    now = datetime.now(timezone.utc)
    headers = {"Authorization": f"Bearer {admin_token}"}
    body = {
        "org_id": test_organization.id, "title": "Academic workshop", "type": "WORKSHOP",
        "registration_open": (now - timedelta(days=1)).isoformat(),
        "registration_close": (now + timedelta(days=1)).isoformat(),
        "prioritization_mode": "ACADEMIC_LEVEL", "priority_academic_levels": ["MASTER", "PHD"],
    }
    rejected = await client.post("/api/activities", headers=headers, json={**body, "requires_approval": True})
    assert rejected.status_code == 422
    response = await client.post("/api/activities", headers=headers, json=body)
    assert response.status_code == 201, response.text
    activity_id = response.json()["id"]
    assert response.json()["prioritization_mode"] == "ACADEMIC_LEVEL"
    start = now + timedelta(days=3)
    response = await client.post(f"/api/activities/{activity_id}/sessions", headers=headers, json={
        "session_date": start.date().isoformat(), "start_time": start.isoformat(),
        "end_time": (start + timedelta(hours=2)).isoformat(),
    })
    assert response.status_code == 201, response.text
    try:
        response = await client.patch(f"/api/activities/{activity_id}/publish", headers=headers)
        assert response.status_code == 200, response.text
        job = scheduler.get_job(f"academic_priority_finalize_{activity_id}")
        assert job is not None and job.func == finalize_academic_registrations
        assert scheduler.get_job(f"priority_finalize_{activity_id}") is None
        config = await fake_redis.hgetall(f"activity:{activity_id}:config")
        assert config["prioritization_mode"] == "ACADEMIC_LEVEL"
    finally:
        for job in scheduler.get_jobs():
            if list(job.args) == [activity_id]:
                scheduler.remove_job(job.id)


async def test_tiers_fifo_snapshot_waitlist_order_and_promotions(db_session, fake_redis):
    activity = await academic_activity(db_session, max_participants=1, waitlist_max=3)
    bachelor, master, phd, unknown = await apply_students(db_session, fake_redis, activity, [
        "202553010001", "202552010001", "202551010001", "STU-UNKNOWN",
    ])
    # The snapshot, not a changed ID, controls allocation.
    master.student_id = "202553010002"
    db_session.add(master)
    await db_session.commit()
    await close(db_session, activity)
    assert await Academic.finalize(db_session, activity.id) == {
        "activity_id": activity.id, "registered": 1, "waitlisted": 3, "not_selected": 0,
    }
    assert (await Academic.application(db_session, activity.id, master.id)).status == "REGISTERED"
    assert await Academic.waitlist_position(db_session, activity.id, phd.id) == 1
    assert await Academic.waitlist_position(db_session, activity.id, bachelor.id) == 2
    assert await Academic.waitlist_position(db_session, activity.id, unknown.id) == 3
    assert await RegistrationService._calculate_waitlist_position(db_session, activity.id, bachelor.id) == 2
    await RegistrationService.withdraw_registration(db_session, fake_redis, activity.id, master.id)
    assert (await Academic.application(db_session, activity.id, phd.id)).status == "REGISTERED"
    await RegistrationService.leave_waitlist(db_session, fake_redis, activity.id, bachelor.id)
    assert await Academic.waitlist_position(db_session, activity.id, unknown.id) == 1
    assert (await Academic.finalize(db_session, activity.id))["skipped"] is True
    assert (await Academic.application(db_session, activity.id, phd.id)).status == "REGISTERED"


@pytest.mark.parametrize("capacity,has_waitlist,waitlist_max,expected", [
    (1, False, 1, (1, 0, 3)), (1, True, 1, (1, 1, 2)),
    (1, True, None, (1, 3, 0)), (None, True, 1, (4, 0, 0)),
])
async def test_capacity_and_overflow(db_session, fake_redis, capacity, has_waitlist, waitlist_max, expected):
    activity = await academic_activity(db_session, max_participants=capacity,
                                       has_waitlist=has_waitlist, waitlist_max=waitlist_max)
    await apply_students(db_session, fake_redis, activity, [f"20255{level}01000{i}" for i, level in enumerate([3, 2, 1, 3])])
    await close(db_session, activity)
    result = await Academic.finalize(db_session, activity.id)
    assert tuple(result[key] for key in ["registered", "waitlisted", "not_selected"]) == expected


async def test_early_job_and_withdrawn_pending_never_confirm(db_session, fake_redis):
    activity = await academic_activity(db_session, max_participants=1)
    student, = await apply_students(db_session, fake_redis, activity, ["202552010001"])
    assert (await Academic.finalize(db_session, activity.id))["skipped"] is True
    result = await RegistrationService.withdraw_registration(db_session, fake_redis, activity.id, student.id)
    assert result.registration_id == 0
    with pytest.raises(ConflictError):
        await Academic.submit(db_session, fake_redis, activity.id, student.id)
    await close(db_session, activity)
    assert (await Academic.finalize(db_session, activity.id))["registered"] == 0


async def test_exact_close_rejects_new_submission_and_duplicate_remains_stable(db_session, fake_redis):
    activity = await academic_activity(db_session)
    student, = await apply_students(db_session, fake_redis, activity, ["202552010001"])
    new_student = await create_student(db_session)
    await close(db_session, activity)
    with pytest.raises(ValidationError, match="not currently open"):
        await Academic.submit(db_session, fake_redis, activity.id, new_student.id)
    existing = await Academic.submit(db_session, fake_redis, activity.id, student.id)
    assert existing.status == "PENDING_PRIORITY"


async def test_expiry_catchup_and_cancellation(db_session, fake_redis):
    from app.services.academic_priority_scheduler import expire_academic_waitlist
    activity = await academic_activity(db_session, max_participants=1)
    master, phd = await apply_students(db_session, fake_redis, activity, ["202552010001", "202551010001"])
    await close(db_session, activity)
    await Academic.finalize(db_session, activity.id)
    # Move the schedule past its withdrawal deadline while retaining a valid close.
    activity.start_date = datetime.now(timezone.utc) + timedelta(minutes=30)
    activity.registration_close = datetime.now(timezone.utc) - timedelta(hours=2)
    db_session.add(activity)
    await db_session.commit()
    status = await Academic.student_status(db_session, activity, phd.id)
    assert status.user_state == "EXPIRED"
    replay = await Academic.submit(db_session, fake_redis, activity.id, phd.id)
    assert replay.status == "EXPIRED" and replay.waitlist_position is None
    mine = await RegistrationService.get_student_registrations(db_session, phd.id)
    assert mine.total_waitlisted == 0 and mine.priority_applications[0].status == "EXPIRED"
    roster = await RegistrationService.get_activity_registrations(db_session, activity.id)
    assert roster.waitlist_count == 0
    with pytest.raises(ValidationError):
        await Academic.remove(db_session, activity.id, phd.id, leave_waitlist=True)
    assert await expire_academic_waitlist(db_session, activity.id) == 1
    await Academic.remove(db_session, activity.id, master.id, cancelled_by=activity.created_by, reason="Cancelled by organizer")
    assert (await Academic.application(db_session, activity.id, phd.id)).status == "EXPIRED"
    assert (await Academic.application(db_session, activity.id, master.id)).status == "CANCELLED"


async def test_configuration_endpoint_and_legacy_mode(client, db_session, fake_redis):
    activity = await create_activity(db_session, status=ActivityStatus.DRAFT, priority_departments=["CST"])
    activity_id = activity.id
    token = create_access_token({"sub": activity.created_by})
    headers = {"Authorization": f"Bearer {token}"}
    assert ActivityResponse.model_validate(activity).prioritization_mode == "MAJOR"
    settings = {"prioritization_mode": "ACADEMIC_LEVEL", "priority_departments": [],
                "priority_academic_levels": ["MASTER", "PHD", "MASTER"]}
    response = await client.patch(f"/api/activities/{activity.id}/prioritization", headers=headers, json=settings)
    assert response.status_code == 200, response.text
    assert response.json()["priority_academic_levels"] == ["MASTER", "PHD"]
    activity.status = ActivityStatus.PUBLISHED
    db_session.add(activity)
    await db_session.commit()
    response = await client.patch(f"/api/activities/{activity.id}/prioritization", headers=headers,
                                  json={"prioritization_mode": "NONE"})
    assert response.status_code == 400, response.text
    await db_session.rollback()
    response = await client.patch(f"/api/activities/{activity_id}/registration-close", headers=headers,
                                  json={"registration_close": (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()})
    assert response.status_code == 400, response.text


async def test_preconditions_and_no_legacy_bypass(db_session, fake_redis):
    from app.services.member_invite_service import MemberInviteService
    activity = await academic_activity(db_session)
    student = await create_student(db_session, student_id="202552010001")
    activity_id, student_id = activity.id, student.id
    await db_session.commit()
    with pytest.raises(ValidationError, match="invite"):
        await Academic.submit(db_session, fake_redis, activity.id, student.id, "token")
    with pytest.raises(ValidationError):
        await MemberInviteService.generate_invite_token(db_session, activity)
    with pytest.raises(ValidationError):
        await RegistrationService.register_for_activity(db_session, activity.id, student.id)
    assert await RegistrationService.save_atomic_registration(db_session, {
        "activity_id": activity.id, "student_id": student.id, "status": "REGISTERED",
        "registered_at_sec": int(datetime.now(timezone.utc).timestamp()),
    }) is False
    activity = await db_session.get(Activity, activity_id)
    student = await db_session.get(type(student), student_id)
    activity.required_platform_for_competition = PlatformType.HACKERRANK
    db_session.add(activity)
    await db_session.commit()
    with pytest.raises(ValidationError, match="competition"):
        await Academic.submit(db_session, fake_redis, activity.id, student.id)
    db_session.add(CompetitionProfile(student_id=student.id, platform=PlatformType.HACKERRANK, handle="valid"))
    await db_session.commit()
    assert (await Academic.submit(db_session, fake_redis, activity.id, student.id)).status == "PENDING_PRIORITY"


async def test_finalization_rollback_is_retryable(db_session, fake_redis, monkeypatch):
    activity = await academic_activity(db_session, max_participants=1)
    await apply_students(db_session, fake_redis, activity, ["202552010001", "202551010001"])
    await close(db_session, activity)
    activity_id = activity.id
    original_commit = db_session.commit

    async def fail_after_flush():
        await db_session.flush()
        raise RuntimeError("simulated commit failure")

    monkeypatch.setattr(db_session, "commit", fail_after_flush)
    with pytest.raises(RuntimeError):
        await Academic.finalize(db_session, activity.id)
    await db_session.rollback()
    monkeypatch.setattr(db_session, "commit", original_commit)
    assert (await db_session.exec(select(func.count()).select_from(ActivityRegistration))).one() == 0
    assert all(a.status == "PENDING_PRIORITY" for a in (await db_session.exec(select(Application))).all())
    assert (await Academic.finalize(db_session, activity_id))["registered"] == 1


async def test_major_finalization_keeps_existing_department_behavior(db_session):
    from app.services.scheduler_service import finalize_priority_registrations
    activity = await create_activity(db_session, max_participants=1, priority_departments=["AI"])
    early = await create_student(db_session, department=Department.OTHERS)
    late = await create_student(db_session, department=Department.AI)
    await create_registration(db_session, activity=activity, student=early)
    await create_waitlist_entry(db_session, activity=activity, student=late)
    await db_session.commit()
    result = await finalize_priority_registrations(activity.id)
    assert result["promoted"] == 1 and result["demoted"] == 1
    assert (await db_session.exec(select(ActivityRegistration).where(
        ActivityRegistration.student_id == late.id))).one().status == RegistrationStatus.REGISTERED
    assert (await db_session.exec(select(func.count()).select_from(Application))).one() == 0


async def test_recovery_retries_failures_and_continues_other_activities(db_session, fake_redis, monkeypatch):
    from app.services import academic_priority_scheduler as jobs
    first = await academic_activity(db_session, max_participants=1)
    second = await academic_activity(db_session, max_participants=1)
    await apply_students(db_session, fake_redis, first, ["202552010001"])
    await apply_students(db_session, fake_redis, second, ["202552010002"])
    await close(db_session, first)
    await close(db_session, second)
    original = jobs.finalize_academic_registrations
    attempts = []

    async def fail_first_once(activity_id):
        if activity_id == first.id and not attempts:
            attempts.append(activity_id)
            raise RuntimeError("temporary failure")
        return await original(activity_id)

    monkeypatch.setattr(jobs, "finalize_academic_registrations", fail_first_once)
    await jobs.sweep_academic_allocations()
    await db_session.refresh(first)
    await db_session.refresh(second)
    assert first.academic_priority_finalized_at is None
    assert second.academic_priority_finalized_at is not None
    await jobs.sweep_academic_allocations()
    await db_session.refresh(first)
    assert first.academic_priority_finalized_at is not None
    assert (await db_session.exec(select(func.count()).select_from(ActivityRegistration))).one() == 2


async def test_blocks_still_prevent_new_academic_applications(db_session, fake_redis):
    from app.services.block_service import BlockService
    from app.schemas.block import BlockCreateRequest
    activity = await academic_activity(db_session)
    student = await create_student(db_session, student_id="202552010001")
    blocker = await create_student(db_session)
    await BlockService.create_blocks(
        db_session, fake_redis, activity.org_id, blocker.id, activity.created_by,
        BlockCreateRequest(student_ids=[student.id], reason="Organization restriction",
                           expires_at=datetime.now(timezone.utc) + timedelta(days=1)),
    )
    with pytest.raises(AuthorizationError, match="Organization restriction"):
        await Academic.submit(db_session, fake_redis, activity.id, student.id)
    assert (await db_session.exec(select(func.count()).select_from(Application))).one() == 0


async def test_fifo_tie_breaker_and_existing_confirmed_seat_are_stable(db_session, fake_redis):
    activity = await academic_activity(db_session, max_participants=2)
    existing = await create_student(db_session)
    await create_registration(db_session, activity=activity, student=existing)
    master, phd = await apply_students(db_session, fake_redis, activity, ["202552010001", "202551010001"])
    a = await Academic.application(db_session, activity.id, master.id)
    b = await Academic.application(db_session, activity.id, phd.id)
    b.submitted_at = a.submitted_at
    db_session.add(b)
    await close(db_session, activity)
    await Academic.finalize(db_session, activity.id)
    rows = (await db_session.exec(select(ActivityRegistration).where(
        ActivityRegistration.status == RegistrationStatus.REGISTERED))).all()
    assert {row.student_id for row in rows} == {existing.id, master.id}
    assert await Academic.waitlist_position(db_session, activity.id, phd.id) == 1


async def test_priority_edit_requires_ownership(client, db_session):
    activity = await academic_activity(db_session, status=ActivityStatus.DRAFT)
    unrelated = await create_student(db_session)
    token = create_access_token({"sub": unrelated.user_id, "student_id": unrelated.id})
    response = await client.patch(f"/api/activities/{activity.id}/prioritization",
                                  headers={"Authorization": f"Bearer {token}"},
                                  json={"prioritization_mode": "NONE"})
    assert response.status_code == 403


async def test_real_postgres_concurrency_capacity_duplicates_and_finalizer(fake_redis, monkeypatch):
    """Independent connections and real commits, not the shared savepoint fixture."""
    from app.services import notification_service
    monkeypatch.setattr(notification_service, "notify_waitlist_promoted_background", lambda *_: None)
    with temporary_postgres() as url:
        engine = create_async_engine(url)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(SQLModel.metadata.create_all)
            async with AsyncSession(engine, expire_on_commit=False) as session:
                activity = await academic_activity(session, max_participants=3, waitlist_max=10)
                students = [await create_student(session, student_id=f"20255{1 if i % 2 else 3}01{i:04d}")
                            for i in range(12)]
                activity_id = activity.id
                student_ids = [student.id for student in students]
                await session.commit()

            async def submit(student_id):
                async with AsyncSession(engine, expire_on_commit=False) as session:
                    return await Academic.submit(session, fake_redis, activity_id, student_id)

            # Multiple simultaneous submissions for the same student are idempotent.
            responses = await asyncio.gather(*(submit(student_ids[0]) for _ in range(8)))
            assert len({response.ticket_number for response in responses}) == 1
            await asyncio.gather(*(submit(student_id) for student_id in student_ids[1:]))
            async with AsyncSession(engine, expire_on_commit=False) as session:
                activity = await session.get(Activity, activity_id)
                await close(session, activity)

            async def finalize():
                async with AsyncSession(engine, expire_on_commit=False) as session:
                    return await Academic.finalize(session, activity_id)

            results = await asyncio.gather(*(finalize() for _ in range(5)))
            assert sum(not result.get("skipped", False) for result in results) == 1
            async with AsyncSession(engine, expire_on_commit=False) as session:
                applications = (await session.exec(select(Application).order_by(Application.allocation_rank))).all()
                assert len(applications) == 12
                confirmed = (await session.exec(select(ActivityRegistration))).all()
                assert len(confirmed) == 3
                assert all(reg.is_priority for reg in confirmed)
                assert len(await Academic.waiting(session, activity_id)) == 9
                remove_ids = [reg.student_id for reg in confirmed]

            async def withdraw(student_id):
                async with AsyncSession(engine, expire_on_commit=False) as session:
                    return await Academic.remove(session, activity_id, student_id)

            await asyncio.gather(*(withdraw(student_id) for student_id in remove_ids))
            async with AsyncSession(engine) as session:
                active = (await session.exec(select(ActivityRegistration).where(
                    ActivityRegistration.status == RegistrationStatus.REGISTERED))).all()
                assert len(active) == 3
                assert len({reg.student_id for reg in active}) == 3
                assert len(await Academic.waiting(session, activity_id)) == 6
                positions = [await Academic.waitlist_position(session, activity_id, app.student_id)
                             for app in applications if app.status == "WAITLISTED" and app.allocation_rank > 6]
                assert positions == list(range(1, 7))

            # A contender holding stale activity data must recheck close after
            # waiting on the same row lock as allocation/configuration changes.
            async with AsyncSession(engine, expire_on_commit=False) as holder:
                other = await academic_activity(holder)
                extra = await create_student(holder)
                other_id, extra_id = other.id, extra.id
                await holder.commit()
                await Academic.lock_activity(holder, other_id)
                ready = asyncio.Event()

                async def stale_contender():
                    async with AsyncSession(engine, expire_on_commit=False) as contender:
                        await contender.get(Activity, other_id)
                        ready.set()
                        return await Academic.submit(contender, fake_redis, other_id, extra_id)

                task = asyncio.create_task(stale_contender())
                await ready.wait()
                other.registration_close = datetime.now(timezone.utc) - timedelta(seconds=1)
                holder.add(other)
                await holder.commit()
                with pytest.raises(ValidationError, match="not currently open"):
                    await task
        finally:
            await engine.dispose()
