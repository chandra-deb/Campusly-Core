"""
Related activities - group behavior (link / list / candidates / unlink).
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlmodel import select, func

from app.exceptions import ConflictError
from app.models.activity import Activity
from app.models.activity_group import ActivityGroup
from app.models.enums import ActivityStatus
from app.services.related_activity_service import RelatedActivityService
from tests.factories import create_activity, create_draft_activity


def link_url(activity_id: int) -> str:
    return f"/api/activities/{activity_id}/related-activities"


def candidates_url(activity_id: int) -> str:
    return f"/api/activities/{activity_id}/link-candidates"


def unlink_url(activity_id: int) -> str:
    return f"/api/activities/{activity_id}/activity-group"


async def link(client, actor, source, target):
    return await client.post(
        link_url(source.id),
        headers=actor.headers,
        json={"related_activity_id": target.id},
    )


async def group_count(db_session) -> int:
    return (await db_session.exec(select(func.count()).select_from(ActivityGroup))).one()


async def reload(db_session, activity) -> Activity:
    result = await db_session.exec(
        select(Activity)
        .where(Activity.id == activity.id)
        .execution_options(populate_existing=True)
    )
    return result.one()


# =============================================================================
# Link behavior
# =============================================================================

async def test_two_ungrouped_activities_become_one_group(client, db_session, president, org):
    a = await create_activity(db_session, org=org)
    b = await create_activity(db_session, org=org)

    resp = await link(client, president, a, b)

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["activity_id"] == a.id
    assert data["related_activity_id"] == b.id
    a, b = await reload(db_session, a), await reload(db_session, b)
    assert a.group_id == b.group_id == data["group_id"]
    assert await group_count(db_session) == 1
    group = await db_session.get(ActivityGroup, data["group_id"])
    assert group.org_id == org.id
    assert group.created_by == president.user.id


async def test_grouped_source_attaches_ungrouped_selection(client, db_session, president, org):
    a, b, c = [await create_activity(db_session, org=org) for _ in range(3)]
    gid = (await link(client, president, a, b)).json()["group_id"]

    resp = await link(client, president, a, c)

    assert resp.status_code == 200
    assert resp.json()["group_id"] == gid
    assert (await reload(db_session, c)).group_id == gid
    assert await group_count(db_session) == 1


async def test_ungrouped_source_joins_selected_activitys_group(client, db_session, president, org):
    a, b, c = [await create_activity(db_session, org=org) for _ in range(3)]
    gid = (await link(client, president, a, b)).json()["group_id"]

    # c (ungrouped) links "from the other side" to b (grouped)
    resp = await link(client, president, c, b)

    assert resp.status_code == 200
    assert resp.json()["group_id"] == gid
    assert (await reload(db_session, c)).group_id == gid
    assert await group_count(db_session) == 1


async def test_repeated_link_is_noop(client, db_session, president, org):
    a, b = [await create_activity(db_session, org=org) for _ in range(2)]
    first = await link(client, president, a, b)
    second = await link(client, president, a, b)
    reverse = await link(client, president, b, a)

    assert first.status_code == second.status_code == reverse.status_code == 200
    assert first.json()["group_id"] == second.json()["group_id"] == reverse.json()["group_id"]
    assert await group_count(db_session) == 1


async def test_same_group_members_link_is_noop(client, db_session, president, org):
    a, b, c = [await create_activity(db_session, org=org) for _ in range(3)]
    await link(client, president, a, b)
    await link(client, president, b, c)

    resp = await link(client, president, a, c)

    assert resp.status_code == 200
    assert await group_count(db_session) == 1


async def test_self_link_rejected(client, db_session, president, org):
    a = await create_activity(db_session, org=org)

    resp = await link(client, president, a, a)

    assert resp.status_code == 400
    assert (await reload(db_session, a)).group_id is None
    assert await group_count(db_session) == 0


async def test_cross_org_link_rejected_without_partial_writes(
    client, db_session, admin, org, other_org
):
    """Even admins (authorized on both) can't link across organizations."""
    a = await create_activity(db_session, org=org)
    b = await create_activity(db_session, org=other_org)

    resp = await link(client, admin, a, b)

    assert resp.status_code == 400
    assert (await reload(db_session, a)).group_id is None
    assert (await reload(db_session, b)).group_id is None
    assert await group_count(db_session) == 0


async def test_different_groups_cannot_merge(client, db_session, president, org):
    a, b, c, d = [await create_activity(db_session, org=org) for _ in range(4)]
    gid1 = (await link(client, president, a, b)).json()["group_id"]
    gid2 = (await link(client, president, c, d)).json()["group_id"]

    resp = await link(client, president, a, c)

    assert resp.status_code == 409
    assert (await reload(db_session, a)).group_id == gid1
    assert (await reload(db_session, c)).group_id == gid2
    assert await group_count(db_session) == 2


async def test_missing_activity_ids_return_404(client, db_session, president, org):
    a = await create_activity(db_session, org=org)

    missing_target = await client.post(
        link_url(a.id), headers=president.headers, json={"related_activity_id": 999999}
    )
    missing_source = await client.post(
        link_url(999999), headers=president.headers, json={"related_activity_id": a.id}
    )
    missing_unlink = await client.delete(unlink_url(999999), headers=president.headers)
    missing_list = await client.get(link_url(999999), headers=president.headers)

    assert missing_target.status_code == 404
    assert missing_source.status_code == 404
    assert missing_unlink.status_code == 404
    assert missing_list.status_code == 404


async def test_link_does_not_change_publication_status(client, db_session, president, org):
    draft = await create_draft_activity(db_session, org=org)
    published = await create_activity(db_session, org=org)

    resp = await link(client, president, draft, published)

    assert resp.status_code == 200
    assert (await reload(db_session, draft)).status == ActivityStatus.DRAFT
    assert (await reload(db_session, draft)).published_at is None


# =============================================================================
# Related list
# =============================================================================

async def test_linked_activity_shows_all_siblings_not_just_link_origin(
    client, db_session, president, org
):
    a, b, c = [await create_activity(db_session, org=org) for _ in range(3)]
    await link(client, president, a, b)
    await link(client, president, b, c)

    resp = await client.get(link_url(a.id), headers=president.headers)

    assert resp.status_code == 200
    data = resp.json()
    assert data["activity_id"] == a.id
    assert data["total"] == 2
    assert {r["id"] for r in data["related_activities"]} == {b.id, c.id}
    assert a.id not in {r["id"] for r in data["related_activities"]}
    row = data["related_activities"][0]
    assert set(row) == {"id", "title", "status", "start_date", "end_date"}


async def test_standalone_activity_returns_empty_list(client, db_session, president, org):
    a = await create_activity(db_session, org=org)

    resp = await client.get(link_url(a.id), headers=president.headers)

    assert resp.status_code == 200
    assert resp.json() == {
        "activity_id": a.id,
        "group_id": None,
        "total": 0,
        "related_activities": [],
    }


async def test_related_list_includes_drafts_for_managers(client, db_session, president, org):
    a = await create_activity(db_session, org=org)
    d = await create_draft_activity(db_session, org=org, title="Hidden draft")
    await link(client, president, a, d)

    resp = await client.get(link_url(a.id), headers=president.headers)

    assert [r["status"] for r in resp.json()["related_activities"]] == ["DRAFT"]


async def test_related_sorted_by_start_date_nulls_last_then_id_with_pagination(
    client, db_session, president, org
):
    now = datetime.now(timezone.utc)
    source = await create_activity(db_session, org=org)
    late = await create_activity(db_session, org=org, start_date=now + timedelta(days=30))
    early = await create_activity(db_session, org=org, start_date=now + timedelta(days=20))
    tie_a = await create_activity(db_session, org=org, start_date=now + timedelta(days=25))
    tie_b = await create_activity(db_session, org=org, start_date=tie_a.start_date)
    undated_1 = await create_activity(db_session, org=org)
    undated_2 = await create_activity(db_session, org=org)
    for a in (undated_1, undated_2):
        a.start_date = None
        a.end_date = None
        db_session.add(a)
    await db_session.flush()
    for other in (late, early, tie_b, tie_a, undated_2, undated_1):
        await link(client, president, source, other)

    expected = [early.id, tie_a.id, tie_b.id, late.id, undated_1.id, undated_2.id]

    full = await client.get(link_url(source.id), headers=president.headers)
    assert [r["id"] for r in full.json()["related_activities"]] == expected

    page1 = await client.get(link_url(source.id) + "?skip=0&limit=4", headers=president.headers)
    page2 = await client.get(link_url(source.id) + "?skip=4&limit=4", headers=president.headers)
    assert page1.json()["total"] == page2.json()["total"] == 6
    assert [r["id"] for r in page1.json()["related_activities"]] == expected[:4]
    assert [r["id"] for r in page2.json()["related_activities"]] == expected[4:]
    assert page2.json()["related_activities"][0]["start_date"] is None


async def test_pagination_bounds_validated(client, db_session, president, org):
    a = await create_activity(db_session, org=org)

    too_big = await client.get(link_url(a.id) + "?limit=101", headers=president.headers)
    negative = await client.get(link_url(a.id) + "?skip=-1", headers=president.headers)

    assert too_big.status_code == 422
    assert negative.status_code == 422


# =============================================================================
# Link candidates
# =============================================================================

async def test_candidates_scoped_to_org_and_exclude_source_and_members(
    client, db_session, president, org, other_org
):
    source = await create_activity(db_session, org=org, title="Source")
    member = await create_activity(db_session, org=org, title="Member")
    free = await create_activity(db_session, org=org, title="Free")
    draft = await create_draft_activity(db_session, org=org, title="Draft free")
    await create_activity(db_session, org=other_org, title="Foreign")
    await link(client, president, source, member)

    resp = await client.get(candidates_url(source.id), headers=president.headers)

    assert resp.status_code == 200
    ids = {c["id"] for c in resp.json()["candidates"]}
    assert ids == {free.id, draft.id}
    assert resp.json()["group_id"] is not None


async def test_grouped_source_excludes_candidates_in_other_groups(
    client, db_session, president, org
):
    a, b, c, d, free = [await create_activity(db_session, org=org) for _ in range(5)]
    await link(client, president, a, b)
    await link(client, president, c, d)

    resp = await client.get(candidates_url(a.id), headers=president.headers)

    assert {x["id"] for x in resp.json()["candidates"]} == {free.id}


async def test_ungrouped_source_sees_grouped_candidates_with_group_id(
    client, db_session, president, org
):
    source, b, c = [await create_activity(db_session, org=org) for _ in range(3)]
    gid = (await link(client, president, b, c)).json()["group_id"]

    resp = await client.get(candidates_url(source.id), headers=president.headers)

    data = resp.json()
    assert data["group_id"] is None
    assert data["total"] == 2
    assert {x["group_id"] for x in data["candidates"]} == {gid}


async def test_candidate_title_search_is_case_insensitive_and_escapes_wildcards(
    client, db_session, president, org
):
    source = await create_activity(db_session, org=org, title="Source")
    robot = await create_activity(db_session, org=org, title="Robotics Audience")
    await create_activity(db_session, org=org, title="Chess")
    pct = await create_activity(db_session, org=org, title="100% fun")

    hit = await client.get(candidates_url(source.id) + "?q=robotics", headers=president.headers)
    wildcard = await client.get(candidates_url(source.id) + "?q=%25", headers=president.headers)
    underscore = await client.get(candidates_url(source.id) + "?q=_", headers=president.headers)

    assert [c["id"] for c in hit.json()["candidates"]] == [robot.id]
    assert [c["id"] for c in wildcard.json()["candidates"]] == [pct.id]
    assert underscore.json()["total"] == 0


async def test_candidates_pagination_and_null_dates_last(client, db_session, president, org):
    now = datetime.now(timezone.utc)
    source = await create_activity(db_session, org=org)
    dated = await create_activity(db_session, org=org, start_date=now + timedelta(days=3))
    undated = await create_activity(db_session, org=org)
    undated.start_date = None
    db_session.add(undated)
    await db_session.flush()

    page1 = await client.get(candidates_url(source.id) + "?limit=1", headers=president.headers)
    page2 = await client.get(candidates_url(source.id) + "?skip=1&limit=1", headers=president.headers)

    assert page1.json()["total"] == 2
    assert [c["id"] for c in page1.json()["candidates"]] == [dated.id]
    assert [c["id"] for c in page2.json()["candidates"]] == [undated.id]


# =============================================================================
# Unlink
# =============================================================================

async def test_unlink_removes_only_selected_membership(client, db_session, president, org):
    a, b, c = [await create_activity(db_session, org=org) for _ in range(3)]
    gid = (await link(client, president, a, b)).json()["group_id"]
    await link(client, president, a, c)

    resp = await client.delete(unlink_url(b.id), headers=president.headers)

    assert resp.status_code == 204
    assert (await reload(db_session, b)).group_id is None
    assert (await reload(db_session, a)).group_id == gid
    assert (await reload(db_session, c)).group_id == gid
    related = await client.get(link_url(a.id), headers=president.headers)
    assert [r["id"] for r in related.json()["related_activities"]] == [c.id]


async def test_repeated_unlink_succeeds(client, db_session, president, org):
    a, b = [await create_activity(db_session, org=org) for _ in range(2)]
    await link(client, president, a, b)

    first = await client.delete(unlink_url(a.id), headers=president.headers)
    second = await client.delete(unlink_url(a.id), headers=president.headers)
    standalone = await client.delete(unlink_url(
        (await create_activity(db_session, org=org)).id), headers=president.headers)

    assert first.status_code == second.status_code == standalone.status_code == 204


async def test_singleton_and_empty_groups_are_retained_without_errors(
    client, db_session, president, org
):
    a, b = [await create_activity(db_session, org=org) for _ in range(2)]
    gid = (await link(client, president, a, b)).json()["group_id"]
    await client.delete(unlink_url(a.id), headers=president.headers)

    # b is now a singleton member of the retained group
    singleton = await client.get(link_url(b.id), headers=president.headers)
    assert singleton.status_code == 200
    assert singleton.json() == {
        "activity_id": b.id, "group_id": gid, "total": 0, "related_activities": [],
    }

    await client.delete(unlink_url(b.id), headers=president.headers)
    assert await group_count(db_session) == 1  # empty group retained
    assert (await client.get(link_url(b.id), headers=president.headers)).status_code == 200


async def test_relink_after_unlink_reuses_no_stale_membership(client, db_session, president, org):
    a, b = [await create_activity(db_session, org=org) for _ in range(2)]
    await link(client, president, a, b)
    await client.delete(unlink_url(a.id), headers=president.headers)
    await client.delete(unlink_url(b.id), headers=president.headers)

    resp = await link(client, president, a, b)

    assert resp.status_code == 200
    assert await group_count(db_session) == 2  # old empty group retained + new one


# =============================================================================
# Concurrency invariants (service level)
# =============================================================================
#
# The test DB is a single shared in-memory SQLite connection, so truly parallel
# transactions can't be simulated here. These tests instead verify the service
# discipline that makes concurrent calls safe: state is re-read under lock and
# not taken from stale ORM objects loaded by permission dependencies.

async def test_link_uses_fresh_state_not_stale_orm_values(db_session, org):
    a, b, c = [await create_activity(db_session, org=org) for _ in range(3)]
    first = await RelatedActivityService.link_activities(db_session, a.id, b.id)

    # Simulate a stale in-session `c`/`a` snapshot: someone else grouped c in the meantime.
    stale_a = await db_session.get(Activity, a.id)
    await db_session.exec(  # type: ignore[call-overload]
        text("UPDATE activities SET group_id = NULL WHERE id = :id").bindparams(id=a.id)
    )
    # stale_a still says group_id == first.group_id in memory; the service must re-read.
    assert stale_a.group_id == first.group_id

    second = await RelatedActivityService.link_activities(db_session, a.id, c.id)

    assert second.group_id != first.group_id  # a was ungrouped in the DB -> new group
    assert (await reload(db_session, a)).group_id == second.group_id
    assert (await reload(db_session, c)).group_id == second.group_id


async def test_conflict_detected_from_current_state(db_session, org):
    a, b, c, d = [await create_activity(db_session, org=org) for _ in range(4)]
    await RelatedActivityService.link_activities(db_session, a.id, b.id)
    await RelatedActivityService.link_activities(db_session, c.id, d.id)

    try:
        await RelatedActivityService.link_activities(db_session, d.id, a.id)
    except ConflictError:
        pass
    else:
        raise AssertionError("expected ConflictError")

    assert (await reload(db_session, a)).group_id != (await reload(db_session, d)).group_id
