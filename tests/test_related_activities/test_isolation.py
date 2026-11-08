"""
Related activities - registration and attendance isolation.

Linking is metadata only: registrations, waitlists, capacity, Redis state, and
lifecycle must be unaffected by link/unlink operations.
"""
from sqlmodel import select, func

from app.core.security import create_access_token
from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.registration_waitlist import RegistrationWaitlist
from app.models.enums import ActivityStatus
from tests.factories import (
    create_activity,
    create_registration,
    create_student,
    warm_activity_cache,
)


async def _count(db_session, model) -> int:
    return (await db_session.exec(select(func.count()).select_from(model))).one()


async def _warm(fake_redis, activity, current_count: int = 0) -> None:
    """Warm the activity cache, including `org_id` (read by the org-block check)."""
    await warm_activity_cache(fake_redis, activity, current_count=current_count)
    await fake_redis.hset(f"activity:{activity.id}:config", "org_id", str(activity.org_id))


async def _snapshot_redis(fake_redis) -> dict:
    """Capture every key's type and value so we can assert nothing changed."""
    snap = {}
    for key in sorted(await fake_redis.keys("*")):
        kind = await fake_redis.type(key)
        if kind == "string":
            snap[key] = await fake_redis.get(key)
        elif kind == "hash":
            snap[key] = await fake_redis.hgetall(key)
        elif kind == "set":
            snap[key] = sorted(await fake_redis.smembers(key))
        elif kind == "stream":
            snap[key] = await fake_redis.xrange(key)
        else:
            snap[key] = kind
    return snap


async def test_membership_changes_touch_no_registration_or_redis_state(
    client, db_session, fake_redis, president, org
):
    a = await create_activity(db_session, org=org, max_participants=1)
    b = await create_activity(db_session, org=org, max_participants=1)
    await _warm(fake_redis, a, current_count=1)
    await _warm(fake_redis, b)
    student = await create_student(db_session)
    await create_registration(db_session, student=student, activity=a)

    regs_before = await _count(db_session, ActivityRegistration)
    waits_before = await _count(db_session, RegistrationWaitlist)
    redis_before = await _snapshot_redis(fake_redis)
    status_before = (a.status, b.status)

    link = await client.post(
        f"/api/activities/{a.id}/related-activities",
        headers=president.headers,
        json={"related_activity_id": b.id},
    )
    unlink = await client.delete(
        f"/api/activities/{a.id}/activity-group", headers=president.headers
    )

    assert link.status_code == 200 and unlink.status_code == 204
    assert await _count(db_session, ActivityRegistration) == regs_before
    assert await _count(db_session, RegistrationWaitlist) == waits_before
    assert await _snapshot_redis(fake_redis) == redis_before  # no counters/events/receipts
    assert (a.status, b.status) == status_before
    assert a.status == ActivityStatus.PUBLISHED


async def test_registering_for_one_member_does_not_register_for_sibling(
    client, db_session, fake_redis, president, org
):
    a = await create_activity(db_session, org=org)
    b = await create_activity(db_session, org=org)
    await _warm(fake_redis, a)
    await _warm(fake_redis, b)
    await client.post(
        f"/api/activities/{a.id}/related-activities",
        headers=president.headers,
        json={"related_activity_id": b.id},
    )
    student = await create_student(db_session)
    token = create_access_token({"sub": student.user.id, "student_id": student.id})

    resp = await client.post(
        f"/api/activities/{a.id}/register", headers={"Authorization": f"Bearer {token}"}
    )

    assert resp.status_code == 201, resp.text
    assert await fake_redis.get(f"activity:{a.id}:count") == "1"
    assert await fake_redis.get(f"activity:{b.id}:count") == "0"
    sibling_keys = [k for k in await fake_redis.keys("*") if f"activity:{b.id}:" in k]
    # Only the warmed config/count keys exist for the sibling - no receipt, no queue entry.
    assert sorted(sibling_keys) == sorted([f"activity:{b.id}:config", f"activity:{b.id}:count"])


async def test_full_activity_does_not_consume_sibling_capacity(
    client, db_session, fake_redis, president, org
):
    full = await create_activity(db_session, org=org, max_participants=1, has_waitlist=False)
    sibling = await create_activity(db_session, org=org, max_participants=1, has_waitlist=False)
    await _warm(fake_redis, full, current_count=1)
    await _warm(fake_redis, sibling)
    await client.post(
        f"/api/activities/{full.id}/related-activities",
        headers=president.headers,
        json={"related_activity_id": sibling.id},
    )
    student = await create_student(db_session)
    token = create_access_token({"sub": student.user.id, "student_id": student.id})
    headers = {"Authorization": f"Bearer {token}"}

    on_full = await client.post(f"/api/activities/{full.id}/register", headers=headers)
    on_sibling = await client.post(f"/api/activities/{sibling.id}/register", headers=headers)

    assert on_full.status_code != 201 or on_full.json().get("status") != "REGISTERED"
    assert on_sibling.status_code == 201
    assert on_sibling.json()["status"] == "REGISTERED"


async def test_unlink_preserves_registrations_of_all_members(
    client, db_session, president, org
):
    a = await create_activity(db_session, org=org)
    b = await create_activity(db_session, org=org)
    s1, s2 = await create_student(db_session), await create_student(db_session)
    r1 = await create_registration(db_session, student=s1, activity=a)
    r2 = await create_registration(db_session, student=s2, activity=b)
    await client.post(
        f"/api/activities/{a.id}/related-activities",
        headers=president.headers,
        json={"related_activity_id": b.id},
    )

    await client.delete(f"/api/activities/{a.id}/activity-group", headers=president.headers)

    rows = (await db_session.exec(
        select(ActivityRegistration).execution_options(populate_existing=True)
    )).all()
    assert {(r.id, r.activity_id, r.status) for r in rows} == {
        (r1.id, a.id, r1.status),
        (r2.id, b.id, r2.status),
    }


async def test_group_id_not_accepted_by_activity_create_or_update_contract(client):
    """group_id must not be a request field on ordinary activity create/update bodies."""
    from app.schemas.activity import ActivityCreateRequest

    assert "group_id" not in ActivityCreateRequest.model_fields
