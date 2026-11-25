"""Live Campusly answers for the personal assistant."""

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User
from app.services.personal_assistant import ScopedIntent

MAX_ORGANIZATIONS = 20


async def resolve(session: AsyncSession, actor_id: int, org_id: int, intent: ScopedIntent) -> dict:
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
