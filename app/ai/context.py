"""Single request context shared by every AI tool in a request.

Authenticated identity and organization scope are verified by existing FastAPI
dependencies and travel in this one frozen object. Tools never trust IDs that
come from the model.
"""

from dataclasses import dataclass, field
from typing import Annotated
from uuid import uuid4

from fastapi import Depends
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import get_current_user, require_president_of_org
from app.api.dependencies.core import get_session
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User


@dataclass(frozen=True)
class AIRequestContext:
    """Verified ambient input for one AI chat request."""

    user_id: str  # User.id is a UUID string, matches Activity.created_by
    active_org_id: int  # verified server-side; never taken from model arguments
    roles: frozenset[str]  # roles verified for active_org_id only
    session: AsyncSession  # one unit of work shared by every tool in the request
    request_id: str = field(default_factory=lambda: uuid4().hex)

    @classmethod
    async def from_request(
        cls,
        org_id: int,  # ?org_id=... on POST /ai/chat; the only org id we trust
        user: Annotated[User, Depends(get_current_user)],
        president: Annotated[
            tuple[Student, OrganizationRole, Organization],
            Depends(require_president_of_org),
        ],
        session: Annotated[AsyncSession, Depends(get_session)],
    ) -> "AIRequestContext":
        """Build a context from existing, already-verified DI dependencies."""
        _student, role, org = president
        return cls(
            user_id=user.id,
            active_org_id=org.id,
            roles=frozenset({role.role.value}),
            session=session,
        )
