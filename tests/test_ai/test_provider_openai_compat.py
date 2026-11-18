"""Offline compatibility test for the TokenHub/Tencent MaaS OpenAI-compatible API.

The provider docs use ``OpenAI(base_url='.../v1', ...)``. The official SDK turns
that into POST ``.../v1/chat/completions`` with Bearer auth — the same request
``OpenAICompatProvider`` builds with plain httpx. This test proves the wire
format without making a network call.
"""

import json

import httpx

from app.ai.providers import openai_compat
from app.ai.providers.base import Message, ToolCall, ToolSpec
from app.ai.providers.openai_compat import OpenAICompatProvider


BASE_URL = "https://tokenhub-intl.tencentcloudmaas.com/v1"
API_KEY = "my_api_key"
MODEL = "deepseek/deepseek-flash"


def _patch_transport(monkeypatch, handler):
    """Route the provider's httpx client through an in-memory transport."""
    original = httpx.AsyncClient

    def factory(**kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return original(**kwargs)

    monkeypatch.setattr(openai_compat.httpx, "AsyncClient", factory)


async def test_request_matches_openai_sdk_wire_format(monkeypatch):
    captured = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "list_activities",
                                        "arguments": "{}",
                                    },
                                }
                            ],
                        }
                    }
                ]
            },
        )

    _patch_transport(monkeypatch, handler)
    provider = OpenAICompatProvider(
        base_url=BASE_URL, api_key=API_KEY, model=MODEL, timeout=30
    )

    response = await provider.chat(
        [Message(role="user", content="Hello, please introduce yourself")],
        [
            ToolSpec(
                name="list_activities",
                description="List activities",
                parameters={
                    "type": "object",
                    "properties": {"limit": {"type": "integer"}},
                },
            )
        ],
    )

    request = captured[0]
    assert request.method == "POST"
    assert str(request.url) == f"{BASE_URL}/chat/completions"
    assert request.headers["Authorization"] == f"Bearer {API_KEY}"
    body = json.loads(request.content)
    assert body["model"] == MODEL
    assert body["messages"] == [
        {"role": "user", "content": "Hello, please introduce yourself"}
    ]
    assert body["tools"][0]["function"]["name"] == "list_activities"

    assert response.text is None
    assert response.tool_calls == [
        ToolCall(id="call_1", name="list_activities", arguments={})
    ]


async def test_trailing_slash_in_base_url_and_plain_text_response(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == f"{BASE_URL}/chat/completions"
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Hi, I am Campusly."}}]},
        )

    _patch_transport(monkeypatch, handler)
    provider = OpenAICompatProvider(
        base_url=BASE_URL + "/", api_key=API_KEY, model=MODEL
    )
    response = await provider.chat([Message(role="user", content="hi")], [])
    assert response.text == "Hi, I am Campusly."
    assert response.tool_calls == []
