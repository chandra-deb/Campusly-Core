"""Shared tool contract. No registry singletons live here."""

from typing import Any, Protocol

from pydantic import BaseModel

from app.ai.context import AIRequestContext


class ToolResult(BaseModel):
    """Result of one tool call. Failures are data, not exceptions.

    ``expected=True`` means a validation/guardrail failure the model can act on;
    ``expected=False`` means an unexpected internal error that was logged.
    """

    data: Any | None = None
    error: str | None = None
    expected: bool = False


class Tool(Protocol):
    """A thin adapter over one existing CAMS service method."""

    name: str
    description: str
    input_schema: type[BaseModel]
    required_roles: frozenset[str] = frozenset()

    async def run(self, args: BaseModel, ctx: AIRequestContext) -> ToolResult: ...
