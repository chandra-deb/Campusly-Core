"""Storage operations for authenticated FCM device tokens."""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import delete, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.push_device import PushDevice
from app.models.user import User


async def register_push_device(
    session: AsyncSession,
    *,
    user_id: str,
    token: str,
    platform: str = "android",
    previous_token: Optional[str] = None,
) -> PushDevice:
    """Upsert a device token for the current user.

    A registration token identifies a physical app installation. If a stale
    row still points at a previous account (for example after an offline
    logout), the newest authenticated owner claims it. `previous_token` is
    removed only when it belongs to the same user, so one user cannot delete
    another user's registration.
    """
    now = datetime.now(timezone.utc)
    stmt = pg_insert(PushDevice).values(
        token=token,
        user_id=user_id,
        platform=platform,
        created_at=now,
        updated_at=now,
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[PushDevice.token],
        set_={
            "user_id": user_id,
            "platform": platform,
            "updated_at": now,
        },
    )
    await session.execute(stmt)

    if previous_token and previous_token != token:
        await session.execute(
            delete(PushDevice).where(
                PushDevice.token == previous_token,
                PushDevice.user_id == user_id,
            )
        )

    await session.commit()
    device = (await session.exec(select(PushDevice).where(PushDevice.token == token))).first()
    assert device is not None
    return device


async def unregister_push_device(
    session: AsyncSession,
    *,
    user_id: str,
    token: str,
) -> bool:
    """Delete one token only if it belongs to the authenticated user."""
    result = await session.execute(
        delete(PushDevice).where(
            PushDevice.token == token,
            PushDevice.user_id == user_id,
        )
    )
    await session.commit()
    return bool(result.rowcount)


async def list_tokens_for_user(session: AsyncSession, user_id: str) -> list[str]:
    """Return all registered Android tokens for one user."""
    rows = (
        await session.exec(
            select(PushDevice.token).where(
                PushDevice.user_id == user_id,
                PushDevice.platform == "android",
            )
        )
    ).all()
    return [str(row) for row in rows]


async def list_tokens_for_active_users(session: AsyncSession) -> dict[str, list[str]]:
    """Group registered Android tokens by active user for broadcast events."""
    rows = (
        await session.exec(
            select(PushDevice.user_id, PushDevice.token)
            .join(User, User.id == PushDevice.user_id)
            .where(
                User.is_active == True,  # noqa: E712
                PushDevice.platform == "android",
            )
        )
    ).all()
    grouped: dict[str, list[str]] = {}
    for user_id, token in rows:
        grouped.setdefault(str(user_id), []).append(str(token))
    return grouped


async def remove_push_tokens(session: AsyncSession, tokens: list[str]) -> int:
    """Delete invalid/unregistered tokens reported by FCM."""
    unique_tokens = sorted({token for token in tokens if token})
    if not unique_tokens:
        return 0
    result = await session.execute(
        delete(PushDevice).where(PushDevice.token.in_(unique_tokens))
    )
    await session.commit()
    return int(result.rowcount or 0)
