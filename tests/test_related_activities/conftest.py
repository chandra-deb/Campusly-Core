"""
Related-activities test fixtures.

Actors (all in `org` unless noted):
- president      -> active president of `org`
- other_president-> active president of `other_org`
- admin          -> admin override
- reviewer       -> plain student whose email is added to an activity's reviewer_emails
- volunteer_member -> non-president org member
- plain_student  -> ordinary student
- inactive president -> president role with is_active=False
"""
import pytest_asyncio
from dataclasses import dataclass

from app.core.security import create_access_token
from app.models.organization_role import OrganizationRole
from app.models.enums import OrgRole
from tests.factories import (
    assign_president,
    create_admin,
    create_organization,
    create_student,
)


@dataclass
class Actor:
    user: object
    token: str

    @property
    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"}


def _student_actor(student) -> Actor:
    token = create_access_token({"sub": student.user.id, "student_id": student.id})
    return Actor(user=student.user, token=token)


@pytest_asyncio.fixture
async def org(db_session):
    return await create_organization(db_session)


@pytest_asyncio.fixture
async def other_org(db_session):
    return await create_organization(db_session)


@pytest_asyncio.fixture
async def president(db_session, org) -> Actor:
    student = await create_student(db_session, name="President")
    await assign_president(db_session, student=student, organization=org)
    return _student_actor(student)


@pytest_asyncio.fixture
async def other_president(db_session, other_org) -> Actor:
    student = await create_student(db_session, name="Other President")
    await assign_president(db_session, student=student, organization=other_org)
    return _student_actor(student)


@pytest_asyncio.fixture
async def inactive_president(db_session, org) -> Actor:
    student = await create_student(db_session, name="Former President")
    role = await assign_president(db_session, student=student, organization=org)
    role.is_active = False
    db_session.add(role)
    await db_session.flush()
    return _student_actor(student)


@pytest_asyncio.fixture
async def volunteer_member(db_session, org) -> Actor:
    """A non-president org member (e.g. a plain member role)."""
    student = await create_student(db_session, name="Member")
    db_session.add(
        OrganizationRole(
            student_id=student.id,
            org_id=org.id,
            role=OrgRole.MEMBER,
            is_active=True,
        )
    )
    await db_session.flush()
    return _student_actor(student)


@pytest_asyncio.fixture
async def plain_student(db_session) -> Actor:
    student = await create_student(db_session, name="Plain Student")
    return _student_actor(student)


@pytest_asyncio.fixture
async def reviewer(db_session) -> Actor:
    student = await create_student(db_session, name="Reviewer", email="reviewer@test.com")
    return _student_actor(student)


@pytest_asyncio.fixture
async def admin(db_session) -> Actor:
    user = await create_admin(db_session)
    return Actor(user=user, token=create_access_token({"sub": user.id}))
