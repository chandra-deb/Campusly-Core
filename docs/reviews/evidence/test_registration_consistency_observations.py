"""Observe behavior reviewed on 16 November 2026; passing reproduces a limitation.

Uses only tests.conftest's disposable PostgreSQL and FakeRedis fixtures.
Run this file on its own, as documented in the companion source review.
These assertions document existing issues; they are not desired-behavior tests.
"""
import json
from unittest.mock import AsyncMock, patch

import pytest

pytest_plugins = ["tests.conftest"]
from tests import conftest as _safe_test_settings  # establish isolated settings first

from app.api.endpoints.activities import get_activity_for_student
from app.core.config import settings
from app.models.activity_registration import ActivityRegistration
from app.models.enums import RegistrationStatus
from app.services.activity_service import ActivityService
from app.services.registration_service import RegistrationService
from sqlmodel import select
from tests.factories import create_activity, create_student, warm_activity_cache
from tests.test_registration.test_shared_priority import accepted, advance_clock


async def test_partial_projection_moves_waiter_from_one_to_two(db_session, fake_redis):
    activity = await create_activity(db_session, max_participants=1)
    await ActivityService.warm_activity_cache(db_session, fake_redis, activity.id)
    a, b, c = [await create_student(db_session) for _ in range(3)]
    _, pa = await accepted(db_session, fake_redis, activity, a)
    _, pb = await accepted(db_session, fake_redis, activity, b)
    initial, pc = await accepted(db_session, fake_redis, activity, c)
    await RegistrationService.save_atomic_registration(db_session, pa)
    # Simulate two consumers committing C before B.
    await RegistrationService.save_atomic_registration(db_session, pc)
    first = await get_activity_for_student(activity.id, c.id, db_session, fake_redis)
    await RegistrationService.save_atomic_registration(db_session, pb)
    second = await get_activity_for_student(activity.id, c.id, db_session, fake_redis)
    assert (initial.waitlist_position, first["registration_status"].waitlist_position,
            second["registration_status"].waitlist_position) == (2, 1, 2)


async def test_ticket_minus_capacity_counts_departed_waiter(db_session, fake_redis):
    activity = await create_activity(db_session, max_participants=1)
    await warm_activity_cache(fake_redis, activity)
    a, b, c = [await create_student(db_session) for _ in range(3)]
    await accepted(db_session, fake_redis, activity, a)
    await accepted(db_session, fake_redis, activity, b)
    await RegistrationService.leave_waitlist(db_session, fake_redis, activity.id, b.id)
    initial, pc = await accepted(db_session, fake_redis, activity, c)
    await RegistrationService.save_atomic_registration(db_session, pc)
    rank = await RegistrationService._calculate_waitlist_position(db_session, activity.id, c.id)
    assert (initial.waitlist_position, rank) == (2, 1)


async def test_ordinary_cache_warm_erases_inflight_receipt(db_session, fake_redis):
    activity = await create_activity(db_session, max_participants=1)
    await warm_activity_cache(fake_redis, activity)
    student = await create_student(db_session)
    await accepted(db_session, fake_redis, activity, student)
    await ActivityService.warm_activity_cache(db_session, fake_redis, activity.id)
    assert await fake_redis.hget(f"activity:{activity.id}:participants", str(student.id)) is None
    assert await fake_redis.get(f"activity:{activity.id}:ticket_seq") == "0"
    await accepted(db_session, fake_redis, activity, student)
    assert await fake_redis.xlen(settings.REDIS_REGISTRATION_STREAM) == 2


async def test_ordinary_rewarm_and_retry_changes_registered_receipt_to_waitlist(db_session, fake_redis):
    activity = await create_activity(db_session, max_participants=1)
    assert not activity.is_priority_activity
    await ActivityService.warm_activity_cache(db_session, fake_redis, activity.id)
    a, b = [await create_student(db_session) for _ in range(2)]
    initial, original_event = await accepted(db_session, fake_redis, activity, a)
    # Rebuild while A's original REGISTERED event has not yet reached PostgreSQL.
    await ActivityService.warm_activity_cache(db_session, fake_redis, activity.id)
    second_student, _ = await accepted(db_session, fake_redis, activity, b)
    retry, _ = await accepted(db_session, fake_redis, activity, a)
    assert await RegistrationService.save_atomic_registration(db_session, original_event)
    detail = await get_activity_for_student(activity.id, a.id, db_session, fake_redis)
    durable = (await db_session.exec(select(ActivityRegistration).where(
        ActivityRegistration.activity_id == activity.id,
        ActivityRegistration.student_id == a.id))).one()
    assert initial.status == second_student.status == "REGISTERED"
    assert retry.status == "WAITLIST"
    assert durable.status == RegistrationStatus.REGISTERED
    assert detail["registration_status"].user_state == "WAITLISTED"
    assert detail["registration_status"].is_pending
    assert await fake_redis.xlen(settings.REDIS_REGISTRATION_STREAM) == 3


async def test_ordinary_rolled_back_promotion_is_visible_until_rewarm(db_session, fake_redis):
    activity = await create_activity(db_session, max_participants=1)
    assert not activity.is_priority_activity
    await ActivityService.warm_activity_cache(db_session, fake_redis, activity.id)
    a, b = [await create_student(db_session) for _ in range(2)]
    activity_id, a_id, b_id = activity.id, a.id, b.id
    _, pa = await accepted(db_session, fake_redis, activity, a)
    _, pb = await accepted(db_session, fake_redis, activity, b)
    assert await RegistrationService.save_atomic_registration(db_session, pa)
    assert await RegistrationService.save_atomic_registration(db_session, pb)
    # Promotion writes Redis before the withdrawal transaction commits.
    with patch.object(db_session, "commit", new=AsyncMock(side_effect=RuntimeError("injected commit failure"))):
        with pytest.raises(RuntimeError, match="injected commit failure"):
            await RegistrationService.withdraw_registration(db_session, fake_redis, activity_id, a_id)
    await db_session.rollback()
    first = await get_activity_for_student(activity_id, b_id, db_session, fake_redis)
    await ActivityService.warm_activity_cache(db_session, fake_redis, activity_id)
    second = await get_activity_for_student(activity_id, b_id, db_session, fake_redis)
    assert first["registration_status"].user_state == "REGISTERED"
    assert first["registration_status"].is_pending
    assert second["registration_status"].user_state == "WAITLISTED"


async def test_early_withdrawal_leaves_seat_empty_with_waiters(db_session, fake_redis):
    activity = await create_activity(db_session, max_participants=1)
    await warm_activity_cache(fake_redis, activity)
    a, b, c = [await create_student(db_session) for _ in range(3)]
    await accepted(db_session, fake_redis, activity, a)
    _, pb = await accepted(db_session, fake_redis, activity, b)
    await RegistrationService.withdraw_registration(db_session, fake_redis, activity.id, a.id)
    await RegistrationService.save_atomic_registration(db_session, pb)
    result, _ = await accepted(db_session, fake_redis, activity, c)
    confirmed = (await db_session.exec(select(ActivityRegistration).where(
        ActivityRegistration.activity_id == activity.id,
        ActivityRegistration.status == RegistrationStatus.REGISTERED))).all()
    assert result.status == "WAITLIST" and confirmed == []


async def test_priority_close_hides_accepted_unpersisted_application(db_session, fake_redis, monkeypatch):
    activity = await create_activity(db_session, max_participants=1,
                                     priority_academic_levels=["MASTER"])
    await ActivityService.warm_activity_cache(db_session, fake_redis, activity.id)
    student = await create_student(db_session)
    result, _ = await accepted(db_session, fake_redis, activity, student)
    advance_clock(monkeypatch, activity, seconds=30)
    detail = await get_activity_for_student(activity.id, student.id, db_session, fake_redis)
    assert result.status == "PENDING_PRIORITY"
    assert detail["registration_status"].user_state == "NOT_REGISTERED"


async def test_lua_stream_error_leaves_receipt_without_event(fake_redis):
    from app.core.lua_scripts import ATOMIC_REGISTRATION_SCRIPT
    from redis.exceptions import ResponseError
    await fake_redis.set("audit:stream", "wrong-type")
    script = fake_redis.register_script(ATOMIC_REGISTRATION_SCRIPT)
    try:
        await script(keys=["audit:count", "audit:participants", "audit:stream", "audit:seq"],
                     args=[1, 2, 1, 1, 86400, 1, 0, 0, 0, 0, 0, 0])
    except (ResponseError, AttributeError):  # FakeRedis emits AttributeError for this wrong-type case
        pass
    else:
        raise AssertionError("Expected a wrong-type stream error")
    receipt = json.loads(await fake_redis.hget("audit:participants", "1"))
    assert receipt["status"] == "REGISTERED"
    assert await fake_redis.get("audit:count") == "1"
    assert await fake_redis.type("audit:stream") == "string"
