"""Tool registry: discovery, allow-listing, authorization and error translation."""

import logging

from pydantic import ValidationError as PydanticValidationError

from app.ai.config import settings as ai_settings
from app.ai.context import AIRequestContext
from app.ai.providers.base import ToolSpec
from app.exceptions import CAMSException

from .base import Tool, ToolResult

logger = logging.getLogger(__name__)


class ToolRegistry:
    """Single choke point for tool authorization and error translation."""

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: type[Tool]) -> None:
        # Tools are declared as classes with instance ``run`` methods; store
        # one stateless instance per registered class.
        self._tools[tool.name] = tool()

    def _enabled(self, name: str) -> bool:
        allowed = ai_settings.AI_ENABLED_TOOLS
        return not allowed or name in allowed

    def specs_for(self, ctx: AIRequestContext) -> list[ToolSpec]:
        """Advertise only tools this caller may use."""
        return [
            ToolSpec(
                name=tool.name,
                description=tool.description,
                parameters=tool.input_schema.model_json_schema(),
            )
            for tool in self._tools.values()
            if self._enabled(tool.name) and tool.required_roles <= ctx.roles
        ]

    async def execute(
        self, name: str, raw_args: dict, ctx: AIRequestContext
    ) -> ToolResult:
        """Validate, authorize and run one tool, translating failures to data."""
        tool = self._tools.get(name)
        if tool is None or not self._enabled(name):
            return ToolResult(error=f"Unknown tool: {name}", expected=True)

        try:
            args = tool.input_schema.model_validate(raw_args)
        except PydanticValidationError as exc:
            return ToolResult(error=f"Invalid arguments: {exc}", expected=True)

        if tool.required_roles - ctx.roles:
            return ToolResult(
                error="Not authorized for this organization", expected=True
            )

        try:
            return await tool.run(args, ctx)
        except CAMSException as exc:  # ValidationError, ConflictError, NotFoundError...
            # Real message, so the model can re-plan (shorten a window, etc.).
            return ToolResult(error=str(exc), expected=True)
        except Exception:
            logger.exception("Unexpected failure in tool %s", name)
            return ToolResult(error="Internal tool error", expected=False)


# Process-wide registry instance and self-registration decorator.
registry = ToolRegistry()


def register(cls: type[Tool]) -> type[Tool]:
    registry.register(cls)
    return cls
