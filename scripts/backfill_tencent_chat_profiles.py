"""Backfill Tencent chat profile data for existing CAMS users."""

from __future__ import annotations

import asyncio
import logging

from sqlmodel import select

from app.core.database import async_session_maker
from app.models.chat_provider_identity_map import ChatProviderIdentityMap
from app.models.user import User
from app.services.chat_service import ChatService

logger = logging.getLogger("backfill_tencent_chat_profiles")


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    async with async_session_maker() as session:
        stmt = select(ChatProviderIdentityMap).where(ChatProviderIdentityMap.provider_user_id.is_not(None))
        result = await session.exec(stmt)
        identities = result.all()

        synced = 0
        skipped = 0

        for identity in identities:
            user = await session.get(User, identity.cams_user_id)
            if not user:
                skipped += 1
                logger.warning(
                    "Skipping missing CAMS user for chat identity map %s",
                    identity.id,
                )
                continue

            await ChatService.ensure_tencent_profile_synced(session=session, user=user)
            synced += 1

        logger.info("Tencent chat profile backfill complete: synced=%s skipped=%s", synced, skipped)


if __name__ == "__main__":
    asyncio.run(main())
