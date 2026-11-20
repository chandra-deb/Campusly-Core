"""Mode switching in the DRAFT registration-settings endpoint."""
from app.core.config import settings
from app.models import Activity
from app.models.enums import ActivityStatus, ActivityType


async def _draft(db_session, org_id, creator_id, **kwargs):
    activity = Activity(
        org_id=org_id,
        created_by=creator_id,
        title="Registration settings mode switch",
        type=ActivityType.GENERAL,
        status=ActivityStatus.DRAFT,
        **kwargs,
    )
    db_session.add(activity)
    await db_session.commit()
    await db_session.refresh(activity)
    return activity


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


async def test_individual_to_team_clears_incompatible_settings(
    client, db_session, admin_user, admin_token, test_organization
):
    # The caller sends only the fields that apply to the new mode.
    activity = await _draft(
        db_session, test_organization.id, admin_user.id,
        max_participants=30, waitlist_max=10, has_waitlist=True,
        requires_approval=True, questionnaire_schema={"questions": [1]},
        priority_departments=["CST"], member_invite_token="legacy-token",
    )

    response = await client.patch(
        f"/api/activities/{activity.id}/registration-settings",
        headers=_headers(admin_token),
        json={
            "registration_mode": "TEAM",
            "team_size_min": 2,
            "team_size_max": 4,
            "max_teams": 3,
            "max_waitlisted_teams": 2,
            "has_waitlist": True,
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["registration_mode"] == "TEAM"
    assert data["max_participants"] is None
    assert data["waitlist_max"] is None
    assert data["requires_approval"] is False
    assert data["questionnaire_schema"] == {}
    assert data["priority_departments"] == []
    assert data["priority_academic_levels"] == []
    assert data["team_grace_seconds"] == settings.TEAM_MEMBERSHIP_GRACE_MINUTES * 60

    await db_session.refresh(activity)
    assert activity.registration_mode == "TEAM"
    assert activity.member_invite_token is None


async def test_team_to_individual_clears_team_settings(
    client, db_session, admin_user, admin_token, test_organization
):
    activity = await _draft(
        db_session, test_organization.id, admin_user.id,
        registration_mode="TEAM", team_size_min=2, team_size_max=4,
        max_teams=3, max_waitlisted_teams=2, team_grace_seconds=1800,
        has_waitlist=True,
    )

    response = await client.patch(
        f"/api/activities/{activity.id}/registration-settings",
        headers=_headers(admin_token),
        json={"registration_mode": "INDIVIDUAL", "max_participants": 25},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["registration_mode"] == "INDIVIDUAL"
    for field in ("team_size_min", "team_size_max", "max_teams",
                  "max_waitlisted_teams", "team_grace_seconds"):
        assert data[field] is None

    await db_session.refresh(activity)
    assert activity.max_participants == 25
    assert activity.team_size_min is None


async def test_explicit_nulls_are_normalized_without_mode_switch(
    client, db_session, admin_user, admin_token, test_organization
):
    # The request schema marks these Optional, but the columns are NOT NULL.
    activity = await _draft(
        db_session, test_organization.id, admin_user.id,
        questionnaire_schema={"questions": [1]}, priority_departments=["CST"],
    )

    response = await client.patch(
        f"/api/activities/{activity.id}/registration-settings",
        headers=_headers(admin_token),
        json={
            "registration_mode": "INDIVIDUAL",
            "questionnaire_schema": None,
            "priority_departments": None,
            "priority_academic_levels": None,
            "requires_approval": None,
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["questionnaire_schema"] == {}
    assert data["priority_departments"] == []
    assert data["priority_academic_levels"] == []
    assert data["requires_approval"] is False
