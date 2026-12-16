"""Tests for simple org-wide acting-president delegation."""
from datetime import timedelta

from app.core.security import create_access_token
from app.models import ActivitySession
from tests.factories import assign_president, create_student


def auth(student) -> dict:
    return {
        "Authorization": f"Bearer {create_access_token({'sub': student.user_id, 'student_id': student.id})}"
    }


def acting_url(org_id: int) -> str:
    return f"/api/organizations/{org_id}/acting-president"


async def assign_acting(client, president, org, target):
    response = await client.put(
        acting_url(org.id),
        headers=auth(president),
        json={"student_id": target.id},
    )
    assert response.status_code == 200, response.text
    return response


async def test_president_assigns_acting_president_with_full_org_powers(
    client, db_session, test_organization, published_activity,
):
    president = await create_student(db_session)
    await assign_president(db_session, student=president, organization=test_organization)
    acting = await create_student(db_session)  # no org membership required
    helper = await create_student(db_session)

    assigned = await assign_acting(client, president, test_organization, acting)
    details = assigned.json()["acting_president"]
    assert details["student_id"] == acting.id
    assert details["university_id"] == acting.student_id
    assert details["name"] == acting.user.name
    assert details["assigned_by_user_id"] == president.user_id
    assert details["assigned_at"] is not None

    # GET reports the current acting president to both real and acting president.
    for caller in (president, acting):
        response = await client.get(acting_url(test_organization.id), headers=auth(caller))
        assert response.status_code == 200, response.text
        assert response.json()["acting_president"]["student_id"] == acting.id

    # /me exposes the acting role through the existing organization_roles list.
    me = await client.get("/api/auth/me", headers=auth(acting))
    assert me.status_code == 200, me.text
    acting_roles = [
        row for row in me.json()["organization_roles"]
        if row["org_id"] == test_organization.id
    ]
    assert len(acting_roles) == 1
    assert acting_roles[0]["org_name"] == test_organization.name
    assert acting_roles[0]["role"] == "PRESIDENT"
    assert acting_roles[0]["is_active"] is True
    assert acting_roles[0]["is_acting"] is True

    # Real president /me still reports a non-acting PRESIDENT role.
    me = await client.get("/api/auth/me", headers=auth(president))
    president_roles = [
        row for row in me.json()["organization_roles"]
        if row["org_id"] == test_organization.id
    ]
    assert len(president_roles) == 1
    assert president_roles[0]["role"] == "PRESIDENT"
    assert president_roles[0]["is_acting"] is False

    # Acting president can create activities for the org.
    created = await client.post(
        "/api/activities",
        headers=auth(acting),
        json={"org_id": test_organization.id, "title": "Acting Event", "type": "GENERAL"},
    )
    assert created.status_code == 201, created.text

    # Acting president can review registrations and manage special checks.
    registrations = await client.get(
        f"/api/activities/{published_activity.id}/registrations",
        headers=auth(acting),
    )
    assert registrations.status_code == 200, registrations.text

    special = await client.post(
        f"/api/activities/{published_activity.id}/special-checks/window/open",
        headers=auth(acting),
    )
    assert special.status_code == 201, special.text

    # Acting president can use organization-scoped president endpoints.
    org_students = await client.get(
        f"/api/organizations/{test_organization.id}/students/{helper.id}/activities",
        headers=auth(acting),
    )
    assert org_students.status_code == 200, org_students.text

    # Event-day attendance + volunteer management are delegated too.
    start = published_activity.start_date
    event_session = ActivitySession(
        activity_id=published_activity.id,
        session_number=1,
        session_date=start.date(),
        start_time=start,
        end_time=published_activity.end_date,
    )
    db_session.add(event_session)
    await db_session.flush()

    window = await client.post(
        f"/api/attendance/sessions/{event_session.id}/windows",
        headers=auth(acting),
        json={
            "opens_at": (start + timedelta(hours=1)).isoformat(),
            "closes_at": (start + timedelta(hours=1, minutes=30)).isoformat(),
        },
    )
    assert window.status_code == 201, window.text

    volunteers = await client.post(
        f"/api/sessions/{event_session.id}/volunteers",
        headers=auth(acting),
        json={"student_ids": [helper.id]},
    )
    assert volunteers.status_code == 201, volunteers.text


async def test_acting_president_cannot_assign_or_revoke_acting_president(
    client, db_session, test_organization,
):
    president = await create_student(db_session)
    await assign_president(db_session, student=president, organization=test_organization)
    acting = await create_student(db_session)
    replacement = await create_student(db_session)
    await assign_acting(client, president, test_organization, acting)

    denied = await client.put(
        acting_url(test_organization.id),
        headers=auth(acting),
        json={"student_id": replacement.id},
    )
    assert denied.status_code == 403, denied.text

    denied = await client.delete(acting_url(test_organization.id), headers=auth(acting))
    assert denied.status_code == 403, denied.text

    # The failed calls did not change the delegation.
    current = await client.get(acting_url(test_organization.id), headers=auth(acting))
    assert current.json()["acting_president"]["student_id"] == acting.id


async def test_revoke_removes_powers_and_reassign_replaces_previous_acting(
    client, db_session, test_organization, published_activity,
):
    president = await create_student(db_session)
    await assign_president(db_session, student=president, organization=test_organization)
    first = await create_student(db_session)
    second = await create_student(db_session)

    await assign_acting(client, president, test_organization, first)
    # Assigning a new student replaces the previous acting president.
    replaced = await assign_acting(client, president, test_organization, second)
    assert replaced.json()["acting_president"]["student_id"] == second.id

    denied = await client.post(
        "/api/activities",
        headers=auth(first),
        json={"org_id": test_organization.id, "title": "Stale Acting", "type": "GENERAL"},
    )
    assert denied.status_code == 403, denied.text

    allowed = await client.get(
        f"/api/activities/{published_activity.id}/registrations",
        headers=auth(second),
    )
    assert allowed.status_code == 200, allowed.text

    # Revoke; the current acting president loses presidential access everywhere.
    revoked = await client.delete(acting_url(test_organization.id), headers=auth(president))
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["acting_president"] is None

    for path in (
        f"/api/activities/{published_activity.id}/registrations",
        f"/api/organizations/{test_organization.id}/students/{first.id}/activities",
    ):
        response = await client.get(path, headers=auth(second))
        assert response.status_code == 403, (path, response.text)

    denied = await client.post(
        f"/api/activities/{published_activity.id}/special-checks/window/open",
        headers=auth(second),
    )
    assert denied.status_code == 403, denied.text

    me = await client.get("/api/auth/me", headers=auth(second))
    assert [row for row in me.json()["organization_roles"] if row["is_acting"]] == []

    # Real president still has access, and revoke is idempotent.
    still = await client.get(acting_url(test_organization.id), headers=auth(president))
    assert still.status_code == 200
    again = await client.delete(acting_url(test_organization.id), headers=auth(president))
    assert again.status_code == 200, again.text


async def test_assignment_validation_and_permissions(
    client, db_session, test_organization,
):
    president = await create_student(db_session)
    await assign_president(db_session, student=president, organization=test_organization)
    member = await create_student(db_session)
    target = await create_student(db_session)
    await assign_acting(client, president, test_organization, target)

    # Non-president cannot assign or revoke.
    denied = await client.put(
        acting_url(test_organization.id),
        headers=auth(member),
        json={"student_id": member.id},
    )
    assert denied.status_code == 403, denied.text
    denied = await client.delete(acting_url(test_organization.id), headers=auth(member))
    assert denied.status_code == 403, denied.text

    # Unknown student is 404; assigning the real president is rejected.
    missing = await client.put(
        acting_url(test_organization.id),
        headers=auth(president),
        json={"student_id": 999999999},
    )
    assert missing.status_code == 404, missing.text

    self_assign = await client.put(
        acting_url(test_organization.id),
        headers=auth(president),
        json={"student_id": president.id},
    )
    assert self_assign.status_code == 400, self_assign.text

    # Other organization's president cannot touch this organization.
    other_org_president = await create_student(db_session)
    from tests.factories import create_organization

    other_org = await create_organization(db_session)
    await assign_president(
        db_session, student=other_org_president, organization=other_org
    )
    foreign = await client.put(
        acting_url(test_organization.id),
        headers=auth(other_org_president),
        json={"student_id": member.id},
    )
    assert foreign.status_code == 403, foreign.text
