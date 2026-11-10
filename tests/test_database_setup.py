"""Regressions for isolation across commits, rollbacks, and internal sessions."""
import pytest_asyncio
from sqlmodel import func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.user import User
from app.services.block_service import _session_scope
from tests.factories import create_user


@pytest_asyncio.fixture
async def verify_cleanup(test_engine):
    # Requested BEFORE db_session, so this assertion runs AFTER its teardown.
    yield
    async with AsyncSession(test_engine) as session:
        assert (await session.exec(select(func.count(User.id)))).one() == 0


async def test_internal_sessions_and_commits_remain_isolated(verify_cleanup, db_session):
    user = await create_user(db_session)
    user_id = user.id
    await db_session.commit()

    # This service imported the maker before fixture setup. Its own session
    # must see test data and its commit must remain inside the outer transaction.
    async with _session_scope(None) as internal_session:
        internal_user = await internal_session.get(User, user_id)
        assert internal_user is not None
        internal_user.name = "Committed by an internal session"
        await internal_session.commit()

    await db_session.refresh(user)
    assert user.name == "Committed by an internal session"
    rolled_back_user = await create_user(db_session)
    rolled_back_id = rolled_back_user.id
    await db_session.rollback()

    assert await db_session.get(User, rolled_back_id) is None
    assert await db_session.get(User, user_id) is not None
    # verify_cleanup checks that even these committed rows vanish after teardown.
