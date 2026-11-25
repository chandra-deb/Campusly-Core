"""Exact confirmation and durable receipts for president assistant actions."""

import hmac
import json
from time import time
from typing import Annotated, Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.private_sql import private_sql
from app.models.activity import Activity
from app.models.organization import Organization
from app.models.personal_action import PersonalActionReceipt
from app.models.student import Student
from app.models.user import User
from app.schemas.activity import ActivityCreateRequest
from app.services import activity_chat
from app.services.activity_service import ActivityService

APPROVAL_SECONDS = 120


class CreateActivityAction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["create_activity"]
    title: str = Field(min_length=3, max_length=255, pattern=r"^[^\x00\r\n]*$")
    description: str = Field(max_length=2000, pattern=r"^[^\x00]*$")
    activity_type: Literal["GENERAL", "COMPETITION", "WORKSHOP", "SEMINAR", "VOLUNTEER"]
    capacity: int | None = Field(gt=0, le=2147483647)

    @field_validator("title", "description")
    @classmethod
    def normalized(cls, value: str) -> str:
        if value != value.strip():
            raise ValueError("Trim leading and trailing whitespace")
        return value


class DiscussionAction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["publish_notice", "send_group_message"]
    activity_id: int = Field(gt=0)
    room_id: UUID | None = None
    body: str = Field(min_length=1, max_length=4000, pattern=r"^[^\x00]+$")

    @field_validator("body")
    @classmethod
    def public_text(cls, value: str) -> str:
        if value != value.strip() or value.split(maxsplit=1)[:1] == ["/private"]:
            raise ValueError("Use trimmed public discussion text")
        return value


Action = Annotated[CreateActivityAction | DiscussionAction, Field(discriminator="kind")]


class ActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    action_id: UUID
    action: Action


class ActionConfirmation(ActionRequest):
    approval: str = Field(max_length=128)


def sign(domain: bytes, fields: dict) -> str:
    # Approval signatures use Core credentials, separate from the Go request key.
    key = settings.SECRET_KEY.encode()
    body = json.dumps(fields, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()
    return hmac.digest(key, domain + b"\x00" + body, "sha256").hex()


def approval_token(actor_id: int, org_id: int, conversation_id: UUID, action_id: UUID,
                   digest: str, expires: int) -> str:
    signature = sign(b"campusly-personal-approval-v1", {
        "actor": actor_id, "organization": org_id, "conversation": str(conversation_id),
        "action": str(action_id), "payload": digest, "expires": expires,
    })
    return f"v1.{expires}.{signature}"


async def discussion_target(session: AsyncSession, actor_id: int, org_id: int, action: DiscussionAction,
                            *, lock: bool = False) -> tuple[UUID, str]:
    title = (await session.exec(select(Activity.title).where(
        Activity.id == action.activity_id, Activity.org_id == org_id,
    ))).first()
    if title is None:
        raise HTTPException(404, "Discussion unavailable")
    room, _ = await activity_chat.member_room(session, action.activity_id, actor_id, write=lock)
    if action.room_id is not None and action.room_id != room.id:
        raise HTTPException(409, "The discussion changed. Review the action again")
    return room.id, title


async def preview(session: AsyncSession, actor_id: int, org_id: int, conversation_id: UUID,
                  request: ActionRequest) -> dict:
    organization = (await session.exec(select(Organization.name).where(Organization.id == org_id))).one()
    action = request.action
    details = {}
    if isinstance(action, DiscussionAction):
        room_id, title = await discussion_target(session, actor_id, org_id, action)
        await activity_chat.require_organization_manager(session, action.activity_id, actor_id)
        action = action.model_copy(update={"room_id": room_id})
        sender = (await session.exec(select(User.name).join(Student, Student.user_id == User.id)
                                     .where(Student.id == actor_id))).one()
        details = {"activity_title": title, "sender": (sender or "").strip() or "Your Campusly account"}

    expires = int(time()) + APPROVAL_SECONDS
    payload = action.model_dump(mode="json")
    digest = sign(b"campusly-personal-payload-v1", payload)
    return {"approval": approval_token(actor_id, org_id, conversation_id, request.action_id, digest, expires),
            "action": payload, "organization": organization, "expires_at": expires, **details}


def receipt_payload(receipt: PersonalActionReceipt) -> dict:
    return {"action_id": str(receipt.action_id), "kind": receipt.kind,
            "activity_id": receipt.activity_id, "result_id": receipt.result_id}


def verify_approval(actor_id: int, org_id: int, conversation_id: UUID,
                    request: ActionConfirmation) -> tuple[int, str]:
    try:
        _, expiry, _ = request.approval.split(".")
        expires = int(expiry)
    except ValueError:
        raise HTTPException(409, "Review this action again") from None
    digest = sign(b"campusly-personal-payload-v1", request.action.model_dump(mode="json"))
    token = approval_token(actor_id, org_id, conversation_id, request.action_id, digest, expires)
    if not request.approval.isascii() or not hmac.compare_digest(token, request.approval):
        raise HTTPException(409, "Review this action again")
    return expires, digest


async def confirm(session: AsyncSession, actor_id: int, org_id: int,
                  request: ActionConfirmation, expires: int, digest: str) -> dict:
    action = request.action

    # The endpoint holds the president row lock through the business commit.
    prior = await session.get(PersonalActionReceipt, (org_id, actor_id, request.action_id))
    if prior is not None:
        if prior.kind != action.kind or not hmac.compare_digest(prior.payload_digest, digest):
            raise HTTPException(409, "This action ID already has a different result")
        return receipt_payload(prior)

    if expires <= int(time()):
        raise HTTPException(409, "Approval expired. Review this action again")

    with private_sql():
        try:
            if isinstance(action, DiscussionAction):
                message, created = await activity_chat.send(
                    session, action.activity_id, actor_id, request.action_id, action.body,
                    "notice" if action.kind == "publish_notice" else "text", "public", commit=False,
                )
                if not created:
                    raise HTTPException(409, "This action ID already belongs to a discussion post")
                activity_id, result_id = action.activity_id, str(message.id)
            else:
                activity_id = await create_activity(session, actor_id, org_id, action)
                result_id = str(activity_id)

            receipt = PersonalActionReceipt(org_id=org_id, actor_id=actor_id, action_id=request.action_id,
                                            kind=action.kind, payload_digest=digest, activity_id=activity_id,
                                            result_id=result_id)
            session.add(receipt)
            await session.commit()
        except SQLAlchemyError:
            await session.rollback()
            raise HTTPException(503, "The action could not be confirmed. Retry with the same approval") from None
    return receipt_payload(receipt)


async def create_activity(session: AsyncSession, actor_id: int, org_id: int, action: CreateActivityAction) -> int:
    user_id = (await session.exec(select(Student.user_id).where(Student.id == actor_id))).one()
    activity = await ActivityService.create_activity(
        session, ActivityCreateRequest(
            org_id=org_id, title=action.title, description=action.description or None,
            type=action.activity_type, max_participants=action.capacity,
        ),
        user_id, request_discussion=True, commit=False,
    )
    await activity_chat.provision(session, activity.id, commit=False)
    return activity.id
