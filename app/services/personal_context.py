"""Live Campusly answers for the personal assistant."""

from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy import case, exists, func
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.activity import Activity
from app.models.activity_session import ActivitySession
from app.models.enums import ActivityStatus, ActivityType, SessionStatus
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User
from app.services.activity_service import ActivityService
from app.services.personal_assistant import ScopedIntent

MAX_ORGANIZATIONS = 20


async def resolve(session: AsyncSession, actor_id: int, org_id: int, intent: ScopedIntent) -> dict:
    if intent.intent == "activity_draft":
        if intent.draft is None:
            raise HTTPException(502, "The assistant did not return a usable draft")
        return {"reply": "Review and edit the activity draft.", "draft": intent.draft.model_dump()}
    if intent.intent in {"activity_details", "activity_statistics", "notice_draft", "message_draft"}:
        activity, message = await find_activity(session, org_id, intent.activity)
        if activity is None:
            return {"reply": message}
        if intent.intent == "message_draft":
            return message_draft(activity, intent.message)
        if intent.intent == "notice_draft":
            return await notice_draft(session, activity)
        if intent.intent == "activity_statistics":
            return await activity_statistics(session, activity)
        return await activity_details(session, activity, upcoming_only=not intent.activity)
    return await managed_organizations(session, actor_id, org_id)


async def managed_organizations(session: AsyncSession, actor_id: int, org_id: int) -> dict:
    stmt = (
        select(Organization.id, Organization.name)
        .join(OrganizationRole, OrganizationRole.org_id == Organization.id)
        .join(Student, Student.id == OrganizationRole.student_id)
        .join(User, User.id == Student.user_id)
        .where(OrganizationRole.active_presidency(actor_id, Organization.id),
               User.is_active.is_(True), Organization.is_active.is_(True))
        .distinct()
        .order_by(Organization.name, Organization.id)
        .limit(MAX_ORGANIZATIONS + 1)
    )
    rows = (await session.exec(stmt)).all()
    if not rows:
        return {"reply": "You do not currently manage any organizations."}
    text = "You currently manage these organizations as president."
    if len(rows) > MAX_ORGANIZATIONS:
        text = f"Showing the first {MAX_ORGANIZATIONS} organizations you manage as president."
    return {
        "reply": text,
        "sources": [{"kind": "organization", "id": identifier, "label": name,
                     "current": identifier == org_id} for identifier, name in rows[:MAX_ORGANIZATIONS]],
    }


async def find_activity(session: AsyncSession, org_id: int, title: str) -> tuple[Activity | None, str]:
    query = select(Activity).where(Activity.org_id == org_id)
    if title:
        matches = (await session.exec(
            query.where(func.lower(Activity.title) == func.lower(title)).limit(2)
        )).all()
        if len(matches) > 1:
            return None, "Several activities have that title. Check the activity list to identify the right one."
        if matches:
            return matches[0], ""
        return None, "I could not find that activity in this workspace. Check the title or switch organizations."

    now = datetime.now(timezone.utc)
    future_start = (
        select(func.min(ActivitySession.start_time))
        .where(ActivitySession.activity_id == Activity.id, ActivitySession.start_time >= now,
               ActivitySession.status == SessionStatus.SCHEDULED)
        .correlate(Activity).scalar_subquery()
    )
    has_sessions = exists().where(ActivitySession.activity_id == Activity.id).correlate(Activity)
    scheduled_start = case((has_sessions, future_start), else_=Activity.start_date)
    activity = (await session.exec(
        query.where(Activity.type == ActivityType.WORKSHOP,
                    Activity.status.in_((ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE)),
                    scheduled_start >= now)
        .order_by(scheduled_start, Activity.id).limit(1)
    )).first()
    return activity, "There is no upcoming workshop with a scheduled start in this workspace."


def activity_source(activity: Activity) -> dict:
    return {"kind": "activity", "id": activity.id, "label": activity.title}


def utc_time(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


async def activity_details(session: AsyncSession, activity: Activity, *, upcoming_only: bool) -> dict:
    sessions = (await session.exec(activity_sessions(activity.id, upcoming_only=upcoming_only).limit(6))).all()
    lines = [f"Status: {activity.status.value.title()}."]
    if sessions:
        for item in sessions[:5]:
            lines.append(
                f"Session {item.session_number} · {item.status.value.title()}\n"
                f"{utc_time(item.start_time)} to {utc_time(item.end_time)}\n"
                f"Venue: {item.location or 'not recorded'}."
            )
        if len(sessions) > 5:
            lines.append("Open the source to see the full schedule.")
    else:
        lines.append(f"Starts: {utc_time(activity.start_date)}." if activity.start_date else "Start time is not recorded.")
        if activity.end_date:
            lines.append(f"Ends: {utc_time(activity.end_date)}.")
        lines.append("No session or venue is recorded.")
    return {"reply": "\n\n".join(lines), "sources": [activity_source(activity)]}


async def activity_statistics(session: AsyncSession, activity: Activity) -> dict:
    people, waiting, confirmed_teams = await ActivityService.registration_summary(session, activity)
    lines = [f"Registered people: {people}"]
    if confirmed_teams is None:
        lines.extend((f"People on the waitlist: {waiting}", f"Capacity: {activity.max_participants or 'Unlimited'}"))
    else:
        lines.extend((f"Confirmed teams: {confirmed_teams}", f"Teams on the waitlist: {waiting}",
                      f"Team capacity: {activity.max_teams or 'Unlimited'}"))
    return {"reply": "\n".join(lines), "sources": [activity_source(activity)]}


def activity_sessions(activity_id: int, *, upcoming_only: bool):
    query = select(ActivitySession).where(ActivitySession.activity_id == activity_id)
    if upcoming_only:
        query = query.where(ActivitySession.start_time >= datetime.now(timezone.utc),
                            ActivitySession.status == SessionStatus.SCHEDULED)
    return query.order_by(ActivitySession.start_time, ActivitySession.id)


async def notice_draft(session: AsyncSession, activity: Activity) -> dict:
    source = activity_source(activity)
    if activity.status not in (ActivityStatus.PUBLISHED, ActivityStatus.ACTIVE):
        return {"reply": "This activity has no published upcoming session for a venue notice.", "sources": [source]}
    next_session = (await session.exec(activity_sessions(activity.id, upcoming_only=True).limit(1))).first()
    if next_session is None or not (next_session.location or "").strip():
        return {"reply": "A future session with a recorded venue is needed before I can draft this notice.",
                "sources": [source]}
    body = (f"{activity.title}\n"
            f"The next session is scheduled for {utc_time(next_session.start_time)} "
            f"at {next_session.location.strip()}. Please use this venue for the session.")
    return {"reply": "Review the notice against the activity record.",
            "sources": [source],
            "draft": {"kind": "notice", "activity_id": activity.id, "activity_title": activity.title, "body": body}}


def message_draft(activity: Activity, body: str) -> dict:
    if body.split(maxsplit=1)[:1] == ["/private"]:
        return {"reply": "Use the private inquiry composer in the activity discussion for private messages."}
    return {"reply": "Review the group message before sending.",
            "sources": [activity_source(activity)],
            "draft": {"kind": "message", "activity_id": activity.id, "activity_title": activity.title, "body": body}}
