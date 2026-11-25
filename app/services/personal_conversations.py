"""Queries for one president's conversations within one organization."""

from uuid import UUID

from fastapi import HTTPException
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.personal_conversation import PersonalConversation, PersonalTurn

MAX_TURNS = 100
MAX_CONVERSATIONS = 20
CONTEXT_TURNS = 8
CONTEXT_BYTES = 12_000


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


async def history(session: AsyncSession, conversation_id: UUID) -> list[PersonalTurn]:
    stmt = select(PersonalTurn).where(PersonalTurn.conversation_id == conversation_id)
    return list((await session.exec(stmt.order_by(PersonalTurn.sequence))).all())


async def recent_context(session: AsyncSession, conversation_id: UUID, prompt: str) -> list[dict[str, str]]:
    stmt = (select(PersonalTurn)
            .where(PersonalTurn.conversation_id == conversation_id)
            .order_by(PersonalTurn.sequence.desc())
            .limit(CONTEXT_TURNS))
    remaining = CONTEXT_BYTES - len(prompt.encode())
    context = []
    for turn in (await session.exec(stmt)).all():
        remaining -= len(turn.prompt.encode()) + len(turn.reply.encode())
        if remaining < 0:
            break
        context.append({"prompt": turn.prompt, "reply": turn.reply})
    return list(reversed(context))


async def replay(session: AsyncSession, conversation_id: UUID, turn_id: UUID, prompt: str) -> PersonalTurn | None:
    existing = await session.get(PersonalTurn, (conversation_id, turn_id))
    if existing is not None and existing.prompt != prompt:
        raise HTTPException(409, "Turn ID was already used for a different prompt")
    return existing


def turn_payload(turn: PersonalTurn) -> dict:
    return {"turn_id": str(turn.turn_id), "prompt": turn.prompt, "reply": turn.reply}
