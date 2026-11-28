import asyncio
from unittest.mock import AsyncMock

import fakeredis.aioredis
import pytest

from app.core.security import create_refresh_token, verify_token, create_tokens_for_user
from app.exceptions import AuthenticationError
from app.models.enums import UserType
from app.services.auth_service import refresh_user_tokens


def test_refresh_tokens_are_unique():
    first = create_refresh_token({'sub': 'user'})
    second = create_refresh_token({'sub': 'user'})
    assert first != second
    assert verify_token(first, 'refresh')['jti'] != verify_token(second, 'refresh')['jti']


@pytest.mark.asyncio
async def test_refresh_consumption_and_password_change():
    from types import SimpleNamespace
    user = SimpleNamespace(id='user', is_active=True, user_type=UserType.ADMIN,
                           email='user@example.com', password_hash='old-hash')
    session = AsyncMock()
    session.get.return_value = user
    redis = fakeredis.aioredis.FakeRedis()
    try:
        _, token = create_tokens_for_user(user.id, password_hash=user.password_hash)
        results = await asyncio.gather(
            refresh_user_tokens(token, session, redis),
            refresh_user_tokens(token, session, redis), return_exceptions=True)
        successful = [result for result in results if isinstance(result, tuple)]
        assert len(successful) == 1
        assert sum(isinstance(result, AuthenticationError) for result in results) == 1
        replacement = successful[0][1]
        assert replacement != token
        user.password_hash = 'new-hash'
        with pytest.raises(AuthenticationError):
            await refresh_user_tokens(replacement, session, redis)
    finally:
        await redis.aclose()
