"""M1 PostgreSQL operations. Writers take the room lock before inspecting mutable state."""

import hashlib
import hmac
import logging
import time
from datetime import timedelta
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, true, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.private_sql import private_sql
from app.models.activity import Activity
from app.models.chat import (
    ChatDeletion,
    ChatMember,
    ChatMessage,
    ChatPinAction,
    ChatResponderChange,
    ChatRoom,
    OutboxEvent,
)
from app.models.organization import Organization
from app.models.organization_role import OrganizationRole
from app.models.student import Student
from app.models.user import User
from app.schemas.activity_chat import MessageResponse

CONFIRM_DELETE = (
    "Permanently delete this group, its membership and all message history? "
    "The activity and its registration and attendance records will stay intact. "
    "This cannot be undone."
)
UNAVAILABLE = "Discussion temporarily unavailable"


def token_for(nonce: UUID) -> str:
    # Domain separation from JWT signing. The private nonce is random per discussion.
    return hmac.new(
        (settings.CHAT_LINK_KEY or settings.SECRET_KEY).encode(),
        b"cams/chat/join/v1/" + nonce.bytes,
        "sha256",
    ).hexdigest()


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def _manager_org(db: AsyncSession, activity_id: int, student_id: int) -> int | None:
    return (
        await db.exec(
            select(Activity.org_id)
            .join(OrganizationRole, OrganizationRole.active_presidency(student_id, Activity.org_id))
            .where(Activity.id == activity_id)
            .with_for_update(read=True, of=OrganizationRole)
        )
    ).first()


async def require_organization_manager(db: AsyncSession, activity_id: int, student_id: int) -> int:
    org_id = await _manager_org(db, activity_id, student_id)
    if org_id is None:
        raise HTTPException(403, "Activity manager required")
    return org_id


def enqueue_event(
    db: AsyncSession, kind: str, room: ChatRoom, org_id: int, message: ChatMessage | None = None
) -> None:
    db.add(
        OutboxEvent(
            event_type=kind,
            org_id=org_id,
            room_id=room.id,
            owning_room_id=None if kind == "chat.room.deleted" else room.id,
            entity_id=message.id if message else room.id,
            sequence=message.sequence if message else None,
        )
    )


async def provision(db: AsyncSession, activity_id: int, *, commit: bool = True) -> ChatRoom:
    """Called after authorized creation, or explicitly by the current manager for recovery."""
    activity = (
        await db.exec(
            select(Activity.org_id, Activity.discussion_pending)
            .where(Activity.id == activity_id)
            .with_for_update()
        )
    ).one()
    room = (
        await db.exec(select(ChatRoom).where(ChatRoom.activity_id == activity_id).with_for_update())
    ).first()
    if room:
        return room
    if not activity.discussion_pending:
        raise HTTPException(404, "Discussion unavailable")
    room = ChatRoom(activity_id=activity_id)
    room.token_digest = digest(token_for(room.link_nonce))
    db.add(room)
    await db.flush()
    enqueue_event(db, "chat.room.created", room, activity.org_id)
    await db.exec(
        update(Activity).where(Activity.id == activity_id).values(discussion_pending=False)
    )
    if commit:
        await db.commit()
    return room


async def provision_after_creation(db: AsyncSession, activity_id: int) -> str | None:
    with private_sql():
        try:
            await provision(db, activity_id)
        except SQLAlchemyError:
            await db.rollback()
            logging.getLogger(__name__).warning("Discussion provisioning interrupted for activity %s", activity_id)
            return UNAVAILABLE
    return None


async def get_room(db: AsyncSession, activity_id: int, *, write: bool = False) -> ChatRoom:
    room = (
        await db.exec(
            select(ChatRoom)
            .where(ChatRoom.activity_id == activity_id)
            .with_for_update(read=not write)
            .execution_options(populate_existing=True)
        )
    ).first()
    if room is None:
        raise HTTPException(404, "Discussion unavailable")
    return room


async def member_room(
    db: AsyncSession, activity_id: int, student_id: int, *, write: bool = False
) -> tuple[ChatRoom, ChatMember]:
    room = await get_room(db, activity_id, write=write)
    member = await db.get(ChatMember, (room.id, student_id))
    if member is None:
        raise HTTPException(404, "Discussion unavailable")
    return room, member


async def can_handle_activity_inquiries(db, room: ChatRoom, member: ChatMember) -> bool:
    return (member.responder_assigned_by is not None or
            await _manager_org(db, room.activity_id, member.student_id) is not None)


async def set_responder(db, activity_id: int, actor_id: int, student_id: int, enabled: bool):
    await require_organization_manager(db, activity_id, actor_id)
    _, member = await member_room(db, activity_id, student_id, write=True)
    if (member.responder_assigned_by is not None) == enabled:
        return
    member.responder_assigned_by = actor_id if enabled else None
    db.add(ChatResponderChange(room_id=member.room_id, actor_id=actor_id,
                               student_id=student_id, enabled=enabled))
    await db.commit()


async def join(db: AsyncSession, student_id: int, token: str):
    room = (
        await db.exec(
            select(ChatRoom)
            .where(ChatRoom.token_digest == digest(token))
            .with_for_update(read=True)
        )
    ).first()
    if room is None:
        raise HTTPException(404, "Discussion unavailable")
    await db.exec(
        insert(ChatMember).values(room_id=room.id, student_id=student_id).on_conflict_do_nothing()
    )
    await db.commit()
    return {"activity_id": room.activity_id, "room_id": room.id}


async def joined_discussions(db: AsyncSession, student_id: int):
    # Keep the list independent of private messages and responder privileges.
    latest = (
        select(func.left(ChatMessage.body, 160).label("preview"), ChatMessage.created_at)
        .where(ChatMessage.room_id == ChatRoom.id, ChatMessage.private_owner_id.is_(None))
        .order_by(ChatMessage.sequence.desc())
        .limit(1)
        .correlate(ChatRoom)
        .lateral()
    )
    rows = await db.exec(
        select(
            ChatRoom.id.label("room_id"),
            ChatRoom.activity_id,
            Activity.title.label("activity_title"),
            Organization.name.label("organization_name"),
            latest.c.preview.label("latest_public_preview"),
            latest.c.created_at.label("latest_public_at"),
        )
        .select_from(ChatMember)
        .join(ChatRoom, ChatRoom.id == ChatMember.room_id)
        .join(Activity, Activity.id == ChatRoom.activity_id)
        .join(Organization, Organization.id == Activity.org_id)
        .outerjoin(latest, true())
        .where(ChatMember.student_id == student_id)
        .order_by(func.coalesce(latest.c.created_at, ChatMember.joined_at).desc(), ChatRoom.activity_id)
    )
    return rows.mappings().all()


async def visible_messages(db, room: ChatRoom, member: ChatMember):
    query = select(ChatMessage).where(ChatMessage.room_id == room.id)
    if not await can_handle_activity_inquiries(db, room, member):
        query = query.where(ChatMessage.private_owner_id.is_(None) |
                            (ChatMessage.private_owner_id == member.student_id))
    return query


async def send(
    db: AsyncSession,
    activity_id: int,
    student_id: int,
    client_message_id: UUID,
    body: str,
    kind: str,
    visibility: str | None = None,
    reply_to_message_id: UUID | None = None,
    *,
    commit: bool = True,
) -> tuple[ChatMessage, bool]:
    room, member = await member_room(db, activity_id, student_id, write=True)
    if body.split(maxsplit=1)[:1] == ["/private"]:
        if visibility == "public":
            raise HTTPException(422, "Conflicting private command")
        body = body[len("/private"):].strip()
        if not body:
            raise HTTPException(422, "Inquiry text required")
        visibility = "private"
    private_owner_id = student_id if visibility == "private" else None
    if reply_to_message_id is not None:
        query = await visible_messages(db, room, member)
        parent = (await db.exec(query.where(ChatMessage.id == reply_to_message_id))).first()
        if parent is None:
            raise HTTPException(404, "Message unavailable")
        private_owner_id = parent.private_owner_id
        if visibility and (visibility == "private") != (private_owner_id is not None):
            raise HTTPException(422, "Reply audience is inherited")
    if private_owner_id is not None and kind != "text":
        raise HTTPException(422, "Notices must be public")
    if kind == "notice":
        org_id = await require_organization_manager(db, activity_id, student_id)
        president_post = True
    else:
        president_post = await _manager_org(db, activity_id, student_id) is not None
        org_id = await db.scalar(select(Activity.org_id).where(Activity.id == activity_id))
    sender_messages = select(ChatMessage).where(
        ChatMessage.room_id == room.id, ChatMessage.sender_id == student_id
    )
    previous = (
        await db.exec(sender_messages.where(ChatMessage.client_message_id == client_message_id))
    ).first()
    if previous:
        if (previous.body, previous.kind, previous.private_owner_id, previous.reply_to_message_id) != (
                body, kind, private_owner_id, reply_to_message_id):
            raise HTTPException(409, "Message key already used for different content")
        return previous, False
    recent = sender_messages.where(ChatMessage.created_at >= func.now() - timedelta(minutes=1))
    if await db.scalar(select(func.count()).select_from(recent.subquery())) >= 60:
        raise HTTPException(429, "Message limit reached")
    # Microsecond cursors remain exact in JavaScript and disclose no count of hidden posts.
    room.sequence = max(room.sequence + 1, time.time_ns() // 1000)
    message = ChatMessage(
        room_id=room.id,
        sender_id=student_id,
        sequence=room.sequence,
        president_post=president_post,
        reply_to_message_id=reply_to_message_id,
        private_owner_id=private_owner_id,
        client_message_id=client_message_id,
        body=body,
        kind=kind,
    )
    db.add(message)
    await db.flush()
    enqueue_event(db, "chat.private.created" if private_owner_id is not None else "chat.message.created", room, org_id, message)
    if kind == "notice":
        enqueue_event(db, "chat.announcement.published", room, org_id, message)
    if commit:
        await db.commit()
    return message, True


async def visible_cursor(db, query, stored: int) -> int:
    if not stored:
        return 0
    return await db.scalar(query.with_only_columns(func.max(ChatMessage.sequence)).where(
        ChatMessage.sequence <= stored)) or 0


async def history(db: AsyncSession, activity_id: int, student_id: int, after: int, limit: int):
    room, member = await member_room(db, activity_id, student_id)
    query = await visible_messages(db, room, member)
    messages = (
        await db.exec(
            query.where(ChatMessage.sequence > after)
            .order_by(ChatMessage.sequence)
            .limit(limit)
        )
    ).all()
    names: dict[int, str] = {}
    if messages:
        sender_rows = await db.exec(
            select(Student.id, User.name)
            .join(User, User.id == Student.user_id)
            .where(Student.id.in_({message.sender_id for message in messages}))
        )
        names = dict(sender_rows.all())
    pin = (
        await db.exec(
            select(ChatPinAction)
            .where(ChatPinAction.room_id == room.id)
            .order_by(ChatPinAction.id.desc())
            .limit(1)
        )
    ).first()
    return {
        "room_id": room.id,
        "messages": [
            MessageResponse.from_message(message, names.get(message.sender_id))
            for message in messages
        ],
        "pin": pin,
        "last_seen_sequence": await visible_cursor(db, query, member.last_seen_sequence),
    }


async def pin_notice(
    db: AsyncSession, activity_id: int, student_id: int, sequence: int | None
) -> ChatPinAction:
    await require_organization_manager(db, activity_id, student_id)
    room = await get_room(db, activity_id, write=True)
    if sequence is not None:
        notice = await db.scalar(
            select(ChatMessage.id).where(
                ChatMessage.room_id == room.id,
                ChatMessage.sequence == sequence,
                ChatMessage.kind == "notice",
            )
        )
        if notice is None:
            raise HTTPException(404, "Notice unavailable")
    action = ChatPinAction(room_id=room.id, sequence=sequence, actor_id=student_id)
    db.add(action)
    await db.commit()
    return action


async def delete_group(
    db: AsyncSession, activity_id: int, student_id: int, confirmation: str
) -> None:
    org_id = await require_organization_manager(db, activity_id, student_id)
    room = await get_room(db, activity_id, write=True)
    if confirmation != CONFIRM_DELETE:
        raise HTTPException(422, "Explicit confirmation required")
    await db.delete(room)
    await db.flush()
    db.add(ChatDeletion(activity_id=activity_id, actor_id=student_id))
    enqueue_event(db, "chat.room.deleted", room, org_id)
    await db.commit()
