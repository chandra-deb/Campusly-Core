"""Tests for org-wide acting-president delegation (multiple acting presidents)."""
from datetime import timedelta

from app.core.security import create_access_token
from app.models import ActivitySession
from tests.factories import assign_president, create_organization, create_student


def auth(student) -> dict:
    return {
        "Authorization": f"Bearer {create_access_token({'sub': student.user_id, 'student_id': student.id})}"
    }


def acting_url(org_id: int) -> str:
    return f"/api/organizations/{org_id}/acting-president"


def acting_student_url(org_id: int, student_id: int) -> str:
    return f"/api/organizations/{org_id}/acting-president/{student_id}"


async def assign_acting(client, president, org, target):
    response = await client.put(
        acting_url(org.id),
        headers=auth(president),
        json={"student_id": target.id},
    )
    assert response.status_code == 200, response.text
    return response


async def test_multiple_acting_presidents_listed_sorted_and_have_full_powers(
    client, db_session, test_organization, published_activity,
):
    president = await create_student(db_session)
    await assign_president(db_session, student=president, organization=test_organization)
    acting_first = await create_student(db_session)  # no org membership required
    acting_second = await create_student(db_session)
    helper = await create_student(db_session)

    first_response = await assign_acting(
        client, president, test_organization, acting_first
    )
    payload = first_response.json()
    assert payload["org_id"] == test_organization.id
    assert len(payload["acting_presidents"]) == 1
    details = payload["acting_presidents"][0]
    assert details["student_id"] == acting_first.id
    assert details["university_id"] == acting_first.student_id
    assert details["name"] == acting_first.user.name
    assert details["assigned_by_user_id"] == president.user_id
    assert details["assigned_at"] is not None

    # Adding a second acting president keeps the first active.
    second_response = await assign_acting(
        client, president, test_organization, acting_second
    )
    listed = second_response.json()["acting_presidents"]
    assert [row["student_id"] for row in listed] == [
        acting_first.id,
        acting_second.id,
    ]

    # GET reports both acting presidents to the real and acting presidents.
    for caller in (president, acting_first, acting_second):
        response = await client.get(acting_url(test_organization.id), headers=auth(caller))
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["org_id"] == test_organization.id
        assert [row["student_id"] for row in body["acting_presidents"]] == [
            acting_first.id,
            acting_second.id,
        ]

    # /me exposes each acting role through the existing organization_roles list.
    for acting in (acting_first, acting_second):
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

    # Both acting presidents can create activities for the org.
    for acting, title in ((acting_first, "Acting Event 1"), (acting_second, "Acting Event 2")):
        created = await client.post(
            "/api/activities",
            headers=auth(acting),
            json={"org_id": test_organization.id, "title": title, "type": "GENERAL"},
        )
        assert created.status_code == 201, created.text

    # Both acting presidents can review registrations.
    for acting in (acting_first, acting_second):
        registrations = await client.get(
            f"/api/activities/{published_activity.id}/registrations",
            headers=auth(acting),
        )
        assert registrations.status_code == 200, registrations.text

    # First acting president can manage special checks and org president endpoints.
    special = await client.post(
        f"/api/activities/{published_activity.id}/special-checks/window/open",
        headers=auth(acting_first),
    )
    assert special.status_code == 201, special.text

    for acting in (acting_first, acting_second):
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
        headers=auth(acting_first),
        json={
            "opens_at": (start + timedelta(hours=1)).isoformat(),
            "closes_at": (start + timedelta(hours=1, minutes=30)).isoformat(),
        },
    )
    assert window.status_code == 201, window.text

    volunteers = await client.post(
        f"/api/sessions/{event_session.id}/volunteers",
        headers=auth(acting_second),
        json={"student_ids": [helper.id]},
    )
    assert volunteers.status_code == 201, volunteers.text


async def test_duplicate_assignment_is_idempotent(
    client, db_session, test_organization,
):
    president = await create_student(db_session)
    await assign_president(db_session, student=president, organization=test_organization)
    acting = await create_student(db_session)

    first = await assign_acting(client, president, test_organization, acting)
    first_details = first.json()["acting_presidents"][0]

    # Assigning the same active acting president again does not duplicate rows.
    again = await assign_acting(client, president, test_organization, acting)
    assert again.json()["acting_presidents"] == [first_details]

    # Re-assigning one of several acting presidents leaves the list unchanged.
    other = await create_student(db_session)
    await assign_acting(client, president, test_organization, other)
    repeated = await assign_acting(client, president, test_organization, acting)
    listed = repeated.json()["acting_presidents"]
    assert [row["student_id"] for row in listed] == [acting.id, other.id]


async def test_per_person_revoke_leaves_other_acting_president_active(
    client, db_session, test_organization, published_activity,
):
    president = await create_student(db_session)
    await assign_president(db_session, student=president, organization=test_organization)
    first = await create_student(db_session)
    second = await create_student(db_session)

    await assign_acting(client, president, test_organization, first)
    await assign_acting(client, president, test_organization, second)

    revoked = await client.delete(
        acting_student_url(test_organization.id, first.id),
        headers=auth(president),
    )
    assert revoked.status_code == 200, revoked.text
    assert [row["student_id"] for row in revoked.json()["acting_presidents"]] == [
        second.id
    ]

    # The revoked acting president loses presidential access.
    denied = await client.post(
        "/api/activities",
        headers=auth(first),
        json={"org_id": test_organization.id, "title": "Stale Acting", "type": "GENERAL"},
    )
    assert denied.status_code == 403, denied.text
    denied = await client.get(
        f"/api/activities/{published_activity.id}/registrations",
        headers=auth(first),
    )
    assert denied.status_code == 403, denied.text

    # The other acting president keeps access.
    allowed = await client.get(
        f"/api/activities/{published_activity.id}/registrations",
        headers=auth(second),
    )
    assert allowed.status_code == 200, allowed.text
    allowed = await client.post(
        "/api/activities",
        headers=auth(second),
        json={"org_id": test_organization.id, "title": "Still Acting", "type": "GENERAL"},
    )
    assert allowed.status_code == 201, allowed.text

    me = await client.get("/api/auth/me", headers=auth(first))
    assert [row for row in me.json()["organization_roles"] if row["is_acting"]] == []
    me = await client.get("/api/auth/me", headers=auth(second))
    assert len([row for row in me.json()["organization_roles"] if row["is_acting"]]) == 1

    # Per-person revoke is idempotent, including for a student never assigned.
    again = await client.delete(
        acting_student_url(test_organization.id, first.id),
        headers=auth(president),
    )
    assert again.status_code == 200, again.text
    assert [row["student_id"] for row in again.json()["acting_presidents"]] == [
        second.id
    ]
    never_assigned = await create_student(db_session)
    noop = await client.delete(
        acting_student_url(test_organization.id, never_assigned.id),
        headers=auth(president),
    )
    assert noop.status_code == 200, noop.text
    assert [row["student_id"] for row in noop.json()["acting_presidents"]] == [
        second.id
    ]

    # Real president still has access.
    still = await client.get(acting_url(test_organization.id), headers=auth(president))
    assert still.status_code == 200, still.text


async def test_revoke_all_clears_every_acting_president(
    client, db_session, test_organization, published_activity,
):
    president = await create_student(db_session)
    await assign_president(db_session, student=president, organization=test_organization)
    first = await create_student(db_session)
    second = await create_student(db_session)

    await assign_acting(client, president, test_organization, first)
    await assign_acting(client, president, test_organization, second)

    revoked = await client.delete(acting_url(test_organization.id), headers=auth(president))
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["acting_presidents"] == []

    for acting in (first, second):
        denied = await client.get(
            f"/api/activities/{published_activity.id}/registrations",
            headers=auth(acting),
        )
        assert denied.status_code == 403, denied.text
        denied = await client.post(
            f"/api/activities/{published_activity.id}/special-checks/window/open",
            headers=auth(acting),
        )
        assert denied.status_code == 403, denied.text
        me = await client.get("/api/auth/me", headers=auth(acting))
        assert [row for row in me.json()["organization_roles"] if row["is_acting"]] == []

    # Revoke-all is idempotent.
    again = await client.delete(acting_url(test_organization.id), headers=auth(president))
    assert again.status_code == 200, again.text
    assert again.json()["acting_presidents"] == []


async def test_permissions_and_validation_errors(
    client, db_session, test_organization,
):
    president = await create_student(db_session)
    await assign_president(db_session, student=president, organization=test_organization)
    acting = await create_student(db_session)
    member = await create_student(db_session)
    target = await create_student(db_session)
    await assign_acting(client, president, test_organization, acting)

    # Non-president cannot read or manage delegations.
    for method, url, body in (
        ("get", acting_url(test_organization.id), None),
        ("put", acting_url(test_organization.id), {"student_id": member.id}),
        ("delete", acting_url(test_organization.id), None),
        ("delete", acting_student_url(test_organization.id, acting.id), None),
    ):
        kwargs = {"headers": auth(member)}
        if body is not None:
            kwargs["json"] = body
        response = await getattr(client, method)(url, **kwargs)
        assert response.status_code == 403, (method, url, response.text)

    # Acting presidents can read but cannot assign or revoke.
    denied = await client.get(acting_url(test_organization.id), headers=auth(acting))
    assert denied.status_code == 200, denied.text
    for method, url, body in (
        ("put", acting_url(test_organization.id), {"student_id": target.id}),
        ("delete", acting_url(test_organization.id), None),
        ("delete", acting_student_url(test_organization.id, acting.id), None),
    ):
        kwargs = {"headers": auth(acting)}
        if body is not None:
            kwargs["json"] = body
        response = await getattr(client, method)(url, **kwargs)
        assert response.status_code == 403, (method, url, response.text)

    # The failed calls did not change the delegation.
    current = await client.get(acting_url(test_organization.id), headers=auth(president))
    assert [row["student_id"] for row in current.json()["acting_presidents"]] == [
        acting.id
    ]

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

    # Unknown organization is 404 for both read and manage endpoints.
    missing_org = await client.get(
        acting_url(999999999), headers=auth(president)
    )
    assert missing_org.status_code == 404, missing_org.text
    missing_org = await client.put(
        acting_url(999999999),
        headers=auth(president),
        json={"student_id": target.id},
    )
    assert missing_org.status_code == 404, missing_org.text

    # Other organization's president cannot touch this organization.
    other_org_president = await create_student(db_session)
    other_org = await create_organization(db_session)
    await assign_president(
        db_session, student=other_org_president, organization=other_org
    )
    for method, url, body in (
        ("get", acting_url(test_organization.id), None),
        ("put", acting_url(test_organization.id), {"student_id": member.id}),
        ("delete", acting_url(test_organization.id), None),
        ("delete", acting_student_url(test_organization.id, acting.id), None),
    ):
        kwargs = {"headers": auth(other_org_president)}
        if body is not None:
            kwargs["json"] = body
        response = await getattr(client, method)(url, **kwargs)
        assert response.status_code == 403, (method, url, response.text)

    # Delegation of this org remains unchanged.
    current = await client.get(acting_url(test_organization.id), headers=auth(president))
    assert [row["student_id"] for row in current.json()["acting_presidents"]] == [
        acting.id
    ]
