from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from app.models.chat import ChatMessage


class MessageResponse(BaseModel):
    id: UUID
    room_id: UUID
    sender_id: int
    sender_name: str | None
    private_owner_id: int | None
    reply_to_message_id: UUID | None
    president_post: bool
    client_message_id: UUID
    sequence: int
    kind: Literal["text", "notice"]
    body: str
    created_at: datetime

    @classmethod
    def from_message(cls, message: ChatMessage, name: str | None) -> "MessageResponse":
        return cls(**message.model_dump(), sender_name=(name or "").strip() or None)
