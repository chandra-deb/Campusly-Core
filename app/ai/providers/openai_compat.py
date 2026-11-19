"""OpenAI-compatible Chat Completions adapter."""

import json
import logging
from uuid import uuid4

import httpx

from app.ai.errors import (
    TranscriptionRateLimitError,
    TranscriptionRejectedError,
    TranscriptionUnavailableError,
)

from .base import LLMProvider, Message, ModelResponse, ToolCall, ToolSpec

logger = logging.getLogger(__name__)


class OpenAICompatProvider:
    """Talks to any OpenAI-compatible ``/chat/completions`` endpoint."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 30,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    @staticmethod
    def _api_message(message: Message) -> dict:
        if message.role == "assistant" and message.tool_calls:
            return {
                "role": "assistant",
                "content": message.content or "",
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {
                            "name": call.name,
                            "arguments": json.dumps(call.arguments),
                        },
                    }
                    for call in message.tool_calls
                ],
            }
        if message.role == "tool":
            return {
                "role": "tool",
                "tool_call_id": message.tool_call_id,
                "content": message.content or "",
            }
        return {"role": message.role, "content": message.content or ""}

    @staticmethod
    def _api_tool(spec: ToolSpec) -> dict:
        return {
            "type": "function",
            "function": {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.parameters,
            },
        }

    @staticmethod
    def _parse_arguments(raw: object) -> dict:
        if isinstance(raw, dict):
            return raw
        if isinstance(raw, str):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                pass
        # Let the registry's typed validation turn this into an expected error.
        return {}

    async def chat(
        self, messages: list[Message], tools: list[ToolSpec]
    ) -> ModelResponse:
        payload: dict = {
            "model": self.model,
            "messages": [self._api_message(m) for m in messages],
        }
        if tools:
            payload["tools"] = [self._api_tool(t) for t in tools]

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                headers=headers,
            )
            if response.status_code >= 400:
                # Truncated on purpose: provider bodies can contain details we
                # do not want in logs or client responses.
                logger.warning(
                    "AI provider HTTP %s: %s | msg_roles=%s | tool_names=%s | "
                    "assistant_tool_calls=%s",
                    response.status_code,
                    response.text[:500],
                    [m.role for m in messages],
                    [t.name for t in tools],
                    [
                        [c.name for c in (m.tool_calls or [])]
                        for m in messages if m.role == "assistant"
                    ],
                )
            response.raise_for_status()
            body = response.json()

        choice = (body.get("choices") or [{}])[0]
        message = choice.get("message") or {}

        tool_calls = [
            ToolCall(
                id=call.get("id") or uuid4().hex,
                name=(call.get("function") or {}).get("name", ""),
                arguments=self._parse_arguments((call.get("function") or {}).get("arguments")),
            )
            for call in (message.get("tool_calls") or [])
        ]
        return ModelResponse(text=message.get("content"), tool_calls=tool_calls)

    async def transcribe(
        self,
        *,
        audio: bytes,
        filename: str,
        content_type: str,
        language: str | None = None,
        prompt: str | None = None,
    ) -> str:
        """Upload one recording to an OpenAI-compatible transcription endpoint.

        ``response_format=text`` is pinned here regardless of what the caller
        sends, so the result is a plain transcript the API layer can wrap.
        """
        files: dict[str, tuple] = {
            "file": (filename, audio, content_type),
            "model": (None, self.model),
            "response_format": (None, "text"),
        }
        if language:
            files["language"] = (None, language)
        if prompt:
            files["prompt"] = (None, prompt[:224])

        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    f"{self.base_url}/audio/transcriptions",
                    files=files,
                    headers=headers,
                )
        except httpx.RequestError as exc:
            # Covers connection errors and timeouts (TimeoutException subclasses
            # RequestError). Never log the audio bytes themselves.
            logger.warning("Transcription request failed: %s", type(exc).__name__)
            raise TranscriptionUnavailableError(
                "Transcription service unavailable"
            ) from exc

        if response.status_code >= 500:
            logger.warning(
                "Transcription provider HTTP %s: %s",
                response.status_code,
                response.text[:200],
            )
            raise TranscriptionUnavailableError("Transcription service unavailable")
        if response.status_code == 429:
            raise TranscriptionRateLimitError(
                "Rate limited, please try again shortly"
            )
        if response.status_code != 200:
            logger.warning(
                "Transcription provider HTTP %s: %s",
                response.status_code,
                response.text[:200],
            )
            # Provider bodies can contain internal details; do not echo them.
            raise TranscriptionRejectedError("Transcription failed")

        return response.text.strip()
