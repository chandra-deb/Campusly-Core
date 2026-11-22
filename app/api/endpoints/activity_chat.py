from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from sqlalchemy.exc import SQLAlchemyError
from pydantic import BaseModel, Field, StringConstraints
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.api.dependencies.auth import get_student_profile, require_student
from app.api.dependencies.core import get_session
from app.core.config import settings
from app.core.private_sql import private_sql
from app.models.activity import Activity
from app.models.chat import ChatMessage, ChatPinAction
from app.models.student import Student
from app.models.user import User
from app.schemas.activity_chat import JoinedDiscussion, MessageResponse
from jose import JWTError
from app.services import activity_chat as chat
from app.services import chat_ticket
from app.services.chat_socket import relay


class DiscussionRoute(APIRoute):
    """Do not expose message text, invite secrets or bound SQL parameters on failure."""

    def get_route_handler(self):
        handle = super().get_route_handler()

        async def guarded(request):
            try:
                with private_sql():
                    response = await handle(request)
            except SQLAlchemyError:
                raise HTTPException(503, chat.UNAVAILABLE) from None
            except RequestValidationError:
                raise HTTPException(422, "Invalid discussion request") from None
            response.headers["Cache-Control"] = "private, no-store"
            return response

        return guarded


router = APIRouter(tags=["Activity discussions"], route_class=DiscussionRoute)
DISCUSSION = "/activities/{activity_id}/discussion"
DB = Annotated[AsyncSession, Depends(get_session)]
Actor = Annotated[Student, Depends(get_student_profile)]


class HistoryResponse(BaseModel):
    room_id: UUID
    messages: list[MessageResponse]
    pin: ChatPinAction | None
    last_seen_sequence: int


class JoinRequest(BaseModel):
    token: str = Field(min_length=1, max_length=128)


class SendRequest(BaseModel, extra="forbid"):
    visibility: Literal["public", "private"] | None = None
    reply_to_message_id: UUID | None = None
    client_message_id: UUID
    body: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=4000, pattern=r"^[^\x00]+$"
        ),
    ]
    kind: Literal["text", "notice"] = "text"


class PinRequest(BaseModel):
    sequence: int | None = Field(ge=1, le=2**63 - 1)


class CursorRequest(BaseModel):
    sequence: int = Field(ge=0, le=2**63 - 1)


class DeleteRequest(BaseModel):
    confirmation: str


async def manager(activity_id: int, db: DB, actor: Actor):
    await chat.require_organization_manager(db, activity_id, actor.id)


@router.get(DISCUSSION + "/announcement-link", dependencies=[Depends(manager)])
async def announcement_link(activity_id: int, db: DB, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if await db.scalar(select(Activity.discussion_pending).where(Activity.id == activity_id)):
        raise HTTPException(503, chat.UNAVAILABLE)
    room = await chat.get_room(db, activity_id)
    token = chat.token_for(room.link_nonce)
    if chat.digest(token) != room.token_digest:
        raise HTTPException(503, chat.UNAVAILABLE)
    base = settings.FRONTEND_BASE_URL.rstrip("/")
    if not base.startswith("https://"):
        raise HTTPException(503, "HTTPS discussion URL required")
    url = f"{base}/#/pages/discussion/join?token={token}"
    return {"url": url, "announcement_line": f"Join the activity discussion {url}"}


@router.post(DISCUSSION + "/recover", dependencies=[Depends(manager)])
async def recover(activity_id: int, db: DB):
    room = await chat.provision(db, activity_id)
    return {"room_id": room.id}


@router.post("/discussions/join")
async def join(request: JoinRequest, actor: Actor, db: DB):
    return await chat.join(db, actor.id, request.token)


@router.get("/me/discussions", response_model=list[JoinedDiscussion])
async def joined_discussions(actor: Actor, db: DB):
    return await chat.joined_discussions(db, actor.id)


@router.post(DISCUSSION + "/messages", response_model=MessageResponse, status_code=201)
async def send(
    activity_id: int,
    request: SendRequest,
    actor: Actor,
    db: DB,
    response: Response,
    user: Annotated[User, Depends(require_student)],
):
    message, created = await chat.send(
        db, activity_id, actor.id, request.client_message_id, request.body, request.kind,
        request.visibility, request.reply_to_message_id,
    )
    if not created:
        response.status_code = 200
    return MessageResponse.from_message(message, user.name)


@router.get(DISCUSSION + "/messages", response_model=HistoryResponse)
async def history(
    activity_id: int,
    actor: Actor,
    db: DB,
    after_sequence: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    return await chat.history(db, activity_id, actor.id, after_sequence, limit)


@router.put(DISCUSSION + "/read-state")
async def read_state(activity_id: int, request: CursorRequest, actor: Actor, db: DB):
    room, member = await chat.member_room(db, activity_id, actor.id, write=True)
    query = await chat.visible_messages(db, room, member)
    if request.sequence and not await db.scalar(query.where(ChatMessage.sequence == request.sequence)):
        raise HTTPException(422, "Invalid history cursor")
    member.last_seen_sequence = max(member.last_seen_sequence, request.sequence)
    visible = await chat.visible_cursor(db, query, member.last_seen_sequence)
    await db.commit()
    return {"last_seen_sequence": visible}


@router.put(DISCUSSION + "/pin", response_model=ChatPinAction)
async def pin(activity_id: int, request: PinRequest, actor: Actor, db: DB):
    return await chat.pin_notice(db, activity_id, actor.id, request.sequence)


@router.delete(DISCUSSION, status_code=204)
async def delete(activity_id: int, request: DeleteRequest, actor: Actor, db: DB):
    await chat.delete_group(db, activity_id, actor.id, request.confirmation)


class ResponderRequest(BaseModel):
    enabled: bool


@router.put(DISCUSSION + "/responders/{student_id}", status_code=204)
async def set_responder(activity_id: int, student_id: int, request: ResponderRequest, actor: Actor, db: DB):
    await chat.set_responder(db, activity_id, actor.id, student_id, request.enabled)


@router.post(DISCUSSION + "/subscription-token")
async def subscription_token(activity_id: int, db: DB, actor: Actor):
    room, _ = await chat.member_room(db, activity_id, actor.id)
    return {"token": chat_ticket.issue(actor.id, activity_id, room.id), "room_id": room.id}


@router.websocket(DISCUSSION + "/ws")
async def discussion_ws(websocket: WebSocket, activity_id: int):
    await relay(websocket, activity_id)


class AdmissionRequest(BaseModel, extra="forbid"):
    private_message_id: UUID | None = None
    room: UUID
    token: str = Field(max_length=3072)


@router.post(DISCUSSION + "/subscription-check", status_code=204)
async def subscription_check(activity_id: int, data: AdmissionRequest, db: DB):
    try:
        student_id = chat_ticket.verify(data.token, activity_id, data.room)
    except JWTError:
        raise HTTPException(403, "Invalid subscription") from None
    room, member = await chat.member_room(db, activity_id, student_id)
    active = await db.scalar(select(User.is_active).join(Student, Student.user_id == User.id)
                             .where(Student.id == student_id))
    if room.id != data.room or not active:
        raise HTTPException(403, "Invalid subscription")
    if data.private_message_id is not None:
        query = await chat.visible_messages(db, room, member)
        message_id = await db.scalar(query.with_only_columns(ChatMessage.id).where(
            ChatMessage.id == data.private_message_id, ChatMessage.private_owner_id.is_not(None)))
        if message_id is None:
            raise HTTPException(404, "Message unavailable")
