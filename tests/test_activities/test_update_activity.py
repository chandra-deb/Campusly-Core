"""Tests for PATCH /api/activities/{activity_id} profile updates."""

from app.models.enums import ActivityStatus, ActivityType
from tests.factories import create_activity, create_draft_activity


async def test_update_activity_profile_draft_success(
    client,
    db_session,
    admin_user,
    admin_token,
    test_organization,
):
    activity = await create_draft_activity(
        db_session,
        org=test_organization,
        created_by=admin_user.id,
        title="Initial Title",
        activity_type=ActivityType.GENERAL,
        max_participants=80,
        has_waitlist=True,
        waitlist_max=15,
        priority_departments=["CST"],
    )

    response = await client.patch(
        f"/api/activities/{activity.id}",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={
            "title": "Spring Innovation Workshop",
            "description": "Updated activity description shown in president and student flows.",
            "category": "Workshop",
            "type": "WORKSHOP",
            "max_participants": 120,
            "has_waitlist": True,
            "waitlist_max": 40,
            "priority_departments": ["CST", "AI"],
        },
    )

    assert response.status_code == 200, response.json()
    data = response.json()

    assert data["id"] == activity.id
    assert data["status"] == ActivityStatus.DRAFT.value
    assert data["title"] == "Spring Innovation Workshop"
    assert data["description"] == "Updated activity description shown in president and student flows."
    assert data["category"] == "Workshop"
    assert data["type"] == "WORKSHOP"
    assert data["max_participants"] == 120
    assert data["has_waitlist"] is True
    assert data["waitlist_max"] == 40
    assert data["priority_departments"] == ["CST", "AI"]
    assert data["sessions"] == []
    assert data["stamp_rules"] == []


async def test_update_activity_profile_partial_patch_keeps_other_fields(
    client,
    db_session,
    admin_user,
    admin_token,
    test_organization,
):
    activity = await create_draft_activity(
        db_session,
        org=test_organization,
        created_by=admin_user.id,
        title="Original Title",
        activity_type=ActivityType.GENERAL,
        max_participants=75,
        has_waitlist=True,
        waitlist_max=20,
        priority_departments=["AI"],
    )

    response = await client.patch(
        f"/api/activities/{activity.id}",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={
            "title": "Renamed Activity",
            "priority_departments": [],
        },
    )

    assert response.status_code == 200, response.json()
    data = response.json()

    assert data["title"] == "Renamed Activity"
    assert data["priority_departments"] == []
    assert data["max_participants"] == 75
    assert data["has_waitlist"] is True
    assert data["waitlist_max"] == 20


async def test_update_activity_profile_disabling_waitlist_forces_waitlist_max_null(
    client,
    db_session,
    admin_user,
    admin_token,
    test_organization,
):
    activity = await create_draft_activity(
        db_session,
        org=test_organization,
        created_by=admin_user.id,
        has_waitlist=True,
        waitlist_max=50,
    )

    response = await client.patch(
        f"/api/activities/{activity.id}",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={
            "has_waitlist": False,
            "waitlist_max": 999,
        },
    )

    assert response.status_code == 200, response.json()
    data = response.json()

    assert data["has_waitlist"] is False
    assert data["waitlist_max"] is None


async def test_update_activity_profile_rejects_non_draft(
    client,
    db_session,
    admin_user,
    admin_token,
    test_organization,
):
    activity = await create_activity(
        db_session,
        org=test_organization,
        created_by=admin_user.id,
        status=ActivityStatus.PUBLISHED,
    )

    response = await client.patch(
        f"/api/activities/{activity.id}",
        headers={"Authorization": f"Bearer {admin_token}"},
        json={"title": "Should Fail"},
    )

    assert response.status_code == 409, response.json()
    assert "editable only in DRAFT" in response.json()["message"]


async def test_update_activity_profile_requires_president_or_admin(
    client,
    db_session,
    admin_user,
    student_token,
    test_organization,
):
    activity = await create_draft_activity(
        db_session,
        org=test_organization,
        created_by=admin_user.id,
    )

    response = await client.patch(
        f"/api/activities/{activity.id}",
        headers={"Authorization": f"Bearer {student_token}"},
        json={"title": "Unauthorized Update"},
    )

    assert response.status_code == 403, response.json()
