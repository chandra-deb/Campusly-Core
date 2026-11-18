"""Registry auto-discovery, allow-listing and error translation."""

from dataclasses import replace

from pydantic import BaseModel

from app.ai.tools import registry
from app.ai.tools.base import ToolResult


def test_tools_are_auto_discovered():
    expected = {
        "list_activities",
        "get_activity",
        "get_current_activity",
        "create_activity_draft",
        "create_attendance_window",
        "get_registration_summary",
    }
    assert expected <= set(registry._tools)


def test_specs_include_only_allowed_tools_for_role(president_env, monkeypatch):
    from app.ai.config import settings as ai_settings

    monkeypatch.setattr(ai_settings, "AI_ENABLED_TOOLS", ["list_activities"])
    specs = registry.specs_for(president_env.ctx)
    assert [spec.name for spec in specs] == ["list_activities"]

    # A context without PRESIDENT sees no tools.
    no_role_ctx = replace(president_env.ctx, roles=frozenset())
    assert registry.specs_for(no_role_ctx) == []
    assert "org_id" not in specs[0].parameters["properties"]


async def test_unknown_tool_is_expected_error(president_env):
    result = await registry.execute("does_not_exist", {}, president_env.ctx)
    assert result == ToolResult(error="Unknown tool: does_not_exist", expected=True)


async def test_invalid_arguments_are_expected_error(president_env):
    result = await registry.execute(
        "create_activity_draft", {"title": "x"}, president_env.ctx
    )
    assert result.expected is True
    assert "Invalid arguments" in result.error


async def test_unauthorized_role_is_expected_error(president_env):
    ctx = replace(president_env.ctx, roles=frozenset())
    result = await registry.execute("list_activities", {}, ctx)
    assert result.expected is True
    assert "Not authorized" in result.error


async def test_service_validation_error_is_translated(president_env):
    result = await registry.execute(
        "get_registration_summary", {"activity_id": 999999}, president_env.ctx
    )
    assert result.expected is True
    assert "not found in organization" in result.error


async def test_unexpected_error_is_logged_and_generic(caplog, president_env):
    class EchoInput(BaseModel):
        value: str

    class BrokenTool:
        name = "broken_tool"
        description = "Always fails unexpectedly."
        input_schema = EchoInput
        required_roles = frozenset({"PRESIDENT"})

        async def run(self, args, ctx):
            raise ValueError("sensitive internal detail")

    registry.register(BrokenTool)
    try:
        with caplog.at_level("ERROR"):
            result = await registry.execute(
                "broken_tool", {"value": "hi"}, president_env.ctx
            )
        assert result.expected is False
        assert result.error == "Internal tool error"
        assert "sensitive internal detail" not in result.error
        assert "Unexpected failure in tool broken_tool" in caplog.text
    finally:
        registry._tools.pop("broken_tool", None)


async def test_adding_a_tool_needs_no_registry_or_orchestrator_edits(president_env):
    """A new @register tool becomes visible and executable automatically."""

    class EchoInput(BaseModel):
        value: str

    class EchoTool:
        name = "echo_tool"
        description = "Echo a value."
        input_schema = EchoInput
        required_roles = frozenset({"PRESIDENT"})

        async def run(self, args, ctx):
            return ToolResult(data={"echo": args.value})

    registry.register(EchoTool)
    try:
        names = [spec.name for spec in registry.specs_for(president_env.ctx)]
        assert "echo_tool" in names
        result = await registry.execute(
            "echo_tool", {"value": "hello"}, president_env.ctx
        )
        assert result.data == {"echo": "hello"}
        assert result.expected is False
    finally:
        registry._tools.pop("echo_tool", None)
