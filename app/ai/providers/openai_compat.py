"""OpenAI-compatible Chat Completions adapter."""

import json
import logging
from uuid import uuid4

import httpx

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
