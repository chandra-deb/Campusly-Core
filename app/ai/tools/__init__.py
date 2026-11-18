"""Tool package.

Importing this package imports every tool module once, which self-registers each
tool with the singleton registry via ``@register``. Adding a tool needs no edit
to the registry, provider or orchestrator: drop a new module here and import it.
"""

# noqa: F401 - imports are for their registration side effects.
from app.ai.tools import activities, attendance, drafts, registrations  # noqa: F401

from app.ai.tools.base import Tool, ToolResult  # noqa: F401
from app.ai.tools.registry import register, registry  # noqa: F401

__all__ = ["Tool", "ToolResult", "register", "registry"]
