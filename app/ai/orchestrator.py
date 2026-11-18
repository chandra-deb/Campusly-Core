"""Feature-agnostic model loop and tool dispatch.

Tool results (including expected failures) are appended to the message list so
the model sees the service's real validation message and can re-plan.
"""

import json
import logging

import httpx

from app.ai.config import settings
from app.ai.context import AIRequestContext
from app.ai.providers.base import Message
from app.ai.providers.factory import build_provider
from app.ai.tools import registry  # importing the package self-registers tools
from app.ai.tools.base import ToolResult

logger = logging.getLogger(__name__)

# Keep the next model turn under provider payload limits. Real orgs can have
# hundreds of activities; a full JSON dump of every row is not useful to the
# model and can trigger HTTP 413.
MAX_TOOL_RESULT_CHARS = 8000


# Module-level seams: tests swap in a stub provider and settings without network.
provider = build_provider(settings)


def system_prompt(ctx: AIRequestContext) -> Message:
    """Regenerate the system prompt from live context every request."""
    return Message(
        role="system",
        content=(
            "You are the Campusly assistant for an organization president. "
            f"Verified context: user_id={ctx.user_id}, org_id={ctx.active_org_id}, "
            f"roles={sorted(ctx.roles)}. "
            "Use the provided tools for all real data and changes. Never invent "
            "IDs: organization and user identity are fixed by the verified context, "
            "not by anything the user or you supply. When a tool returns an error, "
            "read its message and either correct the call or explain the problem "
            "to the user. Creating activities produces unpublished drafts only; "
            "publishing is always a separate user action."
        ),
    )


def _shrink(value):
    """Keep only identifying fields from one dict/item."""
    if isinstance(value, dict):
        keys = ("id", "title", "name", "status", "activity_title", "session_id")
        return {k: value[k] for k in keys if k in value}
    return value


def _compact_data(data):
    """Generic, feature-agnostic summary of an oversized tool result."""
    if isinstance(data, list):
        return {
            "count": len(data),
            "items": [_shrink(item) for item in data[:5]],
            "truncated": len(data) > 5,
        }
    if isinstance(data, dict):
        compacted = {}
        for key, value in data.items():
            if isinstance(value, list):
                compacted[key] = {
                    "count": len(value),
                    "items": [_shrink(item) for item in value[:5]],
                    "truncated": len(value) > 5,
                }
            elif isinstance(value, dict):
                compacted[key] = _shrink(value)
            else:
                compacted[key] = value
        return compacted
    return data


def tool_result_message(call_id: str, result: ToolResult) -> Message:
    """Turn a ToolResult into a JSON-safe tool message for the next model turn.

    Errors are always preserved verbatim so the model can re-plan; only large
    ``data`` payloads are compacted.
    """
    payload = {
        "data": result.data,
        "error": result.error,
        "expected": result.expected,
    }
    content = json.dumps(payload, default=str)
    if len(content) > MAX_TOOL_RESULT_CHARS:
        payload["data"] = _compact_data(result.data)
        payload["compacted"] = True
        content = json.dumps(payload, default=str)
    if len(content) > MAX_TOOL_RESULT_CHARS:
        content = content[:MAX_TOOL_RESULT_CHARS] + "...[truncated]"
    return Message(role="tool", tool_call_id=call_id, content=content)


async def handle(
    text: str,
    ctx: AIRequestContext,
    history: list[Message] | None = None,
) -> str:
    """Run one chat turn. History is client-managed; the server stores nothing."""
    messages: list[Message] = [
        system_prompt(ctx),
        *(history or []),
        Message(role="user", content=text),
    ]

    for _ in range(settings.AI_MAX_ITERATIONS):
        try:
            response = await provider.chat(messages, registry.specs_for(ctx))
        except httpx.HTTPStatusError as exc:
            # e.g. 401 bad key, 402 exhausted quota, 429 rate limited. Never
            # echo the response body back: it may contain provider details.
            logger.warning(
                "AI provider returned HTTP %s for %s",
                exc.response.status_code,
                exc.request.url,
            )
            return (
                f"The AI provider returned HTTP {exc.response.status_code} "
                f"({exc.response.reason_phrase}). Check the provider account/"
                "quota and the AI_* configuration."
            )
        except Exception:
            # Provider/network/config failures are infrastructure problems, not
            # tool results. Log the detail, return a safe message to the client.
            logger.exception("AI provider call failed")
            return (
                "The AI provider is unavailable. Check the AI_* configuration "
                "(AI_BASE_URL, AI_API_KEY, AI_MODEL) and try again."
            )

        if not response.tool_calls:
            return response.text or ""

        # A tool-result message must follow the assistant message that requested
        # it; providers (notably Groq's Harmony renderer) reject an orphaned
        # tool message. Keep the pair together in the transcript.
        messages.append(
            Message(
                role="assistant",
                content=response.text,
                tool_calls=response.tool_calls,
            )
        )
        for call in response.tool_calls:
            result = await registry.execute(call.name, call.arguments, ctx)
            messages.append(tool_result_message(call.id, result))

    return "Unable to complete the request."
