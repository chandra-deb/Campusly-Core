"""Queries for one president's conversations within one organization."""

from uuid import UUID

from fastapi import HTTPException
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.personal_conversation import PersonalConversation, PersonalTurn

MAX_TURNS = 100
MAX_CONVERSATIONS = 20
CONTEXT_TURNS = 2


def owned_conversations(actor_id: int, org_id: int):
    return select(PersonalConversation).where(
        PersonalConversation.owner_id == actor_id,
        PersonalConversation.org_id == org_id,
    )


async def get_conversation(session: AsyncSession, actor_id: int, org_id: int, conversation_id: UUID,
                           *, lock: bool = False) -> PersonalConversation:
    stmt = owned_conversations(actor_id, org_id).where(PersonalConversation.id == conversation_id)
    if lock:
        stmt = stmt.with_for_update()
    conversation = (await session.exec(stmt)).first()
    if conversation is None:
        raise HTTPException(404, "Conversation not found")
    return conversation


async def history(session: AsyncSession, conversation_id: UUID, *, recent: bool = False) -> list[PersonalTurn]:
    stmt = select(PersonalTurn).where(PersonalTurn.conversation_id == conversation_id)
    if recent:
        stmt = stmt.order_by(PersonalTurn.sequence.desc()).limit(CONTEXT_TURNS)
        return list(reversed((await session.exec(stmt)).all()))
    return list((await session.exec(stmt.order_by(PersonalTurn.sequence))).all())


async def replay(session: AsyncSession, conversation_id: UUID, turn_id: UUID, prompt: str) -> PersonalTurn | None:
    existing = await session.get(PersonalTurn, (conversation_id, turn_id))
    if existing is not None and existing.prompt != prompt:
        raise HTTPException(409, "Turn ID was already used for a different prompt")
    return existing


def turn_payload(turn: PersonalTurn) -> dict:
    return {"turn_id": str(turn.turn_id), "prompt": turn.prompt, "reply": turn.reply}
