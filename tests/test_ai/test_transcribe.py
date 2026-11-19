"""POST /api/ai/transcribe: validation, error mapping, stateless retry."""

from app.ai.api import routes as ai_routes
from app.ai.errors import (
    TranscriptionRateLimitError,
    TranscriptionRejectedError,
    TranscriptionUnavailableError,
)

# Minimal RIFF/WAVE header. Magic bytes are what the endpoint trusts, not the
# .webm filename or the Content-Type header the browser sends.
WAV_BYTES = b"RIFF" + b"\x24\x00\x00\x00" + b"WAVE" + b"fmt " + b"\x00" * 28


class StubSTTProvider:
    def __init__(self, transcript="", error=None):
        self.transcript = transcript
        self.error = error
        self.calls = []

    async def transcribe(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.transcript


def _post(client, token, files=None, data=None):
    return client.post(
        "/api/ai/transcribe",
        headers={"Authorization": f"Bearer {token}"},
        files=files,
        data=data,
    )


async def test_transcribe_returns_json_transcript(client, student_token, monkeypatch):
    stub = StubSTTProvider("  You have three activities this week. \n")
    monkeypatch.setattr(ai_routes, "stt_provider", stub)

    response = await _post(
        client,
        student_token,
        files={"file": ("recording.webm", WAV_BYTES, "audio/webm;codecs=opus")},
        data={
            "model": "whisper-large-v3-turbo",
            "response_format": "json",  # accepted but ignored upstream
            "language": "en",
            "prompt": "Campusly",
        },
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"transcript": "You have three activities this week."}
    call = stub.calls[0]
    assert call["audio"] == WAV_BYTES
    assert call["content_type"] == "audio/wav"  # sniffed, not the declared webm
    assert call["language"] == "en"
    assert call["prompt"] == "Campusly"


async def test_missing_file_is_400_not_422(client, student_token):
    response = await _post(client, student_token)
    assert response.status_code == 400
    assert response.json()["message"] == "Audio file is missing or empty"


async def test_empty_file_is_400(client, student_token):
    response = await _post(
        client,
        student_token,
        files={"file": ("recording.webm", b"", "audio/webm")},
    )
    assert response.status_code == 400
    assert response.json()["message"] == "Audio file is missing or empty"


async def test_oversized_file_is_413(client, student_token, monkeypatch):
    monkeypatch.setattr(ai_routes.settings, "STT_MAX_AUDIO_BYTES", 8)
    response = await _post(
        client,
        student_token,
        files={"file": ("recording.webm", WAV_BYTES, "audio/webm")},
    )
    assert response.status_code == 413
    assert response.json()["message"] == "Audio file too large"


async def test_non_audio_bytes_are_rejected(client, student_token):
    response = await _post(
        client,
        student_token,
        files={"file": ("recording.webm", b"not audio at all", "audio/webm")},
    )
    assert response.status_code == 400
    assert response.json()["message"] == "Unsupported audio type"


async def test_upstream_failures_map_to_statuses(client, student_token, monkeypatch):
    cases = [
        (TranscriptionRateLimitError("Rate limited, please try again shortly"), 429),
        (TranscriptionUnavailableError("Transcription service unavailable"), 502),
        (TranscriptionRejectedError("Transcription failed"), 400),
    ]
    for error, expected_status in cases:
        stub = StubSTTProvider(error=error)
        monkeypatch.setattr(ai_routes, "stt_provider", stub)
        response = await _post(
            client,
            student_token,
            files={"file": ("recording.webm", WAV_BYTES, "audio/webm")},
        )
        assert response.status_code == expected_status, response.text
        assert response.json()["message"] == str(error)


async def test_transcribe_requires_auth(client):
    response = await client.post(
        "/api/ai/transcribe",
        files={"file": ("recording.webm", WAV_BYTES, "audio/webm")},
    )
    assert response.status_code in (401, 403)


async def test_retry_reuploads_same_bytes_with_no_server_state(
    client, student_token, monkeypatch
):
    """Two uploads of one recording are two independent provider calls."""
    stub = StubSTTProvider("Same transcript both times.")
    monkeypatch.setattr(ai_routes, "stt_provider", stub)
    files = {"file": ("recording.webm", WAV_BYTES, "audio/webm")}

    first = await _post(client, student_token, files=files)
    second = await _post(client, student_token, files=files)

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert len(stub.calls) == 2
    assert stub.calls[0]["audio"] == stub.calls[1]["audio"] == WAV_BYTES
