"""Shared deferred allocation, exercised with disposable PostgreSQL and FakeRedis."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError as SchemaError
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel import select, delete
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token
from app.exceptions import NotFoundError, ValidationError
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.enums import Department, RegistrationStatus, WaitlistStatus
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.student import Student
from app.models.user import User
from app.models.organization import Organization
from app.schemas.activity import ActivityCreateRequest, ActivityResponse
from app.services import activity_service, scheduler_service
from app.services.activity_service import ActivityService
from app.services.registration_service import RegistrationService
from app.utils.academic_level import infer_academic_level
from app.workers import registration_worker as worker
from tests.factories import create_activity, create_student, create_registration, warm_activity_cache


@pytest.mark.parametrize("university_id,expected", [
    ("202412000001", "MASTER"), ("202413000001", "BACHELOR"),
    ("202411000001", "PHD"), ("190091000001", "PHD"), ("209972000001", "MASTER"),
    ("189912000001", None), ("210012000001", None),
    ("202402000001", None), ("202462000001", None),
    ("202414000001", None), ("202410000001", None),
    ("２０２４１２０００００１", None), ("20241200001", None),
    ("2024120000001", None), (" 202412000001", None),
    ("202412000001\n", None), ("STU-0001", None), (None, None),
])
def test_conservative_level_inference(university_id, expected):
    assert infer_academic_level(university_id) == expected


def test_configuration_accepts_combined_deduplicates_and_rejects_invalid():
    now = datetime.now(timezone.utc)
    data = dict(org_id=1, title="Priority", type="WORKSHOP",
                registration_open=now, registration_close=now + timedelta(days=1),
                priority_departments=["AI", "AI"], priority_academic_levels=["MASTER", "PHD", "MASTER"])
    request = ActivityCreateRequest(**data)
    assert request.priority_departments == ["AI"]
    assert request.priority_academic_levels == ["MASTER", "PHD"]
    for override in ({"priority_academic_levels": ["UNKNOWN"]}, {"priority_departments": ["invalid"]},
                     {"requires_approval": True}, {"registration_close": None},
                     {"registration_close": now - timedelta(seconds=1)}):
        with pytest.raises(SchemaError):
            ActivityCreateRequest(**(data | override))
    assert ActivityCreateRequest(**(data | {"priority_academic_levels": []})).priority_departments == ["AI"]


async def accepted(db, redis, activity, student):
    result = await RegistrationService.register_atomic(redis, activity.id, student.id, session=db)
    receipt = json.loads(await redis.hget(f"activity:{activity.id}:participants", str(student.id)))
    return result, receipt


def advance_clock(monkeypatch, activity, seconds=61):
    """Move application clocks; Redis acceptance timestamps stay real and original."""
    target = activity.registration_close + timedelta(seconds=seconds)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return target if tz else target.replace(tzinfo=None)
    from app.api.endpoints import activities
    for module in (scheduler_service, activity_service, activities):
        monkeypatch.setattr(module, "datetime", Clock)
    return target


@pytest.mark.parametrize("majors,levels", [(["AI"], []), ([], ["MASTER"]), (["AI"], ["MASTER", "PHD"])])
async def test_priority_intake_has_no_capacity_limit_and_pending_is_not_confirmed(
    db_session, fake_redis, majors, levels,
):
    activity = await create_activity(db_session, max_participants=1, has_waitlist=False,
        priority_departments=majors, priority_academic_levels=levels)
    await warm_activity_cache(fake_redis, activity)
    students = [await create_student(db_session) for _ in range(3)]  # unknown levels are eligible
    for student in students:
        result, payload = await accepted(db_session, fake_redis, activity, student)
        assert result.status == "PENDING_PRIORITY" and result.waitlist_position is None
        assert result.final_position_at == activity.registration_close + timedelta(seconds=60)
        assert await RegistrationService.save_atomic_registration(db_session, payload)
    listed = await RegistrationService.get_student_registrations(db_session, students[0].id)
    assert listed.total_registered == 0 and listed.total_pending_priority == 1
    president = await RegistrationService.get_activity_registrations(db_session, activity.id)
    assert president.registered_count == 0 and president.pending_priority_count == 3
    participants = await RegistrationService.get_activity_participants(db_session, activity.id)
    assert participants.participant_count == 0
    assert participants.is_priority_activity and participants.pending_priority_count == 3
    assert len(participants.pending_priority) == 3 and participants.participants == []
    assert participants.available_spots == 1 and not participants.is_full
    assert set(participants.pending_priority[0].model_dump()) == {
        "student_name", "student_department", "student_academic_level", "registered_at"
    }
    from app.services.attendance_service import AttendanceService
    # Attendance explicitly requires a confirmed registration.
    assert not await AttendanceService.check_student_registration(db_session, students[0].id, activity.id)
    assert await ActivityService._count_registrations(db_session, activity.id) == 0
    status = await ActivityService.get_student_registration_status(db_session, activity.id, students[0].id)
    assert status.user_state == "PENDING_PRIORITY" and status.actions.can_withdraw
    outsider = await create_student(db_session)
    status = await ActivityService.get_student_registration_status(db_session, activity.id, outsider.id)
    assert status.actions.can_register


async def test_duplicate_preserves_time_ticket_snapshots_and_single_stream_event(db_session, fake_redis):
    activity = await create_activity(db_session, priority_departments=["AI"], priority_academic_levels=["MASTER"])
    student = await create_student(db_session, student_id="202412000001", department=Department.AI)
    await warm_activity_cache(fake_redis, activity)
    original, payload = await accepted(db_session, fake_redis, activity, student)
    student.student_id, student.department = "202413000001", Department.OTHERS
    await db_session.flush()
    repeated, again = await accepted(db_session, fake_redis, activity, student)
    assert again == payload
    assert repeated.ticket_number == original.ticket_number
    assert repeated.registered_at == original.registered_at
    assert repeated.is_student_priority and repeated.is_student_level_priority
    assert await fake_redis.xlen(settings.REDIS_REGISTRATION_STREAM) == 1
    assert await RegistrationService.save_atomic_registration(db_session, payload)
    assert await RegistrationService.save_atomic_registration(db_session, again)
    rows = (await db_session.exec(select(ActivityRegistration))).all()
    assert len(rows) == 1 and rows[0].is_level_priority and rows[0].is_priority


async def test_validated_member_invite_is_captured_once_and_retry_cannot_upgrade(db_session, fake_redis):
    from tests.factories import assign_president
    org_activity = await create_activity(db_session, priority_academic_levels=["MASTER"], member_invite_token="valid-invite")
    student = await create_student(db_session)
    await assign_president(db_session, student=student, organization=await db_session.get(Organization, org_activity.org_id))
    await warm_activity_cache(fake_redis, org_activity)
    with pytest.raises(ValidationError):
        await RegistrationService.register_atomic(fake_redis, org_activity.id, student.id, db_session, "wrong-invite")
    assert await fake_redis.xlen(settings.REDIS_REGISTRATION_STREAM) == 0
    # Accepted without an invite; submitting an invite later cannot improve rank.
    original, _ = await accepted(db_session, fake_redis, org_activity, student)
    repeated = await RegistrationService.register_atomic(fake_redis, org_activity.id, student.id, db_session, "valid-invite")
    assert repeated.ticket_number == original.ticket_number and not repeated.used_member_invite
    assert await fake_redis.xlen(settings.REDIS_REGISTRATION_STREAM) == 1
    second = await create_student(db_session)
    await assign_president(db_session, student=second, organization=await db_session.get(Organization, org_activity.org_id))
    result = await RegistrationService.register_atomic(fake_redis, org_activity.id, second.id, db_session, "valid-invite")
    receipt = json.loads(await fake_redis.hget(f"activity:{org_activity.id}:participants", str(second.id)))
    assert result.used_member_invite and receipt["used_member_invite"]
    assert await fake_redis.xlen(settings.REDIS_REGISTRATION_STREAM) == 2


async def test_combined_ranking_final_outcomes_stale_receipts_and_promotion(
    db_session, fake_redis, monkeypatch, client,
):
    activity = await create_activity(db_session, max_participants=1, waitlist_max=3,
        priority_departments=["AI"], priority_academic_levels=["MASTER", "PHD"])
    await warm_activity_cache(fake_redis, activity)
    # Acceptance order intentionally disagrees with preference order.
    specs = [("202413000001", Department.AI), ("202412000002", Department.OTHERS),
             ("202411000003", Department.AI), ("unknown", Department.OTHERS),
             ("202412000005", Department.OTHERS)]
    students, payloads = [], []
    for uid, department in specs:
        student = await create_student(db_session, student_id=uid, department=department)
        students.append(student)
        _, payload = await accepted(db_session, fake_redis, activity, student)
        payloads.append(payload)
        await RegistrationService.save_atomic_registration(db_session, payload)
    advance_clock(monkeypatch, activity, 30)
    result = await scheduler_service.finalize_priority_registrations(activity.id)
    assert result["reason"] == "Allocation is not due"
    token = create_access_token({"sub": students[0].user.id, "student_id": students[0].id})
    response = await client.get(f"/api/activities/{activity.id}/for-student", headers={"Authorization": f"Bearer {token}"})
    status = response.json()["registration_status"]
    assert status["user_state"] == "PENDING_PRIORITY" and not status["allocation_finalized"]
    advance_clock(monkeypatch, activity)
    result = await scheduler_service.finalize_priority_registrations(activity.id)
    assert result["final_registered"] == 1 and result["final_waitlist"] == 3 and result["final_not_selected"] == 1
    await db_session.refresh(activity)
    assert activity.priority_finalized_at
    status = await ActivityService.get_student_registration_status(db_session, activity.id, students[2].id)
    assert status.user_state == "REGISTERED" and status.allocation_finalized
    status = await ActivityService.get_student_registration_status(db_session, activity.id, students[3].id)
    assert status.user_state == "NOT_SELECTED" and not status.actions.can_register
    # Same-level matches remain FIFO; major-only follows level matches.
    positions = [await RegistrationService._calculate_waitlist_position(db_session, activity.id, students[i].id)
                 for i in (1, 4, 0)]
    assert positions == [1, 2, 3]
    response = await client.get(f"/api/activities/{activity.id}/for-student", headers={"Authorization": f"Bearer {token}"})
    assert response.json()["registration_status"]["user_state"] == "WAITLISTED"
    assert not response.json()["registration_status"]["is_pending"]
    assert (await scheduler_service.finalize_priority_registrations(activity.id))["reason"] == "Already finalized"
    # Pending Redis receipts cannot turn a finalized waiter into a fast withdrawal.
    with pytest.raises(NotFoundError):
        await RegistrationService.withdraw_registration(db_session, fake_redis, activity.id, students[0].id)
    await RegistrationService.withdraw_registration(db_session, fake_redis, activity.id, students[2].id)
    promoted = await ActivityService.get_student_registration_status(db_session, activity.id, students[1].id)
    assert promoted.user_state == "REGISTERED"
    await RegistrationService.leave_waitlist(db_session, fake_redis, activity.id, students[0].id)
    assert await RegistrationService._calculate_waitlist_position(db_session, activity.id, students[4].id) == 1


async def test_member_invite_is_outer_tier_and_equal_time_uses_original_ticket(db_session, fake_redis, monkeypatch):
    activity = await create_activity(db_session, max_participants=1, waitlist_max=None,
        priority_departments=["AI"], priority_academic_levels=["MASTER"])
    timestamp = activity.registration_open + timedelta(seconds=1)
    specs = [(False, True, True, 3), (True, False, False, 5),
             (False, True, True, 2), (False, True, False, 1)]
    students = []
    for member, level, major, ticket in specs:
        student = await create_student(db_session)
        students.append(student)
        db_session.add(ActivityRegistration(activity_id=activity.id, student_id=student.id,
            status=RegistrationStatus.PENDING_PRIORITY, registered_at=timestamp,
            used_member_invite=member, is_level_priority=level, is_priority=major, ticket_number=ticket))
    await db_session.commit()
    advance_clock(monkeypatch, activity)
    await scheduler_service.finalize_priority_registrations(activity.id)
    status = await ActivityService.get_student_registration_status(db_session, activity.id, students[1].id)
    assert status.user_state == "REGISTERED"
    assert [await RegistrationService._calculate_waitlist_position(db_session, activity.id, students[i].id)
            for i in (2, 0, 3)] == [1, 2, 3]


async def test_withdrawal_before_persistence_is_durable_and_cannot_reapply(db_session, fake_redis):
    activity = await create_activity(db_session, priority_academic_levels=["MASTER"])
    student = await create_student(db_session)
    await warm_activity_cache(fake_redis, activity)
    _, payload = await accepted(db_session, fake_redis, activity, student)
    await RegistrationService.withdraw_registration(db_session, fake_redis, activity.id, student.id)
    assert await RegistrationService.save_atomic_registration(db_session, payload)
    row = (await db_session.exec(select(ActivityRegistration))).one()
    assert row.status == RegistrationStatus.WITHDRAWN
    repeated, _ = await accepted(db_session, fake_redis, activity, student)
    assert repeated.status == "WITHDRAWN" and repeated.ticket_number == payload["ticket_number"]
    assert int(await fake_redis.get(f"activity:{activity.id}:count")) == 0


async def test_delayed_persistence_and_cache_warm_preserve_original_metadata(db_session, fake_redis, monkeypatch):
    activity = await create_activity(db_session, priority_academic_levels=["MASTER"])
    student = await create_student(db_session, student_id="202412000001")
    await warm_activity_cache(fake_redis, activity)
    _, payload = await accepted(db_session, fake_redis, activity, student)
    advance_clock(monkeypatch, activity, 30)
    # Warming must retain the Redis-only application, original ticket and stream.
    await ActivityService.warm_activity_cache(db_session, fake_redis, activity.id)
    assert json.loads(await fake_redis.hget(f"activity:{activity.id}:participants", str(student.id))) == payload
    assert await RegistrationService.save_atomic_registration(db_session, payload)
    await ActivityService.warm_activity_cache(db_session, fake_redis, activity.id)
    row = (await db_session.exec(select(ActivityRegistration))).one()
    assert row.status == RegistrationStatus.PENDING_PRIORITY and row.ticket_number == payload["ticket_number"]
    assert row.registered_at.timestamp() == pytest.approx(payload["registered_at_sec"] + payload["registered_at_micro"] / 1e6)
    assert int(await fake_redis.get(f"activity:{activity.id}:ticket_seq")) == payload["ticket_number"]
    # A cold receipt hash restores the original ticket and snapshots from PostgreSQL.
    await fake_redis.delete(f"activity:{activity.id}:participants", f"activity:{activity.id}:ticket_seq")
    await ActivityService.warm_activity_cache(db_session, fake_redis, activity.id)
    assert json.loads(await fake_redis.hget(f"activity:{activity.id}:participants", str(student.id))) == payload


async def test_old_queued_event_uses_optional_defaults(db_session):
    activity = await create_activity(db_session, priority_departments=["AI"])
    student = await create_student(db_session)
    payload = dict(activity_id=activity.id, student_id=student.id, status="REGISTERED",
                   ticket_number=17, registered_at_sec=int(activity.registration_open.timestamp()) + 1)
    assert await RegistrationService.save_atomic_registration(db_session, payload)
    row = (await db_session.exec(select(ActivityRegistration))).one()
    assert row.status == RegistrationStatus.PENDING_PRIORITY
    assert row.ticket_number == 17 and not row.is_priority and not row.is_level_priority


async def test_supported_close_edit_reschedules_and_profile_exposes_inferred_level(db_session, fake_redis):
    from types import SimpleNamespace
    from app.api.endpoints import activities
    from app.services.user_service import get_me_data
    activity = await create_activity(db_session, priority_academic_levels=["MASTER"])
    student = await create_student(db_session, student_id="202412000001")
    assert (await get_me_data(student.user, db_session)).student_profile.academic_level == "MASTER"
    verifier = SimpleNamespace(verify_modification_permission=AsyncMock(return_value=activity))
    new_close = activity.registration_close + timedelta(days=1)
    with patch.object(activities, "schedule_priority_finalization") as schedule:
        await activities.update_registration_close(activity.id,
            activities.RegistrationCloseUpdateRequest(registration_close=new_close),
            student.user, verifier, db_session, fake_redis)
        schedule.assert_called_once_with(activity.id, new_close)
    activity.priority_finalized_at = datetime.now(timezone.utc)
    await db_session.commit()
    with pytest.raises(ValidationError, match="finalized"):
        await activities.update_registration_close(activity.id,
            activities.RegistrationCloseUpdateRequest(registration_close=new_close + timedelta(hours=1)),
            student.user, verifier, db_session, fake_redis)


@pytest.mark.parametrize("seats,waitlist,limit,expected", [
    (None, False, 1, (3, 0, 0)), (1, False, 1, (1, 0, 2)),
    (1, True, None, (1, 2, 0)), (1, True, 1, (1, 1, 1)),
])
async def test_final_limits_and_preexisting_confirmed_seats(db_session, monkeypatch, seats, waitlist, limit, expected):
    activity = await create_activity(db_session, max_participants=seats, has_waitlist=waitlist,
        waitlist_max=limit, priority_academic_levels=["MASTER"])
    students = [await create_student(db_session) for _ in range(3)]
    await create_registration(db_session, activity=activity, student=students[0])
    for ticket, student in enumerate(students[1:], 1):
        db_session.add(ActivityRegistration(activity_id=activity.id, student_id=student.id,
            status=RegistrationStatus.PENDING_PRIORITY, ticket_number=ticket))
    await db_session.commit()
    advance_clock(monkeypatch, activity)
    result = await scheduler_service.finalize_priority_registrations(activity.id)
    assert (result["final_registered"], result["final_waitlist"], result["final_not_selected"]) == expected
    original = await ActivityService.get_student_registration_status(db_session, activity.id, students[0].id)
    assert original.user_state == "REGISTERED"


async def test_late_application_retained_without_rerunning_allocation(db_session, fake_redis, monkeypatch, caplog):
    activity = await create_activity(db_session, max_participants=1, priority_academic_levels=["MASTER"])
    student = await create_student(db_session)
    await warm_activity_cache(fake_redis, activity)
    _, payload = await accepted(db_session, fake_redis, activity, student)
    advance_clock(monkeypatch, activity)
    await scheduler_service.finalize_priority_registrations(activity.id)
    assert await RegistrationService.save_atomic_registration(db_session, payload)
    row = (await db_session.exec(select(ActivityRegistration))).one()
    assert row.status == RegistrationStatus.PENDING_PRIORITY
    assert "retained for reconciliation" in caplog.text
    assert (await scheduler_service.finalize_priority_registrations(activity.id))["skipped"]


async def test_allocation_commit_failure_rolls_back_outcomes_and_marker(db_session, monkeypatch):
    activity = await create_activity(db_session, priority_academic_levels=["MASTER"])
    student = await create_student(db_session)
    await create_registration(db_session, activity=activity, student=student, status=RegistrationStatus.PENDING_PRIORITY)
    await db_session.commit()
    advance_clock(monkeypatch, activity)
    with patch.object(AsyncSession, "commit", new=AsyncMock(side_effect=RuntimeError("database unavailable"))):
        with pytest.raises(RuntimeError):
            await scheduler_service.finalize_priority_registrations(activity.id)
    await db_session.refresh(activity)
    assert activity.priority_finalized_at is None
    row = (await db_session.exec(select(ActivityRegistration))).one()
    assert row.status == RegistrationStatus.PENDING_PRIORITY
    assert (await scheduler_service.finalize_priority_registrations(activity.id))["final_registered"] == 1


async def test_worker_failure_is_unacknowledged_and_recoverable(db_session, fake_redis, monkeypatch):
    activity = await create_activity(db_session, priority_academic_levels=["MASTER"])
    student = await create_student(db_session)
    await warm_activity_cache(fake_redis, activity)
    _, payload = await accepted(db_session, fake_redis, activity, student)
    await worker.create_consumer_group(fake_redis)
    messages = await fake_redis.xreadgroup(worker.CONSUMER_GROUP, "abandoned", {worker.STREAM_KEY: ">"})
    message_id, fields = messages[0][1][0]
    with patch.object(RegistrationService, "save_atomic_registration", new=AsyncMock(side_effect=RuntimeError("temporary outage"))):
        with pytest.raises(RuntimeError):
            await worker.process_message(fake_redis, message_id, fields)
    assert (await fake_redis.xpending(worker.STREAM_KEY, worker.CONSUMER_GROUP))["pending"] == 1
    assert json.loads(await fake_redis.hget(f"activity:{activity.id}:participants", str(student.id))) == payload
    # Simulate an idle event without a real 30-second test sleep.
    await fake_redis.xclaim(worker.STREAM_KEY, worker.CONSUMER_GROUP, "abandoned", 0, [message_id], idle=31_000)
    _, recovered = await worker.recover_pending(fake_redis)
    assert len(recovered) == 1
    await worker.process_message(fake_redis, *recovered[0])
    assert (await fake_redis.xpending(worker.STREAM_KEY, worker.CONSUMER_GROUP))["pending"] == 0
    assert (await db_session.exec(select(ActivityRegistration))).one().status == RegistrationStatus.PENDING_PRIORITY


async def test_startup_recovers_buffer_overdue_and_academic_only(db_session, monkeypatch):
    now = datetime.now(timezone.utc)
    buffer = await create_activity(db_session, registration_close=now - timedelta(seconds=30), priority_academic_levels=["MASTER"])
    overdue = await create_activity(db_session, registration_close=now - timedelta(seconds=90), priority_departments=["AI"])
    finished = await create_activity(db_session, priority_academic_levels=["MASTER"])
    finished.priority_finalized_at = now
    await db_session.flush()
    with patch.object(scheduler_service, "schedule_priority_finalization", return_value="job") as schedule, \
         patch.object(scheduler_service.BlockService, "run_sweep", new=AsyncMock(return_value=0)):
        await scheduler_service.reschedule_all_pending_expirations(db_session)
    ids = {call.kwargs["activity_id"] for call in schedule.call_args_list}
    assert buffer.id in ids and overdue.id in ids and finished.id not in ids
    with patch.object(scheduler_service.scheduler, "add_job") as add:
        scheduler_service.schedule_priority_finalization(buffer.id, buffer.registration_close)
        assert add.call_args.kwargs["trigger"].run_date == buffer.registration_close + timedelta(seconds=60)


async def test_concurrent_finalization_uses_activity_lock(test_engine, monkeypatch):
    # Independent physical connections exercise PostgreSQL row locking.
    maker = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as db:
        activity = await create_activity(db, max_participants=1, waitlist_max=1, priority_academic_levels=["MASTER"])
        user_ids = [activity.created_by]
        student_ids = []
        for ticket in range(3):
            student = await create_student(db)
            user_ids.append(student.user_id)
            student_ids.append(student.id)
            db.add(ActivityRegistration(activity_id=activity.id, student_id=student.id,
                status=RegistrationStatus.PENDING_PRIORITY, ticket_number=ticket + 1))
        await db.commit()
    try:
        monkeypatch.setattr(scheduler_service, "async_session_maker", maker)
        advance_clock(monkeypatch, activity)
        results = await asyncio.gather(*(scheduler_service.finalize_priority_registrations(activity.id) for _ in range(2)))
        assert sum(result.get("reason") == "Already finalized" for result in results) == 1
        async with maker() as db:
            regs = (await db.exec(select(ActivityRegistration).where(ActivityRegistration.activity_id == activity.id))).all()
            waiting = (await db.exec(select(RegistrationWaitlist).where(RegistrationWaitlist.activity_id == activity.id))).all()
            assert sorted(row.status.value for row in regs) == ["NOT_SELECTED", "REGISTERED"]
            assert len(waiting) == 1 and waiting[0].allocation_rank == 1
    finally:
        async with maker() as db:
            await db.exec(delete(ActivityRegistration).where(ActivityRegistration.activity_id == activity.id))
            await db.exec(delete(RegistrationWaitlist).where(RegistrationWaitlist.activity_id == activity.id))
            await db.exec(delete(Activity).where(Activity.id == activity.id))
            await db.exec(delete(Student).where(Student.id.in_(student_ids)))
            await db.exec(delete(Organization).where(Organization.id == activity.org_id))
            await db.exec(delete(User).where(User.id.in_(user_ids)))
            await db.commit()
