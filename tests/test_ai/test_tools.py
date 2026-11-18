"""Phase 1 tools run end-to-end through registry.execute() with a real DB."""

from datetime import datetime, timedelta, timezone

from app.ai.tools import registry
from app.models.activity import Activity
from app.models.attendance_window import AttendanceWindow
from app.models.enums import ActivityStatus, ActivityType
from tests.factories import create_activity, create_organization


async def _activity_with_session(db_session, org, user_id, *, start=None, end=None):
    now = datetime.now(timezone.utc)
    activity = await create_activity(
        db_session,
        org=org,
        created_by=user_id,
        start_date=start or now - timedelta(hours=1),
        end_date=end or now + timedelta(hours=3),
    )
    from tests.test_ai.test_current_activity import _session

    session = await _session(
        db_session,
        activity,
        start=start or now - timedelta(minutes=30),
        end=end or now + timedelta(hours=2),
    )
    return activity, session


async def test_list_activities_is_scoped_to_context_org(db_session, president_env):
    mine = await create_activity(db_session, org=president_env.org)
    other_org = await create_organization(db_session)
    await create_activity(db_session, org=other_org, title="Not ours")

    result = await registry.execute("list_activities", {}, president_env.ctx)

    assert result.error is None
    ids = [row["id"] for row in result.data["activities"]]
    assert mine.id in ids
    assert len(ids) == 1
    # JSON-safe output: no raw SQLModel objects.
    assert isinstance(result.data["activities"][0]["start_date"], str)


async def test_create_activity_draft_uses_context_identity(db_session, president_env):
    result = await registry.execute(
        "create_activity_draft",
        {
            "title": "AI generated workshop",
            "type": "WORKSHOP",
            "description": "Drafted by the assistant",
        },
        president_env.ctx,
    )

    assert result.error is None, result.error
    assert result.data["status"] == "DRAFT"
    assert result.data["org_id"] == president_env.org.id
    assert result.data["created_by"] == president_env.ctx.user_id

    stored = await db_session.get(Activity, result.data["id"])
    assert stored is not None
    assert stored.status == ActivityStatus.DRAFT
    assert stored.type == ActivityType.WORKSHOP


async def test_create_activity_draft_rejects_invalid_payload(db_session, president_env):
    result = await registry.execute(
        "create_activity_draft",
        {"title": "AB", "type": "NOT_A_TYPE"},
        president_env.ctx,
    )
    assert result.expected is True
    assert "Invalid" in result.error


async def test_create_attendance_window_resolves_current_activity_and_session(
    db_session, president_env
):
    activity, session = await _activity_with_session(
        db_session, president_env.org, president_env.ctx.user_id
    )

    result = await registry.execute(
        "create_attendance_window",
        {"is_live": True, "duration_minutes": 10},
        president_env.ctx,
    )

    assert result.error is None, result.error
    assert result.data["session_id"] == session.id
    window = await db_session.get(AttendanceWindow, result.data["id"])
    assert window is not None
    assert window.session_id == session.id

    # A second overlapping live window is a ConflictError translated to data.
    second = await registry.execute(
        "create_attendance_window",
        {"is_live": True, "duration_minutes": 10},
        president_env.ctx,
    )
    assert second.expected is True
    assert "overlaps" in second.error


async def test_create_attendance_window_explicit_activity_and_guardrail(
    db_session, president_env
):
    now = datetime.now(timezone.utc)
    activity, session = await _activity_with_session(
        db_session,
        president_env.org,
        president_env.ctx.user_id,
        start=now + timedelta(hours=2),
        end=now + timedelta(hours=4),
    )

    # Scheduled window closing after session end -> service ValidationError.
    result = await registry.execute(
        "create_attendance_window",
        {
            "activity_id": activity.id,
            "opens_at": (session.end_time + timedelta(minutes=1)).isoformat(),
            "closes_at": (session.end_time + timedelta(minutes=20)).isoformat(),
        },
        president_env.ctx,
    )
    assert result.expected is True
    assert result.error is not None
    assert "Internal tool error" != result.error


async def test_read_only_tools(db_session, president_env):
    activity, session = await _activity_with_session(
        db_session, president_env.org, president_env.ctx.user_id
    )

    current = await registry.execute("get_current_activity", {}, president_env.ctx)
    assert current.error is None
    assert current.data["activity"]["id"] == activity.id
    assert current.data["session"]["id"] == session.id

    one = await registry.execute(
        "get_activity", {"activity_id": activity.id}, president_env.ctx
    )
    assert one.error is None
    assert one.data["id"] == activity.id

    other_org = await create_organization(db_session)
    foreign = await create_activity(db_session, org=other_org)
    denied = await registry.execute(
        "get_activity", {"activity_id": foreign.id}, president_env.ctx
    )
    assert denied.expected is True
    assert "not found in this organization" in denied.error
