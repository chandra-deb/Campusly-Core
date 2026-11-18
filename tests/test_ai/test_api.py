"""POST /api/ai/chat: DI context, client-managed history, no server state."""

from app.ai import orchestrator
from app.ai.providers.base import ModelResponse, ToolCall


class ScriptedProvider:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def chat(self, messages, tools):
        self.calls.append(messages)
        return self.responses.pop(0)


async def test_chat_endpoint_builds_context_from_di(client, president_env, monkeypatch):
    stub = ScriptedProvider([ModelResponse(text="Authenticated and scoped.")])
    monkeypatch.setattr(orchestrator, "provider", stub)

    response = await client.post(
        "/api/ai/chat",
        params={"org_id": president_env.org.id},
        headers={"Authorization": f"Bearer {president_env.token}"},
        json={"text": "hello", "history": []},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["response"] == "Authenticated and scoped."
    assert body["request_id"]
    prompt = stub.calls[0][0].content
    assert str(president_env.org.id) in prompt
    assert president_env.ctx.user_id in prompt


async def test_chat_requires_president_of_org(client, president_env, monkeypatch):
    monkeypatch.setattr(
        orchestrator,
        "provider",
        ScriptedProvider([ModelResponse(text="should not happen")]),
    )
    response = await client.post(
        "/api/ai/chat",
        params={"org_id": president_env.org.id + 9999},
        headers={"Authorization": f"Bearer {president_env.token}"},
        json={"text": "hello"},
    )
    assert response.status_code in (403, 404)


async def test_client_history_replays_without_reexecuting_tool(
    client, president_env, monkeypatch
):
    from app.ai.tools import registry

    original_execute = registry.execute
    executions = []

    async def counting_execute(name, raw_args, ctx):
        executions.append(name)
        return await original_execute(name, raw_args, ctx)

    monkeypatch.setattr(registry, "execute", counting_execute)

    first_turn = ScriptedProvider(
        [
            ModelResponse(
                text=None,
                tool_calls=[
                    ToolCall(id="call-1", name="list_activities", arguments={})
                ],
            ),
            ModelResponse(text="I checked your activities."),
        ]
    )
    monkeypatch.setattr(orchestrator, "provider", first_turn)

    headers = {"Authorization": f"Bearer {president_env.token}"}
    first = await client.post(
        "/api/ai/chat",
        params={"org_id": president_env.org.id},
        headers=headers,
        json={"text": "what activities do I have?", "history": []},
    )
    assert first.status_code == 200, first.text
    assert first.json()["response"] == "I checked your activities."
    assert executions == ["list_activities"]

    # The client sends the full prior transcript, including the tool pair.
    history = [
        {"role": "user", "content": "what activities do I have?"},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call-1",
                    "name": "list_activities",
                    "arguments": {},
                }
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "call-1",
            "name": "list_activities",
            "content": '{"data": {"activities": []}, "error": null, "expected": false}',
        },
        {"role": "assistant", "content": "I checked your activities."},
    ]
    second_turn = ScriptedProvider([ModelResponse(text="Still none — confirmed.")])
    monkeypatch.setattr(orchestrator, "provider", second_turn)

    second = await client.post(
        "/api/ai/chat",
        params={"org_id": president_env.org.id},
        headers=headers,
        json={"text": "are you sure?", "history": history},
    )
    assert second.status_code == 200, second.text
    assert second.json()["response"] == "Still none — confirmed."

    # The tool was not run again: the replayed tool message was trusted.
    assert executions == ["list_activities"]
    replayed = second_turn.calls[0]
    assert any(m.role == "tool" and m.tool_call_id == "call-1" for m in replayed)
    assert any(m.role == "assistant" and m.tool_calls for m in replayed)


async def test_chat_rejects_empty_text(client, president_env):
    response = await client.post(
        "/api/ai/chat",
        params={"org_id": president_env.org.id},
        headers={"Authorization": f"Bearer {president_env.token}"},
        json={"text": ""},
    )
    assert response.status_code == 422
