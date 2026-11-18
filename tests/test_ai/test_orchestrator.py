"""Orchestrator loop with a stub provider — no network calls."""

from app.ai import orchestrator
from app.ai.providers.base import Message, ModelResponse, ToolCall
from app.ai.tools import registry


class ScriptedProvider:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def chat(self, messages, tools):
        self.calls.append((messages, tools))
        if not self.responses:
            raise AssertionError("Provider called more often than scripted")
        return self.responses.pop(0)


async def test_handle_returns_text_without_tools(president_env, monkeypatch):
    stub = ScriptedProvider([ModelResponse(text="Hello there")])
    monkeypatch.setattr(orchestrator, "provider", stub)

    answer = await orchestrator.handle("hi", president_env.ctx)

    assert answer == "Hello there"
    assert len(stub.calls) == 1
    messages, specs = stub.calls[0]
    assert messages[0].role == "system"
    assert messages[-1] == Message(role="user", content="hi")
    assert {spec.name for spec in specs} == set(registry._tools)


async def test_tool_result_is_appended_and_model_can_replan(president_env, monkeypatch):
    stub = ScriptedProvider(
        [
            ModelResponse(
                text=None,
                tool_calls=[
                    ToolCall(id="call-1", name="list_activities", arguments={})
                ],
            ),
            ModelResponse(text="You have no activities yet."),
        ]
    )
    monkeypatch.setattr(orchestrator, "provider", stub)

    answer = await orchestrator.handle("list my activities", president_env.ctx)

    assert answer == "You have no activities yet."
    assert len(stub.calls) == 2
    second_messages = stub.calls[1][0]
    assistant_calls = [
        m for m in second_messages if m.role == "assistant" and m.tool_calls
    ]
    assert len(assistant_calls) == 1
    assert assistant_calls[0].tool_calls[0].id == "call-1"
    tool_messages = [m for m in second_messages if m.role == "tool"]
    assert len(tool_messages) == 1
    assert tool_messages[0].tool_call_id == "call-1"
    assert '"expected": false' in tool_messages[0].content


async def test_loop_stops_after_max_iterations(president_env, monkeypatch):
    from app.ai.config import settings as ai_settings

    monkeypatch.setattr(ai_settings, "AI_MAX_ITERATIONS", 2)
    stub = ScriptedProvider(
        [
            ModelResponse(
                text=None,
                tool_calls=[ToolCall(id=f"c{i}", name="list_activities", arguments={})],
            )
            for i in range(2)
        ]
    )
    monkeypatch.setattr(orchestrator, "provider", stub)

    answer = await orchestrator.handle("loop", president_env.ctx)
    assert answer == "Unable to complete the request."
    assert len(stub.calls) == 2


def test_large_tool_result_is_compacted_but_errors_preserved():
    from app.ai.tools.base import ToolResult

    big = ToolResult(
        data={
            "activities": [
                {"id": i, "title": "x" * 500, "status": "DRAFT", "blob": "y" * 500}
                for i in range(100)
            ]
        },
        error="Window overlaps an existing window",
        expected=True,
    )
    message = orchestrator.tool_result_message("call-1", big)
    assert len(message.content) < orchestrator.MAX_TOOL_RESULT_CHARS
    assert '"compacted": true' in message.content
    assert '"activities"' in message.content
    assert '"count": 100' in message.content
    assert "Window overlaps an existing window" in message.content


async def test_provider_failure_returns_safe_message_not_exception(
    president_env, monkeypatch, caplog
):
    class FailingProvider:
        async def chat(self, messages, tools):
            raise RuntimeError("AI_API_KEY=super-secret-value rejected")

    monkeypatch.setattr(orchestrator, "provider", FailingProvider())
    with caplog.at_level("ERROR"):
        answer = await orchestrator.handle("hi", president_env.ctx)

    assert "AI provider is unavailable" in answer
    assert "super-secret-value" not in answer
    assert "AI provider call failed" in caplog.text


async def test_provider_http_error_reports_status(president_env, monkeypatch):
    import httpx

    class QuotaProvider:
        async def chat(self, messages, tools):
            request = httpx.Request("POST", "https://provider.test/v1/chat/completions")
            response = httpx.Response(402, request=request, json={"error": "secret detail"})
            raise httpx.HTTPStatusError("402", request=request, response=response)

    monkeypatch.setattr(orchestrator, "provider", QuotaProvider())
    answer = await orchestrator.handle("hi", president_env.ctx)
    assert "HTTP 402" in answer and "Payment Required" in answer
    assert "secret detail" not in answer


def test_system_prompt_uses_live_context(president_env):
    prompt = orchestrator.system_prompt(president_env.ctx)
    assert str(president_env.org.id) in prompt.content
    assert "PRESIDENT" in prompt.content
    assert "publishing" in prompt.content.lower()
