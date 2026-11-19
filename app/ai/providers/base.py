"""Provider-agnostic contracts for messages, tool specs and model responses."""

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class ToolCall(BaseModel):
    """A tool invocation requested by the model."""

    model_config = ConfigDict(extra="ignore")

    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class Message(BaseModel):
    """One chat message. Client-supplied history uses this same shape."""

    model_config = ConfigDict(extra="ignore")

    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    # assistant messages that request tools
    tool_calls: list[ToolCall] | None = None
    # tool-result messages must echo the id of the call they answer
    tool_call_id: str | None = None
    name: str | None = None


class ToolSpec(BaseModel):
    """JSON-schema description of a tool advertised to the model."""

    name: str
    description: str
    parameters: dict[str, Any]


@dataclass
class ModelResponse:
    """Normalized output of one model turn."""

    text: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLMProvider(Protocol):
    """Swap implementations via ``factory.build_provider`` + config."""

    async def chat(
        self,
        messages: list[Message],
        tools: list[ToolSpec],
    ) -> ModelResponse: ...


class TranscriptionProvider(Protocol):
    """Audio upload -> transcript. Built by ``factory.build_stt_provider``."""

    async def transcribe(
        self,
        *,
        audio: bytes,
        filename: str,
        content_type: str,
        language: str | None = None,
        prompt: str | None = None,
    ) -> str: ...
