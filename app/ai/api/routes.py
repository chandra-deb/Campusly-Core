"""POST /ai/chat and POST /ai/transcribe: no server-side state."""

from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.ai.config import settings
from app.ai.context import AIRequestContext
from app.ai.errors import (
    TranscriptionRateLimitError,
    TranscriptionRejectedError,
    TranscriptionUnavailableError,
)
from app.ai.orchestrator import handle
from app.ai.providers.base import Message
from app.ai.providers.factory import build_stt_provider
from app.api.dependencies.auth import get_current_user
from app.api.exception_handlers import create_exception_response
from app.models.user import User

router = APIRouter(prefix="/ai", tags=["AI"])

# Module-level seam: tests swap in a stub provider, just like orchestrator.provider.
stt_provider = build_stt_provider(settings)

ALLOWED_AUDIO_TYPES = {
    "audio/flac",
    "audio/mpeg",
    "audio/mp4",
    "audio/mpga",
    "audio/m4a",
    "audio/ogg",
    "audio/wav",
    "audio/x-wav",
    "audio/webm",
}


class ChatRequest(BaseModel):
    text: str = Field(..., min_length=1)
    history: list[Message] = Field(default_factory=list)


class ChatResponse(BaseModel):
    response: str
    request_id: str


class TranscribeResponse(BaseModel):
    transcript: str


def _error(status_code: int, error_type: str, message: str) -> JSONResponse:
    """Use the project's standard JSON error envelope for this endpoint too."""
    return create_exception_response(status_code, error_type, Exception(message))


def _sniffed_audio_type(data: bytes) -> str | None:
    """Recognize audio by magic bytes, not by the untrusted ``.webm`` filename."""
    if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        return "audio/wav"
    if data.startswith(b"\x1a\x45\xdf\xa3"):  # EBML / WebM (Chrome)
        return "audio/webm"
    if len(data) >= 12 and data[4:8] == b"ftyp":  # MP4 / M4A (Safari)
        return "audio/mp4"
    if data.startswith(b"OggS"):
        return "audio/ogg"
    if data.startswith(b"fLaC"):
        return "audio/flac"
    if data.startswith(b"ID3") or (
        len(data) >= 2 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0
    ):
        return "audio/mpeg"
    return None


def _audio_content_type(data: bytes) -> str | None:
    """Classify from magic bytes only; the declared type / filename is untrusted."""
    sniffed = _sniffed_audio_type(data)
    return sniffed if sniffed in ALLOWED_AUDIO_TYPES else None


@router.post("/chat")
async def chat(
    payload: ChatRequest,
    ctx: AIRequestContext = Depends(AIRequestContext.from_request),
) -> ChatResponse:
    reply = await handle(payload.text, ctx, payload.history)
    return ChatResponse(response=reply, request_id=ctx.request_id)


@router.post("/transcribe", response_model=TranscribeResponse)
async def transcribe(
    current_user: Annotated[User, Depends(get_current_user)],
    # File(None) instead of File(...) so a missing part is our own HTTP 400,
    # not FastAPI's generic 422 with a list of validation errors.
    file: UploadFile | None = File(None),
    model: str = Form("whisper-large-v3-turbo"),  # accepted for client compatibility
    response_format: str = Form("text"),  # accepted but ignored; upstream forced to text
    language: str | None = Form(None),
    prompt: str | None = Form(None),
) -> TranscribeResponse | JSONResponse:
    """Transcribe one short voice note. Authenticated user, no server state.

    The audio bytes are read, validated and forwarded immediately. Nothing is
    stored, and Retry is just a fresh request with the same bytes.
    """
    if file is None:
        return _error(400, "Validation Error", "Audio file is missing or empty")

    data = await file.read(settings.STT_MAX_AUDIO_BYTES + 1)
    if not data:
        return _error(400, "Validation Error", "Audio file is missing or empty")
    if len(data) > settings.STT_MAX_AUDIO_BYTES:
        return _error(413, "Payload Too Large", "Audio file too large")

    content_type = _audio_content_type(data)
    if content_type is None:
        return _error(400, "Validation Error", "Unsupported audio type")

    try:
        transcript = await stt_provider.transcribe(
            audio=data,
            filename=file.filename or "recording.webm",
            content_type=content_type,
            language=language,
            prompt=prompt,
        )
    except TranscriptionRateLimitError as exc:
        return _error(429, "Rate Limited", str(exc))
    except TranscriptionUnavailableError as exc:
        return _error(502, "Transcription Service Unavailable", str(exc))
    except TranscriptionRejectedError as exc:
        return _error(400, "Transcription Failed", str(exc))

    return TranscribeResponse(transcript=transcript.strip())
