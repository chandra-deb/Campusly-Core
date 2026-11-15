"""Read-only writing attendance adapter: any valid check, not session completion."""
from sqlalchemy import exists
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.attendance_check import AttendanceCheck
from app.models.attendance_window import AttendanceWindow
from app.models.writing import PostActivity
from app.schemas.writing.common import ActivitySummary, EligibleActivity, Page
from app.services.writing.policy import (
    WRITING_READABLE_ACTIVITY_STATUSES, decode_cursor, encode_cursor, writing_error,
)


READABLE_STATUSES = WRITING_READABLE_ACTIVITY_STATUSES


def activity_readable_predicate():
    return Activity.status.in_(READABLE_STATUSES)


def _evidence_query(student_id: int, *, include_activity: bool = False):
    query = (select(AttendanceCheck.id, ActivitySession.activity_id) if include_activity
             else select(AttendanceCheck.id))
    return (query
            .join(AttendanceWindow, AttendanceWindow.id == AttendanceCheck.window_id)
            .join(ActivitySession, ActivitySession.id == AttendanceWindow.session_id)
            .where(AttendanceCheck.student_id == student_id,
                   AttendanceCheck.is_valid.is_(True)))


async def require_readable_activity(session: AsyncSession, activity_id: int) -> None:
    found = (await session.exec(select(Activity.id).where(
        Activity.id == activity_id, activity_readable_predicate()))).first()
    if found is None:
        raise writing_error("RESOURCE_NOT_FOUND", "Resource not found.")


async def list_eligible_activities(
    session: AsyncSession, student_id: int, *, limit: int = 20, cursor: str | None = None,
) -> Page[EligibleActivity]:
    query = select(Activity.id, Activity.title).where(
        activity_readable_predicate(),
        exists(_evidence_query(student_id).where(ActivitySession.activity_id == Activity.id)),
    )
    if cursor is not None:
        key = decode_cursor(cursor, kind="activities")
        query = query.where(Activity.id < key["activity_id"])
    rows = (await session.exec(query.order_by(Activity.id.desc()).limit(limit + 1))).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    return Page[EligibleActivity](
        items=[EligibleActivity(activity_id=row[0], title=row[1]) for row in rows],
        has_more=has_more,
        next_cursor=encode_cursor({"activity_id": rows[-1][0]}, kind="activities") if has_more else None,
    )


async def validate_eligible_activities(
    session: AsyncSession, student_id: int, activity_ids: list[int], *, for_publication: bool = False,
) -> None:
    """Caller holds the post lock. Publication holds shared locks until commit.

    Acquire activity locks in ID order, then evidence locks in check-ID order.
    No attendance row is written, and closed/incomplete windows still qualify.
    """
    if not activity_ids:
        return
    activities_query = select(Activity).where(Activity.id.in_(activity_ids)).order_by(Activity.id)
    if for_publication:
        activities_query = activities_query.with_for_update(read=True, of=Activity)
    activities = (await session.exec(activities_query.execution_options(populate_existing=True))).all()
    readable = {row.id for row in activities if row.status in READABLE_STATUSES}
    evidence_query = (_evidence_query(student_id, include_activity=True)
                      .where(ActivitySession.activity_id.in_(activity_ids))
                      .order_by(AttendanceCheck.id))
    if for_publication:
        evidence_query = evidence_query.with_for_update(read=True, of=AttendanceCheck)
    evidence = (await session.exec(evidence_query)).all()
    eligible = readable & {row[1] for row in evidence}
    failing = [activity_id for activity_id in activity_ids if activity_id not in eligible]
    if failing:
        raise writing_error("ACTIVITY_NOT_ELIGIBLE" if for_publication else "INVALID_ACTIVITY_LINKS",
                            "Activity is not eligible for a reflection.", activity_ids=failing)


async def project_post_activities(
    session: AsyncSession, post_ids: list[int],
) -> dict[int, list[ActivitySummary]]:
    """Batch projection; unreadable metadata/IDs never escape via stale links."""
    projections = {post_id: [] for post_id in post_ids}
    if not post_ids:
        return projections
    rows = (await session.exec(
        select(PostActivity.post_id, Activity.id, Activity.title, Activity.status)
        .join(Activity, Activity.id == PostActivity.activity_id)
        .where(PostActivity.post_id.in_(post_ids))
        .order_by(PostActivity.post_id, Activity.id)
    )).all()
    for post_id, activity_id, title, status in rows:
        projections[post_id].append(
            ActivitySummary(activity_id=activity_id, title=title, unavailable=False)
            if status in READABLE_STATUSES else ActivitySummary.unavailable_activity())
    return projections
