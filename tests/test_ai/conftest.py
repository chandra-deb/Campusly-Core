"""Shared fixtures for AI layer tests."""

from types import SimpleNamespace

import pytest_asyncio

from app.ai.context import AIRequestContext
from app.core.security import create_access_token
from tests.factories import assign_president, create_organization, create_student


@pytest_asyncio.fixture
async def president_env(db_session):
    """A verified president, their org, a request context and a JWT token."""
    student = await create_student(db_session, student_id="AI-PRESIDENT-001")
    org = await create_organization(db_session)
    await assign_president(db_session, student=student, organization=org)

    ctx = AIRequestContext(
        user_id=student.user_id,
        active_org_id=org.id,
        roles=frozenset({"PRESIDENT"}),
        session=db_session,
    )
    token = create_access_token({"sub": student.user_id, "student_id": student.id})
    return SimpleNamespace(student=student, org=org, ctx=ctx, token=token)
