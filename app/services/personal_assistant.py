"""Bounded exchange between Core and the loopback personal assistant."""

import asyncio
from contextlib import suppress
import hmac
import json
import time
from collections.abc import Coroutine
from typing import Literal

import httpx
from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.config import settings

MAX_PROMPT_BYTES = 2000
MAX_REPLY_BYTES = 4000
MAX_BODY_BYTES = 16 * 1024


class ScopedReply(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: int
    actor_id: int
    org_id: int
    reply: str


class ActivityDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["activity"]
    title: str = Field(max_length=255, pattern=r"^[^\x00]*$")
    description: str = Field(max_length=2000, pattern=r"^[^\x00]*$")
    activity_type: Literal["GENERAL", "COMPETITION", "WORKSHOP", "SEMINAR", "VOLUNTEER"]
    capacity: str = Field(max_length=32, pattern=r"^[^\x00]*$")


class ScopedIntent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: int
    actor_id: int
    org_id: int
    intent: Literal["chat", "managed_organizations", "activity_details", "activity_statistics", "activity_draft", "notice_draft", "message_draft"]
    activity: str = Field(default="", max_length=255, pattern=r"^[^\x00]*$")
    draft: ActivityDraft | None = None
    message: str = Field(default="", max_length=4000, pattern=r"^[^\x00]*$")


def require_local_assistant() -> None:
    key = settings.PERSONAL_ASSISTANT_KEY
    if settings.ENVIRONMENT != "local" or key is None or len(key.get_secret_value().encode()) < 32:
        raise HTTPException(404, "Personal assistant is unavailable")


async def request_reply(actor_id: int, org_id: int, prompt: str, history: list[dict[str, str]] | None = None,
                        *, preferences: list[dict[str, str]] | None = None) -> str:
    version = 5 if preferences else (1 if history is None else 4)
    result = await exchange(actor_id, org_id, prompt, version, "reply", ScopedReply, history, preferences=preferences)
    if "\x00" in result.reply or not result.reply.strip() or len(result.reply.encode()) > MAX_REPLY_BYTES:
        raise HTTPException(502, "The assistant is unavailable")
    return result.reply


async def exchange[T: BaseModel](actor_id: int, org_id: int, prompt: str, version: int, endpoint: str,
                   schema: type[T], history: list[dict[str, str]] | None = None,
                   *, preferences: list[dict[str, str]] | None = None) -> T:
    if not settings.PERSONAL_ASSISTANT_KEY:
        raise HTTPException(404, "Personal assistant is unavailable")

    budget = 1 if version == 3 else 5
    payload = json.dumps({
        "version": version, "actor_id": actor_id, "org_id": org_id,
        "expires_ms": int(time.time() * 1000) + budget * 1000, "prompt": prompt,
        **({"history": history} if history is not None else {}),
        **({"preferences": preferences} if preferences else {}),
    }, ensure_ascii=False).encode()
    signature = hmac.digest(settings.PERSONAL_ASSISTANT_KEY.get_secret_value().encode(), payload, "sha256").hex()
    address = f"http://127.0.0.1:{settings.PERSONAL_ASSISTANT_PORT}/internal/v{version}/personal/{endpoint}"
    try:
        async with asyncio.timeout(budget), httpx.AsyncClient(trust_env=False) as client:
            async with client.stream(
                "POST", address, content=payload,
                headers={"X-Campusly-Signature": signature, "Content-Type": "application/json"},
            ) as response:
                if response.status_code == 504:
                    raise HTTPException(504, "The assistant took too long to reply")
                if response.status_code == 503:
                    raise HTTPException(503, "The assistant is busy")
                response.raise_for_status()
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > MAX_BODY_BYTES:
                        raise ValueError("oversized assistant reply")
                    body.extend(chunk)
        reply = schema.model_validate_json(body)
        if reply.version != version or reply.actor_id != actor_id or reply.org_id != org_id:
            raise ValueError("invalid assistant scope")
        return reply
    except (TimeoutError, httpx.TimeoutException):
        raise HTTPException(504, "The assistant took too long to reply") from None
    except (httpx.HTTPError, ValidationError, ValueError):
        raise HTTPException(502, "The assistant is unavailable") from None


async def reply_while_connected(request: Request, actor_id: int, org_id: int, prompt: str,
                                history: list[dict[str, str]] | None = None, *,
                                preferences: list[dict[str, str]] | None = None) -> str:
    options = {"preferences": preferences} if preferences else {}
    return await while_connected(request, request_reply(actor_id, org_id, prompt, history, **options))


async def intent_while_connected(request: Request, actor_id: int, org_id: int, prompt: str) -> ScopedIntent:
    return await while_connected(request, exchange(actor_id, org_id, prompt, 3, "intent", ScopedIntent))


async def while_connected[T](request: Request, operation: Coroutine[None, None, T]) -> T:
    task = asyncio.create_task(operation)
    try:
        while not task.done():
            if await request.is_disconnected():
                raise HTTPException(499, "Client disconnected")
            await asyncio.wait({task}, timeout=0.1)
        return task.result()
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
