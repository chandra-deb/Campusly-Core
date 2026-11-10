"""
Related activities - authorization.
"""
import pytest
from sqlmodel import select, func

from app.models.activity import Activity
from app.models.activity_group import ActivityGroup
from app.core.security import create_access_token
from tests.factories import (
    assign_president,
    create_activity,
    create_draft_activity,
    create_student,
)


def url(activity_id: int, suffix: str = "related-activities") -> str:
    return f"/api/activities/{activity_id}/{suffix}"


async def group_count(db_session) -> int:
    return (await db_session.exec(select(func.count()).select_from(ActivityGroup))).one()


# =============================================================================
# Allowed actors
# =============================================================================

async def test_active_president_can_manage_group(client, db_session, president, org):
    a = await create_activity(db_session, org=org)
    b = await create_activity(db_session, org=org)

    link = await client.post(url(a.id), headers=president.headers, json={"related_activity_id": b.id})
    listing = await client.get(url(a.id), headers=president.headers)
    candidates = await client.get(url(a.id, "link-candidates"), headers=president.headers)
    unlink = await client.delete(url(a.id, "activity-group"), headers=president.headers)

    assert link.status_code == 200
    assert listing.status_code == 200
    assert candidates.status_code == 200
    assert unlink.status_code == 204


async def test_admin_override_works(client, db_session, admin, org):
    a = await create_activity(db_session, org=org)
    b = await create_activity(db_session, org=org)

    link = await client.post(url(a.id), headers=admin.headers, json={"related_activity_id": b.id})
    listing = await client.get(url(a.id), headers=admin.headers)
    unlink = await client.delete(url(a.id, "activity-group"), headers=admin.headers)

    assert link.status_code == 200
    assert listing.status_code == 200
    assert unlink.status_code == 204


# =============================================================================
# Denied actors (all four endpoints)
# =============================================================================

@pytest.fixture(params=["plain_student", "volunteer_member", "inactive_president", "other_president"])
def non_manager(request, plain_student, volunteer_member, inactive_president, other_president):
    return {
        "plain_student": plain_student,
        "volunteer_member": volunteer_member,
        "inactive_president": inactive_president,
        "other_president": other_president,
    }[request.param]


async def test_non_managers_denied_on_all_endpoints(client, db_session, org, non_manager):
    actor = non_manager
    a = await create_activity(db_session, org=org)
    b = await create_activity(db_session, org=org)

    responses = [
        await client.get(url(a.id), headers=actor.headers),
        await client.get(url(a.id, "link-candidates"), headers=actor.headers),
        await client.post(url(a.id), headers=actor.headers, json={"related_activity_id": b.id}),
        await client.delete(url(a.id, "activity-group"), headers=actor.headers),
    ]

    assert [r.status_code for r in responses] == [403, 403, 403, 403]
    assert await group_count(db_session) == 0


async def test_reviewer_only_access_is_not_sufficient(client, db_session, org, reviewer):
    a = await create_activity(db_session, org=org)
    b = await create_activity(db_session, org=org)
    a.reviewer_emails = ["reviewer@test.com"]
    b.reviewer_emails = ["reviewer@test.com"]
    db_session.add_all([a, b])
    await db_session.flush()

    responses = [
        await client.get(url(a.id), headers=reviewer.headers),
        await client.get(url(a.id, "link-candidates"), headers=reviewer.headers),
        await client.post(url(a.id), headers=reviewer.headers, json={"related_activity_id": b.id}),
        await client.delete(url(a.id, "activity-group"), headers=reviewer.headers),
    ]

    assert [r.status_code for r in responses] == [403, 403, 403, 403]
    assert await group_count(db_session) == 0


async def test_unauthenticated_requests_rejected(client, db_session, org):
    a = await create_activity(db_session, org=org)

    resp = await client.get(url(a.id))

    assert resp.status_code in (401, 403)


# =============================================================================
# Both activities must be independently authorized
# =============================================================================

async def test_president_cannot_link_to_activity_they_do_not_manage(
    client, db_session, president, org, other_org
):
    mine = await create_activity(db_session, org=org)
    foreign = await create_activity(db_session, org=other_org)

    resp = await client.post(
        url(mine.id), headers=president.headers, json={"related_activity_id": foreign.id}
    )

    assert resp.status_code == 403
    assert await group_count(db_session) == 0


async def test_president_of_both_orgs_gets_400_not_403_for_cross_org(
    client, db_session, org, other_org
):
    student = await create_student(db_session, name="Double President")
    await assign_president(db_session, student=student, organization=org)
    await assign_president(db_session, student=student, organization=other_org)
    token = create_access_token({"sub": student.user.id, "student_id": student.id})
    a = await create_activity(db_session, org=org)
    b = await create_activity(db_session, org=other_org)

    resp = await client.post(
        url(a.id),
        headers={"Authorization": f"Bearer {token}"},
        json={"related_activity_id": b.id},
    )

    assert resp.status_code == 400
    assert await group_count(db_session) == 0


async def test_draft_summaries_not_exposed_without_management_permission(
    client, db_session, president, plain_student, org
):
    a = await create_activity(db_session, org=org)
    d = await create_draft_activity(db_session, org=org, title="Secret draft")
    await client.post(url(a.id), headers=president.headers, json={"related_activity_id": d.id})

    denied = await client.get(url(a.id), headers=plain_student.headers)
    candidates = await client.get(url(a.id, "link-candidates"), headers=plain_student.headers)

    assert denied.status_code == 403
    assert candidates.status_code == 403
    assert "Secret draft" not in denied.text + candidates.text


async def test_destination_access_is_checked_independently_of_link(
    client, db_session, president, plain_student, org
):
    """Being linked grants nothing: a non-manager still can't use the destination's controls."""
    a = await create_activity(db_session, org=org)
    b = await create_activity(db_session, org=org)
    await client.post(url(a.id), headers=president.headers, json={"related_activity_id": b.id})

    # Both are management-only endpoints of the destination activity. (Plain
    # GET /activities/{id} is readable by any authenticated user, so it can't
    # demonstrate this.)
    related = await client.get(url(b.id), headers=plain_student.headers)
    invite = await client.get(url(b.id, "member-invite"), headers=plain_student.headers)

    assert related.status_code == 403
    assert invite.status_code == 403


async def test_group_id_not_exposed_on_shared_activity_responses(
    client, db_session, president, plain_student, org
):
    """group_id stays out of student-readable activity responses (V1 contract)."""
    a = await create_activity(db_session, org=org)
    b = await create_activity(db_session, org=org)
    await client.post(url(a.id), headers=president.headers, json={"related_activity_id": b.id})

    detail = await client.get(f"/api/activities/{a.id}", headers=plain_student.headers)
    listing = await client.get("/api/activities", headers=plain_student.headers)

    assert detail.status_code == 200
    assert "group_id" not in detail.json()
    assert listing.status_code == 200
    assert all("group_id" not in item for item in listing.json())
