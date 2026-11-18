"""POST /ai/chat: text plus client-supplied history, no server-side state."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.ai.context import AIRequestContext
from app.ai.orchestrator import handle
from app.ai.providers.base import Message

router = APIRouter(prefix="/ai", tags=["AI"])


class ChatRequest(BaseModel):
    text: str = Field(..., min_length=1)
    history: list[Message] = Field(default_factory=list)


class ChatResponse(BaseModel):
    response: str
    request_id: str


@router.post("/chat")
async def chat(
    payload: ChatRequest,
    ctx: AIRequestContext = Depends(AIRequestContext.from_request),
) -> ChatResponse:
    reply = await handle(payload.text, ctx, payload.history)
    return ChatResponse(response=reply, request_id=ctx.request_id)
