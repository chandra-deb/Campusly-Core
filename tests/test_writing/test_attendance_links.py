"""Read-only attendance eligibility, immutable publication links and evidence locks."""
import asyncio
from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import func, update
from sqlmodel import select

from app.models.activity import Activity
from app.models.activity_registration import ActivityRegistration
from app.models.activity_session import ActivitySession
from app.models.attendance_check import AttendanceCheck
from app.models.attendance_window import AttendanceWindow
from app.models.enums import ActivityStatus, ActivityType, VerificationMode
from app.models.organization import Organization
from app.models.writing import Post, PostActivity
from app.schemas.writing.posts import CreatePostRequest
from app.services.writing import attendance, posts
from app.exceptions import ConflictError
from tests.test_writing.test_posts import (  # noqa: F401
    b1_client, bearer, new_draft, publish, committed_actors,
    writing_committed_url, writing_session_factory,
)


async def seed_checks(session, activity_id, student_id, *, valid=True, mode=VerificationMode.SELF_SCAN):
    now = datetime.now(timezone.utc)
    meeting = ActivitySession(activity_id=activity_id, session_number=1, session_date=now.date(),
                              start_time=now - timedelta(hours=2), end_time=now - timedelta(hours=1))
    session.add(meeting)
    await session.flush()
    # Deliberately incomplete and closed: one of two windows checked.
    windows = [AttendanceWindow(session_id=meeting.id, window_number=i, qr_token=uuid.uuid4().hex,
                                opens_at=now - timedelta(hours=2), closes_at=now - timedelta(hours=1),
                                is_active=False) for i in (1, 2)]
    session.add_all(windows)
    await session.flush()
    check = AttendanceCheck(window_id=windows[0].id, student_id=student_id, matched_activity_id=activity_id, is_valid=valid,
                            verification_mode=mode)
    session.add(check)
    await session.flush()
    return check


@pytest.mark.parametrize("mode", [VerificationMode.SELF_SCAN, VerificationMode.VOLUNTEER_VERIFIED])
async def test_one_valid_check_in_incomplete_closed_session_qualifies(
    b1_client, student_token, student_profile, published_activity, db_session, mode,
):
    check = await seed_checks(db_session, published_activity.id, student_profile.id, mode=mode)
    initial_scanned_at = check.scanned_at
    choices = await b1_client.get("/api/me/writing-activities", headers=bearer(student_token))
    assert choices.status_code == 200, choices.text
    assert choices.json()["items"] == [{"activity_id": published_activity.id, "title": published_activity.title}]
    draft = await new_draft(b1_client, student_token, body="a" * 500,
                            activity_ids=[published_activity.id])
    response = await publish(b1_client, student_token, draft)
    assert response.status_code == 200, response.text
    assert response.json()["activity_ids"] == [published_activity.id]
    reflected = await b1_client.get(f"/api/activities/{published_activity.id}/posts", headers=bearer(student_token))
    assert [p["id"] for p in reflected.json()["items"]] == [draft["id"]]
    assert check.is_valid and check.scanned_at == initial_scanned_at
    assert (await db_session.exec(select(func.count()).select_from(AttendanceCheck))).one() == 1
    assert (await db_session.exec(select(func.count()).select_from(ActivityRegistration))).one() == 0


async def test_invalid_checks_and_no_evidence_do_not_qualify(b1_client, student_token, student_profile, published_activity, db_session):
    empty = await b1_client.get("/api/me/writing-activities", headers=bearer(student_token))
    assert empty.json()["items"] == []
    await seed_checks(db_session, published_activity.id, student_profile.id, valid=False)
    choices = await b1_client.get("/api/me/writing-activities", headers=bearer(student_token))
    assert choices.json()["items"] == []
    result = await b1_client.post("/api/posts", headers=bearer(student_token), json={"activity_ids": [published_activity.id]})
    assert result.status_code == 400 and result.json()["details"]["code"] == "INVALID_ACTIVITY_LINKS"
    assert (await db_session.exec(select(func.count()).select_from(Post))).one() == 0


async def test_registration_volunteer_and_president_role_are_not_attendance(
    b1_client, student_token, student_profile, published_activity, db_session, admin_user,
):
    from app.models.session_volunteer import SessionVolunteer
    from app.models.organization_role import OrganizationRole
    from app.models.enums import OrgRole

    now = datetime.now(timezone.utc)
    meeting = ActivitySession(activity_id=published_activity.id, session_number=1, session_date=now.date(),
                              start_time=now, end_time=now + timedelta(hours=1))
    db_session.add(meeting)
    await db_session.flush()
    db_session.add_all([
        ActivityRegistration(activity_id=published_activity.id, student_id=student_profile.id),
        SessionVolunteer(session_id=meeting.id, student_id=student_profile.id, assigned_by_user_id=admin_user.id),
        OrganizationRole(org_id=published_activity.org_id, student_id=student_profile.id, role=OrgRole.PRESIDENT),
    ])
    await db_session.flush()
    choices = await b1_client.get("/api/me/writing-activities", headers=bearer(student_token))
    assert choices.json()["items"] == []
    response = await b1_client.post("/api/posts", headers=bearer(student_token), json={"activity_ids": [published_activity.id]})
    assert response.status_code == 400
    # Presidents still retain ordinary student publication permission.
    draft = await new_draft(b1_client, student_token, body="a" * 500)
    assert (await publish(b1_client, student_token, draft)).status_code == 200
    assert (await db_session.exec(select(func.count()).select_from(AttendanceCheck))).one() == 0


async def test_later_invalidation_preserves_published_reflection(
    b1_client, student_token, student_profile, published_activity, db_session,
):
    from app.models.stamp import Stamp
    from app.models.certificate import Certificate

    check = await seed_checks(db_session, published_activity.id, student_profile.id)
    draft = await new_draft(b1_client, student_token, body="a" * 500,
                            activity_ids=[published_activity.id])
    published = await publish(b1_client, student_token, draft)
    assert published.status_code == 200
    check.is_valid = False
    await db_session.flush()
    detail = await b1_client.get(f"/api/posts/{draft['id']}", headers=bearer(student_token))
    assert detail.status_code == 200
    assert detail.json()["activities"][0]["activity_id"] == published_activity.id
    assert detail.json()["published_at"] == published.json()["published_at"]
    assert (await db_session.exec(select(func.count()).select_from(Stamp))).one() == 0
    assert (await db_session.exec(select(func.count()).select_from(Certificate))).one() == 0
    assert (await db_session.exec(select(func.count()).select_from(ActivityRegistration))).one() == 0


@pytest.mark.parametrize("links,anonymous,code", [
    ([1, 2, 3, 4], False, "INVALID_ACTIVITY_LINKS"),
    ([1, 1], False, "INVALID_ACTIVITY_LINKS"),
    ([1], True, "ANONYMOUS_ACTIVITY_CONFLICT"),
])
async def test_invalid_link_sets_rejected_before_writes(b1_client, student_token, db_session, links, anonymous, code):
    response = await b1_client.post("/api/posts", headers=bearer(student_token), json={"activity_ids": links, "is_anonymous": anonymous})
    assert response.status_code == 400 and response.json()["details"]["code"] == code
    assert (await db_session.exec(select(func.count()).select_from(Post))).one() == 0


@pytest.mark.parametrize("change", ["attendance", "activity"])
async def test_publication_rechecks_stale_evidence_atomically(b1_client, student_token, student_profile, published_activity, db_session, change):
    check = await seed_checks(db_session, published_activity.id, student_profile.id)
    draft = await new_draft(b1_client, student_token, body="a" * 500, activity_ids=[published_activity.id])
    if change == "attendance":
        check.is_valid = False
    else:
        published_activity.status = ActivityStatus.CANCELLED
    await db_session.flush()
    response = await publish(b1_client, student_token, draft)
    assert response.status_code == 409 and response.json()["details"]["code"] == "ACTIVITY_NOT_ELIGIBLE"
    assert response.json()["details"]["activity_ids"] == [published_activity.id]
    stored = await db_session.get(Post, draft["id"])
    assert stored.status == "DRAFT" and stored.published_at is None and stored.version == 1
    assert (await db_session.exec(select(func.count()).select_from(PostActivity))).one() == 1


@pytest.mark.parametrize("status", [ActivityStatus.DRAFT, ActivityStatus.CANCELLED])
async def test_unreadable_activity_never_exposes_metadata(b1_client, student_token, student_profile, published_activity, db_session, status):
    await seed_checks(db_session, published_activity.id, student_profile.id)
    draft = await new_draft(b1_client, student_token, body="a" * 500, activity_ids=[published_activity.id])
    assert (await publish(b1_client, student_token, draft)).status_code == 200
    activity_id = published_activity.id
    published_activity.status = status
    await db_session.flush()
    for path in (f"/api/posts/{draft['id']}", f"/api/me/posts/{draft['id']}"):
        result = await b1_client.get(path, headers=bearer(student_token))
        assert result.status_code == 200
        assert result.json()["activities"] == [{"activity_id": None, "title": "Activity unavailable", "unavailable": True}]
        if "activity_ids" in result.json():
            assert result.json()["activity_ids"] == []
    assert (await b1_client.get(f"/api/activities/{activity_id}/posts", headers=bearer(student_token))).status_code == 404
    assert (await b1_client.get("/api/me/writing-activities", headers=bearer(student_token))).json()["items"] == []


async def test_eligible_activity_keyset_deduplicates_checks(b1_client, student_token, student_profile, published_activity, db_session):
    await seed_checks(db_session, published_activity.id, student_profile.id)
    another = Activity(org_id=published_activity.org_id, created_by=published_activity.created_by,
                       title="Second eligible", type=ActivityType.GENERAL, status=ActivityStatus.ARCHIVED)
    db_session.add(another)
    await db_session.flush()
    check = await seed_checks(db_session, another.id, student_profile.id)
    second_window_id = (await db_session.exec(select(AttendanceWindow.id).where(
        AttendanceWindow.id != check.window_id).order_by(AttendanceWindow.id.desc()))).first()
    db_session.add(AttendanceCheck(window_id=second_window_id, student_id=student_profile.id, matched_activity_id=another.id))
    await db_session.flush()
    first = (await b1_client.get("/api/me/writing-activities?limit=1", headers=bearer(student_token))).json()
    assert first["items"][0]["activity_id"] == another.id and first["has_more"]
    second = (await b1_client.get("/api/me/writing-activities", headers=bearer(student_token), params={"limit": 1, "cursor": first["next_cursor"]})).json()
    assert second["items"][0]["activity_id"] == published_activity.id
    assert not second["has_more"] and second["next_cursor"] is None


async def test_draft_link_clear_noop_and_multilink_atomicity(
    b1_client, student_token, student_profile, published_activity, db_session,
):
    first_check = await seed_checks(db_session, published_activity.id, student_profile.id)
    another = Activity(org_id=published_activity.org_id, created_by=published_activity.created_by,
                       title="Another reflection activity", type=ActivityType.GENERAL, status=ActivityStatus.COMPLETED)
    db_session.add(another)
    await db_session.flush()
    second_check = await seed_checks(db_session, another.id, student_profile.id)
    links = [published_activity.id, another.id]
    draft = await new_draft(b1_client, student_token, body="a" * 500, activity_ids=links)
    noop = await b1_client.patch(f"/api/posts/{draft['id']}", headers=bearer(student_token),
        json={"expected_version": 1, "activity_ids": links[::-1]})
    assert noop.status_code == 200 and noop.json()["version"] == 1
    second_check.is_valid = False
    await db_session.flush()
    rejected = await publish(b1_client, student_token, draft)
    assert rejected.status_code == 409
    assert rejected.json()["details"]["activity_ids"] == [another.id]
    stored = await db_session.get(Post, draft["id"])
    assert stored.status == "DRAFT" and stored.version == 1
    cleared = await b1_client.patch(f"/api/posts/{draft['id']}", headers=bearer(student_token),
        json={"expected_version": 1, "activity_ids": [], "is_anonymous": True})
    assert cleared.status_code == 200 and cleared.json()["activity_ids"] == []
    assert cleared.json()["version"] == 2 and cleared.json()["is_anonymous"]
    assert first_check.is_valid and not second_check.is_valid
    assert (await db_session.exec(select(func.count()).select_from(PostActivity))).one() == 0


async def seed_committed_reflection(factory, actors):
    async with factory() as session:
        org = Organization(name="B1 race " + uuid.uuid4().hex, created_by=actors["admin"].user_id, is_active=True)
        session.add(org)
        await session.flush()
        activity = Activity(org_id=org.id, created_by=actors["admin"].user_id, title="Locked attendance",
                            type=ActivityType.GENERAL, status=ActivityStatus.PUBLISHED)
        session.add(activity)
        await session.flush()
        check = await seed_checks(session, activity.id, actors["author"].student_id)
        await session.commit()
        draft = await posts.create_post(session, actors["author"].student_id, CreatePostRequest(
            body="a" * 500, activity_ids=[activity.id]))
        return draft, activity.id, check.id


async def test_concurrent_invalidation_wins_before_publish_recheck(writing_session_factory, committed_actors):
    draft, activity_id, check_id = await seed_committed_reflection(writing_session_factory, committed_actors)
    checked = asyncio.Event()

    async with writing_session_factory() as invalidator:
        # Hold a real exclusive evidence lock before publication begins.
        await invalidator.exec(update(AttendanceCheck).where(AttendanceCheck.id == check_id).values(is_valid=False))

        async def publish_waiter():
            async with writing_session_factory() as publisher:
                checked.set()
                try:
                    await posts.publish_post(publisher, committed_actors["author"].student_id, draft.id, draft.version)
                except ConflictError as exc:
                    return exc.details["code"]

        task = asyncio.create_task(publish_waiter())
        async with asyncio.timeout(20):
            await checked.wait()
            await invalidator.commit()
            assert await task == "ACTIVITY_NOT_ELIGIBLE"
    async with writing_session_factory() as verify:
        row = await verify.get(Post, draft.id)
        assert row.status == "DRAFT" and row.published_at is None


@pytest.mark.parametrize("target", ["attendance", "activity"])
async def test_publication_share_locks_block_invalidation(writing_session_factory, committed_actors, target):
    from sqlalchemy import text

    draft, activity_id, check_id = await seed_committed_reflection(writing_session_factory, committed_actors)
    async with writing_session_factory() as publisher, writing_session_factory() as invalidator:
        await posts.lock_post(publisher, draft.id)
        await attendance.validate_eligible_activities(publisher, committed_actors["author"].student_id,
                                                       [activity_id], for_publication=True)
        await invalidator.exec(text("SET LOCAL lock_timeout = '100ms'"))
        from sqlalchemy.exc import DBAPIError

        mutation = (update(AttendanceCheck).where(AttendanceCheck.id == check_id).values(is_valid=False)
                    if target == "attendance" else
                    update(Activity).where(Activity.id == activity_id).values(status=ActivityStatus.CANCELLED))
        with pytest.raises(DBAPIError):
            await invalidator.exec(mutation)
        await invalidator.rollback()
        await publisher.commit()
        await invalidator.exec(mutation)
        await invalidator.commit()
