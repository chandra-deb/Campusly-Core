"""Offline wire-format test for STT uploads (no network)."""

import httpx
import pytest

from app.ai.errors import (
    TranscriptionRateLimitError,
    TranscriptionRejectedError,
    TranscriptionUnavailableError,
)
from app.ai.providers import openai_compat
from app.ai.providers.openai_compat import OpenAICompatProvider

BASE_URL = "https://api.groq.com/openai/v1"
API_KEY = "server_side_api_key"
MODEL = "whisper-large-v3-turbo"
WAV_BYTES = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 28


def _patch_transport(monkeypatch, handler):
    original = httpx.AsyncClient

    def factory(**kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return original(**kwargs)

    monkeypatch.setattr(openai_compat.httpx, "AsyncClient", factory)


def _provider():
    return OpenAICompatProvider(
        base_url=BASE_URL, api_key=API_KEY, model=MODEL, timeout=30
    )


async def test_transcribe_wire_format(monkeypatch):
    captured = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, text="  You have three activities. \n")

    _patch_transport(monkeypatch, handler)
    transcript = await _provider().transcribe(
        audio=WAV_BYTES,
        filename="recording.webm",
        content_type="audio/wav",
        language="en",
        prompt="Campusly",
    )

    assert transcript == "You have three activities."
    request = captured[0]
    assert request.method == "POST"
    assert str(request.url) == f"{BASE_URL}/audio/transcriptions"
    assert request.headers["Authorization"] == f"Bearer {API_KEY}"

    body = request.content.decode("latin-1")
    # The file is a real file part; model/response_format/language/prompt are
    # plain form fields. Passing raw strings here would make Groq see files.
    assert 'name="file"; filename="recording.webm"' in body
    assert "audio/wav" in body
    assert 'Content-Disposition: form-data; name="model"' in body
    assert 'name="model"; filename=' not in body
    assert 'Content-Disposition: form-data; name="response_format"' in body
    assert "whisper-large-v3-turbo" in body
    assert "\r\ntext\r\n" in body  # forced even if the caller asked otherwise
    assert 'Content-Disposition: form-data; name="language"' in body
    assert "\r\nen\r\n" in body
    assert 'Content-Disposition: form-data; name="prompt"' in body
    assert "\r\nCampusly\r\n" in body


@pytest.mark.parametrize(
    "status, expected_error",
    [
        (429, TranscriptionRateLimitError),
        (503, TranscriptionUnavailableError),
        (400, TranscriptionRejectedError),
    ],
)
async def test_upstream_status_mapping(monkeypatch, status, expected_error):
    _patch_transport(
        monkeypatch,
        lambda request: httpx.Response(status, text='{"error": "internal detail"}'),
    )
    with pytest.raises(expected_error):
        await _provider().transcribe(
            audio=WAV_BYTES, filename="recording.webm", content_type="audio/wav"
        )


async def test_transport_failure_maps_to_unavailable(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route to host", request=request)

    _patch_transport(monkeypatch, handler)
    with pytest.raises(TranscriptionUnavailableError):
        await _provider().transcribe(
            audio=WAV_BYTES, filename="recording.webm", content_type="audio/wav"
        )
