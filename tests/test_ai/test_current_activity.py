"""CurrentActivityService: time-based resolution, status is never consulted."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.exceptions import ValidationError
from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.enums import ActivityStatus
from app.services.current_activity_service import CurrentActivityService
from tests.factories import create_activity


async def _session(
    db: AsyncSession,
    activity,
    *,
    start: datetime,
    end: datetime,
    number: int = 1,
) -> ActivitySession:
    row = ActivitySession(
        activity_id=activity.id,
        session_number=number,
        session_date=start.date(),
        start_time=start,
        end_time=end,
    )
    db.add(row)
    await db.flush()
    return row


async def test_current_activity_picks_latest_start_and_ignores_status(
    db_session, president_env
):
    """A currently happening DRAFT with a later start wins over a PUBLISHED one."""
    now = datetime.now(timezone.utc)
    org = president_env.org

    older = await create_activity(
        db_session,
        org=org,
        created_by=president_env.ctx.user_id,
        status=ActivityStatus.PUBLISHED,
        start_date=now - timedelta(hours=2),
        end_date=now + timedelta(hours=2),
        title="Older published event",
    )
    latest_draft = await create_activity(
        db_session,
        org=org,
        created_by=president_env.ctx.user_id,
        status=ActivityStatus.DRAFT,
        start_date=now - timedelta(minutes=30),
        end_date=now + timedelta(hours=1),
        title="Currently happening draft",
    )
    await _session(
        db_session,
        latest_draft,
        start=now - timedelta(minutes=30),
        end=now + timedelta(hours=1),
    )

    activity, session = await CurrentActivityService.resolve_for_org(
        db_session, org_id=org.id, now=now
    )

    assert activity is not None and activity.id == latest_draft.id
    assert activity.status == ActivityStatus.DRAFT  # status was not used
    assert older.status == ActivityStatus.PUBLISHED
    assert session is not None


async def test_most_upcoming_activity_is_smallest_future_start(db_session, president_env):
    now = datetime.now(timezone.utc)
    org = president_env.org

    past = await create_activity(
        db_session, org=org,
        start_date=now - timedelta(days=3),
        end_date=now - timedelta(days=2),
    )
    later = await create_activity(
        db_session, org=org,
        start_date=now + timedelta(days=2),
        end_date=now + timedelta(days=2, hours=2),
    )
    soon = await create_activity(
        db_session, org=org,
        start_date=now + timedelta(days=1),
        end_date=now + timedelta(days=1, hours=2),
    )

    activity, session = await CurrentActivityService.resolve_for_org(
        db_session, org_id=org.id, now=now
    )

    assert activity is not None and activity.id == soon.id
    assert session is None  # no sessions were created
    assert past.id != activity.id and later.id != activity.id


async def test_no_candidate_when_all_starts_are_in_the_past(db_session, president_env):
    now = datetime.now(timezone.utc)
    await create_activity(
        db_session,
        org=president_env.org,
        start_date=now - timedelta(days=5),
        end_date=now - timedelta(days=4),
    )
    # A draft with no dates is naturally excluded too (factory fills in
    # defaults when passed None, so create this one directly).
    db_session.add(
        Activity(
            org_id=president_env.org.id,
            created_by=president_env.ctx.user_id,
            title="Dateless draft",
            type="GENERAL",
            status=ActivityStatus.DRAFT,
            start_date=None,
            end_date=None,
        )
    )
    await db_session.flush()

    result = await CurrentActivityService.resolve_for_org(
        db_session, org_id=president_env.org.id, now=now
    )
    assert result == (None, None)


async def test_ambiguous_tie_requires_explicit_activity_id(db_session, president_env):
    now = datetime.now(timezone.utc)
    start = now + timedelta(days=1)
    first = await create_activity(
        db_session, org=president_env.org, start_date=start,
        end_date=start + timedelta(hours=2),
    )
    await create_activity(
        db_session, org=president_env.org, start_date=start,
        end_date=start + timedelta(hours=2),
    )

    with pytest.raises(ValidationError, match="specify activity_id"):
        await CurrentActivityService.resolve_for_org(
            db_session, org_id=president_env.org.id, now=now
        )

    # Explicit override resolves the ambiguity.
    activity, _ = await CurrentActivityService.resolve_for_org(
        db_session, org_id=president_env.org.id, now=now, activity_id=first.id
    )
    assert activity is not None and activity.id == first.id


async def test_explicit_activity_from_another_org_is_rejected(
    db_session, president_env
):
    from tests.factories import create_organization

    other_org = await create_organization(db_session)
    activity = await create_activity(db_session, org=other_org)

    with pytest.raises(ValidationError, match="not found in organization"):
        await CurrentActivityService.resolve_for_org(
            db_session,
            org_id=president_env.org.id,
            activity_id=activity.id,
        )


async def test_session_resolution_prefers_running_then_upcoming(
    db_session, president_env
):
    now = datetime.now(timezone.utc)
    activity = await create_activity(
        db_session,
        org=president_env.org,
        start_date=now - timedelta(hours=1),
        end_date=now + timedelta(hours=3),
    )
    await _session(
        db_session, activity, number=1,
        start=now - timedelta(days=1), end=now - timedelta(hours=2),
    )
    upcoming = await _session(
        db_session, activity, number=2,
        start=now + timedelta(hours=1), end=now + timedelta(hours=2),
    )
    running = await _session(
        db_session, activity, number=3,
        start=now - timedelta(minutes=30), end=now + timedelta(minutes=30),
    )

    _, chosen = await CurrentActivityService.resolve_for_org(
        db_session, org_id=president_env.org.id, now=now
    )
    assert chosen is not None and chosen.id == running.id
    assert chosen.id != upcoming.id
