"""Exact confirmation and durable receipts for president assistant actions."""

import hmac
import json
from time import time
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.private_sql import private_sql
from app.models.organization import Organization
from app.models.personal_action import PersonalActionReceipt
from app.models.student import Student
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


class ActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    action_id: UUID
    action: CreateActivityAction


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


async def preview(session: AsyncSession, actor_id: int, org_id: int, conversation_id: UUID,
                  request: ActionRequest) -> dict:
    organization = (await session.exec(select(Organization.name).where(Organization.id == org_id))).one()
    expires = int(time()) + APPROVAL_SECONDS
    action = request.action.model_dump(mode="json")
    digest = sign(b"campusly-personal-payload-v1", action)
    return {"approval": approval_token(actor_id, org_id, conversation_id, request.action_id, digest, expires),
            "action": action, "organization": organization, "expires_at": expires}


def receipt_payload(receipt: PersonalActionReceipt) -> dict:
    return {"action_id": str(receipt.action_id), "kind": receipt.kind,
            "activity_id": receipt.activity_id, "result_id": receipt.result_id}


async def confirm(session: AsyncSession, actor_id: int, org_id: int, conversation_id: UUID,
                  request: ActionConfirmation) -> dict:
    try:
        _, expiry, _ = request.approval.split(".")
        expires = int(expiry)
    except ValueError:
        raise HTTPException(409, "Review this action again") from None
    action = request.action
    digest = sign(b"campusly-personal-payload-v1", action.model_dump(mode="json"))
    token = approval_token(actor_id, org_id, conversation_id, request.action_id, digest, expires)
    if not request.approval.isascii() or not hmac.compare_digest(token, request.approval):
        raise HTTPException(409, "Review this action again")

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
            user_id = (await session.exec(select(Student.user_id).where(Student.id == actor_id))).one()
            activity = await ActivityService.create_activity(
                session, ActivityCreateRequest(
                    org_id=org_id, title=action.title, description=action.description or None,
                    type=action.activity_type, max_participants=action.capacity,
                ),
                user_id, request_discussion=True, commit=False,
            )
            await activity_chat.provision(session, activity.id, commit=False)
            receipt = PersonalActionReceipt(org_id=org_id, actor_id=actor_id, action_id=request.action_id,
                                            kind=action.kind, payload_digest=digest, activity_id=activity.id,
                                            result_id=str(activity.id))
            session.add(receipt)
            await session.commit()
        except SQLAlchemyError:
            await session.rollback()
            raise HTTPException(503, "The action could not be confirmed. Retry with the same approval") from None
    return receipt_payload(receipt)
