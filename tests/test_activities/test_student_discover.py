"""Tests for the Student Discover activities feed endpoint."""

from datetime import datetime, timezone, timedelta

from app.models.enums import ActivityStatus, WaitlistStatus
from tests.factories import (
    create_activity,
    create_organization,
    create_registration,
    create_student,
    create_waitlist_entry,
)


async def test_student_discover_returns_embedded_org_and_null_status(
    client,
    db_session,
    admin_user,
    student_token,
    test_organization,
):
    activity = await create_activity(
        db_session,
        org=test_organization,
        created_by=admin_user.id,
        title="Discoverable Activity",
    )

    response = await client.get(
        "/api/activities/discover/student",
        headers={"Authorization": f"Bearer {student_token}"},
    )

    assert response.status_code == 200, response.json()
    data = response.json()

    assert data["skip"] == 0
    assert data["limit"] == 20
    assert data["total"] == 1
    assert len(data["items"]) == 1

    item = data["items"][0]
    assert item["id"] == activity.id
    assert item["title"] == "Discoverable Activity"
    assert item["organization"] == {
        "id": test_organization.id,
        "name": test_organization.name,
        "logo_url": test_organization.logo_url,
    }
    assert item["current_participants"] == 0
    assert item["my_registration_status"] is None


async def test_student_discover_rejects_non_student(
    client,
    admin_token,
):
    response = await client.get(
        "/api/activities/discover/student",
        headers={"Authorization": f"Bearer {admin_token}"},
    )

    assert response.status_code == 403, response.json()


async def test_student_discover_excludes_inactive_org_and_non_published(
    client,
    db_session,
    admin_user,
    student_token,
    test_organization,
):
    active_published = await create_activity(
        db_session,
        org=test_organization,
        created_by=admin_user.id,
        title="Visible Activity",
    )
    await create_activity(
        db_session,
        org=test_organization,
        created_by=admin_user.id,
        title="Draft Activity",
        status=ActivityStatus.DRAFT,
    )

    inactive_org = await create_organization(
        db_session,
        name="Inactive Discover Org",
        created_by=admin_user.id,
    )
    inactive_org.is_active = False
    await create_activity(
        db_session,
        org=inactive_org,
        created_by=admin_user.id,
        title="Inactive Org Activity",
    )
    await db_session.flush()

    response = await client.get(
        "/api/activities/discover/student",
        headers={"Authorization": f"Bearer {student_token}"},
    )

    assert response.status_code == 200, response.json()
    data = response.json()
    assert data["total"] == 1
    assert [item["id"] for item in data["items"]] == [active_published.id]


async def test_student_discover_rejects_unsupported_status(
    client,
    student_token,
):
    response = await client.get(
        "/api/activities/discover/student?status=COMPLETED",
        headers={"Authorization": f"Bearer {student_token}"},
    )

    assert response.status_code == 400, response.json()
    assert "PUBLISHED" in response.json()["message"]


async def test_student_discover_registered_status_has_ids_actions_and_count(
    client,
    db_session,
    admin_user,
    student_profile,
    student_token,
    test_organization,
):
    activity = await create_activity(
        db_session,
        org=test_organization,
        created_by=admin_user.id,
    )
    registration = await create_registration(
        db_session,
        student=student_profile,
        activity=activity,
    )
    other_student = await create_student(db_session, name="Other Participant")
    await create_registration(
        db_session,
        student=other_student,
        activity=activity,
    )

    response = await client.get(
        "/api/activities/discover/student",
        headers={"Authorization": f"Bearer {student_token}"},
    )

    assert response.status_code == 200, response.json()
    item = response.json()["items"][0]
    status = item["my_registration_status"]

    assert item["current_participants"] == 2
    assert status["user_state"] == "REGISTERED"
    assert status["registration_id"] == registration.id
    assert status["track_id"] == registration.track_id
    assert status["waitlist_position"] is None
    assert status["actions"]["can_register"] is False
    assert status["actions"]["can_withdraw"] is True
    assert status["actions"]["can_join_waitlist"] is False
    assert status["actions"]["can_leave_waitlist"] is False


async def test_student_discover_waitlisted_status_has_position_and_ignores_cancelled(
    client,
    db_session,
    admin_user,
    student_profile,
    student_token,
    test_organization,
):
    now = datetime.now(timezone.utc)
    activity = await create_activity(
        db_session,
        org=test_organization,
        created_by=admin_user.id,
        max_participants=1,
        has_waitlist=True,
        waitlist_max=10,
    )
    filler = await create_student(db_session, name="Registered Filler")
    await create_registration(db_session, student=filler, activity=activity)

    cancelled_student = await create_student(db_session, name="Cancelled Waitlist")
    await create_waitlist_entry(
        db_session,
        student=cancelled_student,
        activity=activity,
        status=WaitlistStatus.CANCELLED,
        joined_at=now - timedelta(minutes=10),
    )
    first_waitlisted = await create_student(db_session, name="First Waiting")
    await create_waitlist_entry(
        db_session,
        student=first_waitlisted,
        activity=activity,
        joined_at=now - timedelta(minutes=5),
    )
    waitlist_entry = await create_waitlist_entry(
        db_session,
        student=student_profile,
        activity=activity,
        joined_at=now,
    )

    response = await client.get(
        "/api/activities/discover/student",
        headers={"Authorization": f"Bearer {student_token}"},
    )

    assert response.status_code == 200, response.json()
    status = response.json()["items"][0]["my_registration_status"]

    assert status["user_state"] == "WAITLISTED"
    assert status["registration_id"] is None
    assert status["track_id"] == waitlist_entry.track_id
    assert status["waitlist_position"] == 2
    assert status["actions"]["can_register"] is False
    assert status["actions"]["can_withdraw"] is False
    assert status["actions"]["can_join_waitlist"] is False
    assert status["actions"]["can_leave_waitlist"] is True
