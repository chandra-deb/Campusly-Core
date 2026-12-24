"""Unit and HTTP tests for messaging speech-to-text (POST /api/messaging/transcribe)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace
from typing import Any, Optional

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.ai.speech import (
    MAX_STT_PROMPT_CHARS,
    OpenAICompatTranscriptionProvider,
    TranscriptionRateLimitError,
    TranscriptionRejectedError,
    TranscriptionUnavailableError,
    close_stt_runtime,
    get_stt_provider,
    normalize_language,
    normalize_prompt,
    parse_retry_after,
    reset_stt_rate_limit,
    reset_stt_runtime,
    sniff_audio_format,
)
from app.api.endpoints.messaging import get_messaging_current_user
from app.core.config import Settings, settings
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.enums import UserType
from app.models.user import User
from pydantic import SecretStr


WEBM_BYTES = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\xf7\x81\x01"
MP4_M4A_BYTES = b"\x00\x00\x00\x18ftypM4A \x00\x00\x00\x00M4A isom"
HEIC_BYTES = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic"
WAV_BYTES = b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00"
OGG_BYTES = b"OggS\x00\x02\x00\x00\x00\x00\x00\x00"
FLAC_BYTES = b"fLaC\x00\x00\x00\x22\x10\x00\x10\x00"
MP3_ID3_BYTES = b"ID3\x03\x00\x00\x00\x00\x00\x21TIT2"
MP3_RAW_BYTES = b"\xff\xfb\x90\x64\x00\x00\x00\x00"
ADTS_AAC_BYTES = b"\xff\xf1\x50\x80\x00\x1f\xfc"


class RecordingSTTProvider:
    """In-memory stub TranscriptionProvider recording calls and supporting fault injection."""

    def __init__(self, outcome: Any = "  hello campusly  ") -> None:
        self.outcome = outcome
        self.calls: list[dict[str, Any]] = []

    async def transcribe(
        self,
        *,
        audio: bytes,
        filename: str,
        content_type: str,
        language: Optional[str] = None,
        prompt: Optional[str] = None,
    ) -> str:
        self.calls.append(
            {
                "audio": audio,
                "filename": filename,
                "content_type": content_type,
                "language": language,
                "prompt": prompt,
            }
        )
        if isinstance(self.outcome, Exception):
            raise self.outcome
        if callable(self.outcome):
            return self.outcome(len(self.calls))
        return str(self.outcome)

    async def aclose(self) -> None:
        return None


@pytest.fixture(autouse=True)
def _clean_stt_state(monkeypatch: pytest.MonkeyPatch):
    reset_stt_rate_limit()
    reset_stt_runtime()
    monkeypatch.setattr(settings, "MESSAGING_ENABLED", True)
    monkeypatch.setattr(settings, "STT_MAX_AUDIO_BYTES", 25 * 1024 * 1024)
    monkeypatch.setattr(settings, "STT_RATE_LIMIT_PER_MINUTE", 20)
    yield
    app.dependency_overrides.pop(get_messaging_current_user, None)
    app.dependency_overrides.pop(get_stt_provider, None)
    reset_stt_rate_limit()
    reset_stt_runtime()


def _override_user(user_id: str = "user-1") -> None:
    app.dependency_overrides[get_messaging_current_user] = lambda: SimpleNamespace(
        id=user_id,
        is_active=True,
    )


# ---------------------------------------------------------------------------
# Pure helper & config unit tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (WEBM_BYTES, ("audio/webm", "recording.webm")),
        (MP4_M4A_BYTES, ("audio/mp4", "recording.m4a")),
        (WAV_BYTES, ("audio/wav", "recording.wav")),
        (OGG_BYTES, ("audio/ogg", "recording.ogg")),
        (FLAC_BYTES, ("audio/flac", "recording.flac")),
        (MP3_ID3_BYTES, ("audio/mpeg", "recording.mp3")),
        (MP3_RAW_BYTES, ("audio/mpeg", "recording.mp3")),
        (HEIC_BYTES, None),
        (ADTS_AAC_BYTES, None),
        (b"not audio at all", None),
        (b"\x89PNG\r\n\x1a\n", None),
        (b"", None),
    ],
)
def test_sniff_audio_format(payload: bytes, expected: Optional[tuple[str, str]]):
    assert sniff_audio_format(payload) == expected


def test_normalize_language():
    assert normalize_language(None) is None
    assert normalize_language("") is None
    assert normalize_language("   ") is None
    assert normalize_language("auto") is None
    assert normalize_language("AUTO") is None
    assert normalize_language("en") == "en"
    assert normalize_language("ZH") == "zh"
    assert normalize_language("zh-CN") == "zh"
    assert normalize_language("en-US") == "en"
    with pytest.raises(ValueError):
        normalize_language("english-invalid")
    with pytest.raises(ValueError):
        normalize_language("en;rm -rf")


def test_normalize_prompt():
    assert normalize_prompt(None) is None
    assert normalize_prompt("   \n\t  ") is None
    assert normalize_prompt("  Campusly \n  Code   Sprint ") == "Campusly Code Sprint"
    long_prompt = "a" * (MAX_STT_PROMPT_CHARS + 50)
    assert len(normalize_prompt(long_prompt) or "") == MAX_STT_PROMPT_CHARS


def test_parse_retry_after():
    assert parse_retry_after(None) is None
    assert parse_retry_after("") is None
    assert parse_retry_after("12") == 12
    assert parse_retry_after("0") == 1
    assert parse_retry_after("9999") == 300
    future = datetime.now(timezone.utc) + timedelta(seconds=15)
    parsed = parse_retry_after(format_datetime(future, usegmt=True))
    assert parsed is not None and 10 <= parsed <= 20
    assert parse_retry_after("nonsense") is None


def test_stt_settings_empty_values_leave_stt_unconfigured():
    cfg = Settings(
        _env_file=None,
        STT_BASE_URL="",
        STT_API_KEY="",
        STT_MODEL="",
        STT_TIMEOUT_SECONDS="",
        STT_MAX_AUDIO_BYTES="",
        STT_RATE_LIMIT_PER_MINUTE="",
    )
    assert cfg.STT_BASE_URL is None
    assert cfg.STT_MODEL == "whisper-large-v3-turbo"
    assert cfg.STT_TIMEOUT_SECONDS == 30.0
    assert cfg.STT_MAX_AUDIO_BYTES == 25 * 1024 * 1024
    assert cfg.STT_RATE_LIMIT_PER_MINUTE == 20
    assert cfg.stt_configured is False

    configured = Settings(
        _env_file=None,
        STT_BASE_URL="https://api.groq.com/openai/v1/",
        STT_MODEL="whisper-large-v3-turbo",
    )
    assert configured.STT_BASE_URL == "https://api.groq.com/openai/v1"
    assert configured.stt_configured is True

    with pytest.raises(ValueError):
        Settings(_env_file=None, STT_BASE_URL="ftp://invalid.example")


# ---------------------------------------------------------------------------
# Provider wire format & error mapping tests (no network)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_provider_transcribe_wire_format_and_headers():
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, text="  When does Code Sprint start?  \n")

    provider = OpenAICompatTranscriptionProvider(
        base_url="https://stt.example.test/openai/v1/",
        api_key="server-secret-key",
        model="whisper-large-v3-turbo",
        timeout=15.0,
        transport=httpx.MockTransport(handler),
    )
    try:
        transcript = await provider.transcribe(
            audio=WEBM_BYTES,
            filename="recording.webm",
            content_type="audio/webm",
            language="en",
            prompt="Campusly " + ("x" * 300),
        )
    finally:
        await provider.aclose()

    assert transcript == "When does Code Sprint start?"
    assert len(captured) == 1
    req = captured[0]
    assert req.method == "POST"
    assert str(req.url) == "https://stt.example.test/openai/v1/audio/transcriptions"
    assert req.headers["authorization"] == "Bearer server-secret-key"
    body = req.content
    assert b'name="model"' in body and b"whisper-large-v3-turbo" in body
    assert b'name="response_format"' in body and b"\r\n\r\ntext\r\n" in body
    assert b'name="language"' in body and b"\r\n\r\nen\r\n" in body
    assert b'name="prompt"' in body
    assert b'filename="recording.webm"' in body
    assert b"Content-Type: audio/webm" in body
    assert WEBM_BYTES in body
    assert ("x" * 250).encode("ascii") not in body


@pytest.mark.asyncio
async def test_provider_handles_json_wrapped_transcript_response():
    provider = OpenAICompatTranscriptionProvider(
        base_url="https://stt.example.test/v1",
        api_key="k",
        model="whisper-large-v3-turbo",
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(200, json={"text": "  JSON transcript fallback  "})
        ),
    )
    try:
        transcript = await provider.transcribe(
            audio=WEBM_BYTES,
            filename="recording.webm",
            content_type="audio/webm",
        )
    finally:
        await provider.aclose()
    assert transcript == "JSON transcript fallback"


@pytest.mark.asyncio
async def test_provider_maps_upstream_errors_and_retry_after():
    async def run_with_handler(handler):
        provider = OpenAICompatTranscriptionProvider(
            base_url="https://stt.example.test/v1",
            api_key="k",
            model="whisper-large-v3-turbo",
            transport=httpx.MockTransport(handler),
        )
        try:
            return await provider.transcribe(
                audio=WEBM_BYTES,
                filename="recording.webm",
                content_type="audio/webm",
            )
        finally:
            await provider.aclose()

    with pytest.raises(TranscriptionRateLimitError) as rl_exc:
        await run_with_handler(
            lambda _req: httpx.Response(429, text="slow down", headers={"Retry-After": "17"})
        )
    assert rl_exc.value.retry_after == 17

    with pytest.raises(TranscriptionUnavailableError):
        await run_with_handler(lambda _req: httpx.Response(503, text="upstream down"))

    with pytest.raises(TranscriptionUnavailableError):
        await run_with_handler(lambda _req: httpx.Response(403, text='{"error":{"message":"Forbidden"}}'))

    with pytest.raises(TranscriptionUnavailableError):
        await run_with_handler(lambda _req: httpx.Response(401, text="invalid api key"))

    with pytest.raises(TranscriptionUnavailableError):
        def raise_timeout(_req: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out")

        await run_with_handler(raise_timeout)

    with pytest.raises(TranscriptionRejectedError) as rej_exc:
        await run_with_handler(lambda _req: httpx.Response(400, text="internal secret vendor detail"))
    assert "internal secret" not in str(rej_exc.value)


# ---------------------------------------------------------------------------
# FastAPI endpoint tests (POST /api/messaging/transcribe)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_transcribe_endpoint_requires_auth():
    app.dependency_overrides[get_stt_provider] = lambda: RecordingSTTProvider()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("recording.webm", WEBM_BYTES, "audio/webm")},
        )
    assert resp.status_code in (401, 403)
    assert resp.headers.get("cache-control") == "no-store"


@pytest.mark.asyncio
async def test_transcribe_endpoint_fails_closed_when_messaging_or_stt_disabled(
    monkeypatch: pytest.MonkeyPatch,
):
    _override_user()
    app.dependency_overrides[get_stt_provider] = lambda: None

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp_no_stt = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("recording.webm", WEBM_BYTES, "audio/webm")},
        )
        assert resp_no_stt.status_code == 503
        assert resp_no_stt.headers.get("cache-control") == "no-store"
        assert resp_no_stt.json()["error"] == "Transcription Unavailable"

        monkeypatch.setattr(settings, "MESSAGING_ENABLED", False)
        resp_no_msg = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("recording.webm", WEBM_BYTES, "audio/webm")},
        )
        assert resp_no_msg.status_code == 503
        assert resp_no_msg.headers.get("cache-control") == "no-store"


@pytest.mark.asyncio
async def test_transcribe_endpoint_sniffs_formats_normalizes_params_and_ignores_client_model():
    _override_user()
    stub = RecordingSTTProvider("  Meet at Room 302  ")
    app.dependency_overrides[get_stt_provider] = lambda: stub

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Safari M4A uploaded with a wrong .webm extension and spoofed text/plain MIME
        resp_m4a = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("evil/../recording.webm", MP4_M4A_BYTES, "text/plain")},
            data={
                "model": "client-ignored-model",
                "response_format": "verbose_json",
                "language": "zh-CN",
                "prompt": "  Campusly\nCode Sprint  ",
            },
        )
        # Android MP3
        resp_mp3 = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("voice.tmp", MP3_RAW_BYTES, "application/octet-stream")},
            data={"language": "auto"},
        )

    assert resp_m4a.status_code == 200
    assert resp_m4a.headers.get("cache-control") == "no-store"
    assert resp_m4a.json() == {"transcript": "Meet at Room 302"}
    assert stub.calls[0]["filename"] == "recording.m4a"
    assert stub.calls[0]["content_type"] == "audio/mp4"
    assert stub.calls[0]["language"] == "zh"
    assert stub.calls[0]["prompt"] == "Campusly Code Sprint"

    assert resp_mp3.status_code == 200
    assert stub.calls[1]["filename"] == "recording.mp3"
    assert stub.calls[1]["content_type"] == "audio/mpeg"
    assert stub.calls[1]["language"] is None


@pytest.mark.asyncio
async def test_transcribe_endpoint_validates_missing_empty_oversized_non_audio_and_language(
    monkeypatch: pytest.MonkeyPatch,
):
    _override_user()
    stub = RecordingSTTProvider("ok")
    app.dependency_overrides[get_stt_provider] = lambda: stub
    monkeypatch.setattr(settings, "STT_MAX_AUDIO_BYTES", 32)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_missing = await client.post("/api/messaging/transcribe")
        assert r_missing.status_code == 400
        assert "missing or empty" in r_missing.json()["message"].lower()

        r_empty = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("recording.webm", b"", "audio/webm")},
        )
        assert r_empty.status_code == 400

        r_big = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("recording.webm", WEBM_BYTES + (b"\x00" * 40), "audio/webm")},
        )
        assert r_big.status_code == 413
        assert r_big.json()["error"] == "Payload Too Large"

        r_text = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("recording.webm", b"plain text", "audio/webm")},
        )
        assert r_text.status_code == 400
        assert "unsupported audio" in r_text.json()["message"].lower()

        r_heic = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("recording.m4a", HEIC_BYTES, "audio/mp4")},
        )
        assert r_heic.status_code == 400

        r_lang = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("recording.webm", WEBM_BYTES, "audio/webm")},
            data={"language": "invalid_lang_123"},
        )
        assert r_lang.status_code == 400
        assert "language" in r_lang.json()["message"].lower()

    assert stub.calls == []


@pytest.mark.asyncio
async def test_transcribe_endpoint_maps_provider_failures_and_supports_stateless_retry():
    _override_user()
    attempt_state = {"count": 0}

    def flaky(_n: int) -> str:
        attempt_state["count"] += 1
        if attempt_state["count"] == 1:
            raise TranscriptionUnavailableError("Transcription service unavailable")
        return "Recovered transcript"

    stub = RecordingSTTProvider(flaky)
    app.dependency_overrides[get_stt_provider] = lambda: stub

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("recording.webm", WEBM_BYTES, "audio/webm")},
        )
        assert first.status_code == 502
        assert first.headers.get("cache-control") == "no-store"

        second = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("recording.webm", WEBM_BYTES, "audio/webm")},
        )
        assert second.status_code == 200
        assert second.json() == {"transcript": "Recovered transcript"}

        app.dependency_overrides[get_stt_provider] = lambda: RecordingSTTProvider(
            TranscriptionRateLimitError("Rate limited, please try again shortly", retry_after=9)
        )
        rl = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("recording.webm", WEBM_BYTES, "audio/webm")},
        )
        assert rl.status_code == 429
        assert rl.headers.get("retry-after") == "9"
        assert rl.json()["details"]["retry_after"] == 9

        app.dependency_overrides[get_stt_provider] = lambda: RecordingSTTProvider(
            TranscriptionRejectedError("Transcription failed")
        )
        rej = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("recording.webm", WEBM_BYTES, "audio/webm")},
        )
        assert rej.status_code == 400
        assert rej.json()["error"] == "Transcription Failed"


@pytest.mark.asyncio
async def test_transcribe_endpoint_enforces_per_user_rate_limit(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "STT_RATE_LIMIT_PER_MINUTE", 2)
    stub = RecordingSTTProvider("ok")
    app.dependency_overrides[get_stt_provider] = lambda: stub

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        _override_user("user-a")
        r1 = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("recording.webm", WEBM_BYTES, "audio/webm")},
        )
        r2 = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("recording.webm", WEBM_BYTES, "audio/webm")},
        )
        r3 = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("recording.webm", WEBM_BYTES, "audio/webm")},
        )
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r3.status_code == 429
        assert int(r3.headers["retry-after"]) >= 1
        assert r3.headers.get("cache-control") == "no-store"

        # Separate user has an independent bucket
        _override_user("user-b")
        r4 = await client.post(
            "/api/messaging/transcribe",
            files={"file": ("recording.webm", WEBM_BYTES, "audio/webm")},
        )
        assert r4.status_code == 200


@pytest.mark.asyncio
async def test_stt_runtime_caches_reloads_on_config_change_and_closes(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(settings, "STT_BASE_URL", None)
    assert get_stt_provider() is None

    monkeypatch.setattr(settings, "STT_BASE_URL", "https://stt-a.example.test/v1")
    monkeypatch.setattr(settings, "STT_API_KEY", SecretStr("key-a"))
    monkeypatch.setattr(settings, "STT_MODEL", "whisper-large-v3-turbo")
    first = get_stt_provider()
    assert first is not None
    assert get_stt_provider() is first

    monkeypatch.setattr(settings, "STT_BASE_URL", "https://stt-b.example.test/v1")
    second = get_stt_provider()
    assert second is not None
    assert second is not first

    await close_stt_runtime()
    monkeypatch.setattr(settings, "STT_BASE_URL", None)
    assert get_stt_provider() is None


@pytest.mark.asyncio
async def test_transcribe_endpoint_verifies_real_user_session_and_rejects_inactive(db_session):
    active_user = User(
        id="stt-active-user",
        email="stt_active@nuist.edu.cn",
        password_hash=hash_password("Pass1234!"),
        name="STT Active",
        user_type=UserType.STUDENT,
        is_active=True,
    )
    inactive_user = User(
        id="stt-inactive-user",
        email="stt_inactive@nuist.edu.cn",
        password_hash=hash_password("Pass1234!"),
        name="STT Inactive",
        user_type=UserType.STUDENT,
        is_active=False,
    )
    db_session.add(active_user)
    db_session.add(inactive_user)
    await db_session.commit()

    stub = RecordingSTTProvider("Authenticated transcript")
    app.dependency_overrides[get_stt_provider] = lambda: stub

    active_token = create_access_token({"sub": active_user.id})
    inactive_token = create_access_token({"sub": inactive_user.id})

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        ok = await client.post(
            "/api/messaging/transcribe",
            headers={"Authorization": f"Bearer {active_token}"},
            files={"file": ("recording.webm", WEBM_BYTES, "audio/webm")},
        )
        assert ok.status_code == 200
        assert ok.json() == {"transcript": "Authenticated transcript"}

        denied = await client.post(
            "/api/messaging/transcribe",
            headers={"Authorization": f"Bearer {inactive_token}"},
            files={"file": ("recording.webm", WEBM_BYTES, "audio/webm")},
        )
        assert denied.status_code == 401
        assert denied.headers.get("cache-control") == "no-store"

