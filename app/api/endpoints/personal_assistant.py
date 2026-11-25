"""Private president-only assistant endpoints for the local prototype."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import require_president_of_org
from app.api.dependencies.core import get_session
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.personal_conversation import PersonalConversation, PersonalTurn
from app.models.student import Student
from app.models.user import User
from app.services import personal_assistant as assistant
from app.services import personal_conversations as conversations
from app.services import personal_actions, personal_context, personal_memory

router = APIRouter(
    prefix="/organizations/{org_id}/personal-assistant/v1",
    tags=["Personal assistant"],
    dependencies=[Depends(assistant.require_local_assistant)],
)
OrganizationPresident = Annotated[tuple[Student, OrganizationRole, Organization], Depends(require_president_of_org)]


async def require_active_president(president: OrganizationPresident) -> int:
    if not president[2].is_active:
        raise HTTPException(403, "President access required")
    return president[0].id


President = Annotated[int, Depends(require_active_president)]
Session = Annotated[AsyncSession, Depends(get_session)]


class Prompt(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    prompt: str
    turn_id: UUID | None = None


class SavedPrompt(Prompt):
    turn_id: UUID
    campusly: bool = False


async def read_json(request: Request, schema: type[BaseModel]):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > assistant.MAX_BODY_BYTES:
            raise HTTPException(413, "Request is too large")
        body.extend(chunk)
    try:
        return schema.model_validate_json(body)
    except ValidationError:
        raise HTTPException(422, "Invalid assistant request") from None


async def recheck_president(session: AsyncSession, actor_id: int, org_id: int, *,
                            lock: bool = False, shared: bool = False) -> None:
    stmt = (
        select(OrganizationRole.id)
        .join(Student, Student.id == OrganizationRole.student_id)
        .join(User, User.id == Student.user_id)
        .join(Organization, Organization.id == OrganizationRole.org_id)
        .where(OrganizationRole.active_presidency(actor_id, org_id),
               User.is_active.is_(True), Organization.is_active.is_(True))
    )
    if lock:
        stmt = stmt.with_for_update(of=OrganizationRole, read=shared)
    role = (await session.exec(stmt)).first()
    if role is None:
        raise HTTPException(403, "President access required")


@router.get("")
async def access(president: President, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"available": True}


def validate_prompt(raw: str) -> str:
    prompt = raw.strip()
    if not prompt or "\x00" in prompt or len(prompt.encode()) > assistant.MAX_PROMPT_BYTES:
        raise HTTPException(422, "Invalid assistant prompt")
    return prompt


@router.post("/reply")
async def reply(org_id: int, president: President, session: Session, request: Request, response: Response):
    data = await read_json(request, Prompt)
    prompt = validate_prompt(data.prompt)
    actor_id = president
    await session.rollback()
    text = await assistant.reply_while_connected(request, actor_id, org_id, prompt)
    await recheck_president(session, actor_id, org_id)
    response.headers["Cache-Control"] = "no-store"
    result = {"reply": text}
    if data.turn_id is not None:
        result["turn_id"] = str(data.turn_id)
    return result


@router.post("/conversation")
async def open_conversation(org_id: int, president: President, session: Session, response: Response):
    await recheck_president(session, president, org_id, lock=True)
    stmt = conversations.owned_conversations(president, org_id).order_by(PersonalConversation.id)
    conversation = (await session.exec(stmt.limit(1))).first()
    if conversation is None:
        conversation = PersonalConversation(owner_id=president, org_id=org_id)
        session.add(conversation)
    payload = await conversation_payload(session, conversation)
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return payload


async def conversation_payload(session: AsyncSession, conversation: PersonalConversation):
    turns = await conversations.history(session, conversation.id)
    return {"id": str(conversation.id), "title": conversation.title,
            "turns": [conversations.turn_payload(turn) for turn in turns]}


class ConversationTitle(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    title: str


@router.get("/conversations")
async def list_conversations(org_id: int, president: President, session: Session, response: Response):
    stmt = conversations.owned_conversations(president, org_id).order_by(
        PersonalConversation.title, PersonalConversation.id
    )
    items = (await session.exec(stmt)).all()
    response.headers["Cache-Control"] = "no-store"
    return [{"id": str(item.id), "title": item.title} for item in items]


@router.post("/conversations", status_code=201)
async def create_conversation(org_id: int, president: President, session: Session, response: Response):
    await recheck_president(session, president, org_id, lock=True)
    ids = (await session.exec(conversations.owned_conversations(president, org_id)
                              .with_only_columns(PersonalConversation.id)
                              .limit(conversations.MAX_CONVERSATIONS))).all()
    if len(ids) >= conversations.MAX_CONVERSATIONS:
        raise HTTPException(409, "Conversation limit reached")
    conversation = PersonalConversation(org_id=org_id, owner_id=president, title="New conversation")
    session.add(conversation)
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"id": str(conversation.id), "title": conversation.title, "turns": []}


@router.patch("/conversations/{conversation_id}")
async def rename_conversation(org_id: int, conversation_id: UUID, president: President, session: Session,
                              request: Request, response: Response):
    data = await read_json(request, ConversationTitle)
    title = data.title.strip()
    if not title or len(title) > 80 or any(ord(character) < 32 for character in title):
        raise HTTPException(422, "Invalid conversation title")
    await recheck_president(session, president, org_id, lock=True)
    conversation = await conversations.get_conversation(session, president, org_id, conversation_id, lock=True)
    conversation.title = title
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"id": str(conversation.id), "title": conversation.title}


@router.get("/conversations/{conversation_id}")
async def get_conversation(org_id: int, conversation_id: UUID, president: President, session: Session, response: Response):
    conversation = await conversations.get_conversation(session, president, org_id, conversation_id)
    response.headers["Cache-Control"] = "no-store"
    return await conversation_payload(session, conversation)


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(org_id: int, conversation_id: UUID, president: President, session: Session):
    await recheck_president(session, president, org_id, lock=True)
    conversation = await conversations.get_conversation(session, president, org_id, conversation_id, lock=True)
    await session.delete(conversation)
    await session.commit()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/conversations/{conversation_id}/reply")
async def saved_reply(org_id: int, conversation_id: UUID, president: President, session: Session,
                      request: Request, response: Response):
    data = await read_json(request, SavedPrompt)
    prompt = validate_prompt(data.prompt)
    conversation = await conversations.get_conversation(session, president, org_id, conversation_id)
    response.headers["Cache-Control"] = "no-store"
    existing = await conversations.replay(session, conversation_id, data.turn_id, prompt)
    if existing is not None:
        return conversations.turn_payload(existing)

    version = conversation.turn_count
    if version >= conversations.MAX_TURNS:
        raise HTTPException(409, "Conversation is full")
    context = await conversations.recent_context(session, conversation_id, prompt)
    await session.rollback()

    if data.campusly:
        intent = await assistant.intent_while_connected(request, president, org_id, prompt)
        if intent.intent != "chat":
            await recheck_president(session, president, org_id)
            await conversations.get_conversation(session, president, org_id, conversation_id)
            result = await personal_context.resolve(session, president, org_id, intent)
            return {"turn_id": str(data.turn_id), "prompt": prompt, **result, "transient": True}
    snapshot = []
    if personal_memory.supports_saved_style(prompt):
        await recheck_president(session, president, org_id, lock=True, shared=True)
        await conversations.get_conversation(session, president, org_id, conversation_id)
        saved = await personal_memory.current_preferences(session, president, org_id)
        snapshot = [(item.id, item.kind, item.value) for item in saved]
        await session.rollback()
    preferred = [{"kind": kind, "value": value} for _, kind, value in snapshot]
    text = await assistant.reply_while_connected(request, president, org_id, prompt, context, preferences=preferred)
    await recheck_president(session, president, org_id, lock=True)
    conversation = await conversations.get_conversation(session, president, org_id, conversation_id, lock=True)
    existing = await conversations.replay(session, conversation_id, data.turn_id, prompt)
    if existing is not None:
        return conversations.turn_payload(existing)
    if conversation.turn_count != version:
        raise HTTPException(409, "Conversation changed. Reload it and try again")
    if snapshot:
        current = await personal_memory.current_preferences(session, president, org_id)
        if [(item.id, item.kind, item.value) for item in current] != snapshot:
            raise HTTPException(409, {"code": "personal_preferences_changed"})

    conversation.turn_count += 1
    turn = PersonalTurn(conversation_id=conversation_id, turn_id=data.turn_id,
                        sequence=conversation.turn_count, prompt=prompt, reply=text)
    session.add(turn)
    await session.commit()
    return conversations.turn_payload(turn)


@router.post("/conversations/{conversation_id}/actions/preview")
async def preview_action(org_id: int, conversation_id: UUID, president: President, session: Session,
                         request: Request, response: Response):
    data = await read_json(request, personal_actions.ActionRequest)
    await recheck_president(session, president, org_id)
    await conversations.get_conversation(session, president, org_id, conversation_id)
    response.headers["Cache-Control"] = "no-store"
    return await personal_actions.preview(session, president, org_id, conversation_id, data)


@router.post("/conversations/{conversation_id}/actions/confirm")
async def confirm_action(org_id: int, conversation_id: UUID, president: President, session: Session,
                         request: Request, response: Response):
    data = await read_json(request, personal_actions.ActionConfirmation)
    expires, digest = personal_actions.verify_approval(president, org_id, conversation_id, data)
    discussion = isinstance(data.action, personal_actions.DiscussionAction)
    if discussion:
        if data.action.room_id is None:
            raise HTTPException(409, "Review this action again")
        # Share the role lock with manual pin/delete. The room serializes posts.
        await personal_actions.discussion_target(session, president, org_id, data.action, lock=True)
    await recheck_president(session, president, org_id, lock=True, shared=discussion)
    await conversations.get_conversation(session, president, org_id, conversation_id, lock=True)
    response.headers["Cache-Control"] = "no-store"
    return await personal_actions.confirm(session, president, org_id, data, expires, digest)


@router.get("/memory")
async def list_memory(org_id: int, president: President, session: Session, response: Response):
    await recheck_president(session, president, org_id, lock=True, shared=True)
    items = await personal_memory.current_preferences(session, president, org_id)
    response.headers["Cache-Control"] = "no-store"
    return [personal_memory.preference_payload(item) for item in items]


@router.post("/memory")
async def save_memory(org_id: int, president: President, session: Session, request: Request, response: Response):
    choice = await read_json(request, personal_memory.PreferenceChoice)
    await recheck_president(session, president, org_id, lock=True)
    item = await personal_memory.save_preference(session, president, org_id, choice)
    payload = personal_memory.preference_payload(item)
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return payload


@router.patch("/memory/{preference_id}")
async def edit_memory(org_id: int, preference_id: UUID, president: President, session: Session,
                      request: Request, response: Response):
    choice = await read_json(request, personal_memory.PreferenceEdit)
    await recheck_president(session, president, org_id, lock=True)
    item = await personal_memory.preference_by_id(session, president, org_id, preference_id)
    if item is None:
        raise HTTPException(404, "Preference not found")
    personal_memory.edit_preference(item, choice)
    payload = personal_memory.preference_payload(item)
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return payload


@router.delete("/memory/{preference_id}", status_code=204)
async def remove_memory(org_id: int, preference_id: UUID, president: President, session: Session):
    await recheck_president(session, president, org_id, lock=True)
    item = await personal_memory.preference_by_id(session, president, org_id, preference_id)
    if item is not None:
        await session.delete(item)
    await session.commit()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get("/conversations/{conversation_id}/memory-suggestions/{turn_id}")
async def preview_memory_suggestion(org_id: int, conversation_id: UUID, turn_id: UUID, president: President,
                                    session: Session, response: Response):
    await recheck_president(session, president, org_id, lock=True, shared=True)
    await conversations.get_conversation(session, president, org_id, conversation_id)
    turn = await personal_memory.suggestion_turn(session, conversation_id, turn_id)
    response.headers["Cache-Control"] = "no-store"
    return {"suggestion": personal_memory.suggest_preference(turn)}


@router.post("/conversations/{conversation_id}/memory-suggestions/{turn_id}")
async def accept_memory_suggestion(org_id: int, conversation_id: UUID, turn_id: UUID, president: President,
                                   session: Session, request: Request, response: Response):
    choice = await read_json(request, personal_memory.PreferenceChoice)
    await recheck_president(session, president, org_id, lock=True)
    await conversations.get_conversation(session, president, org_id, conversation_id, lock=True)
    turn = await personal_memory.suggestion_turn(session, conversation_id, turn_id)
    if personal_memory.suggest_preference(turn) != choice:
        raise HTTPException(422, "This choice does not match the source message")
    item = await personal_memory.save_preference(session, president, org_id, choice, source=turn)
    payload = personal_memory.preference_payload(item)
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return payload
