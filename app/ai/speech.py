"""Stateless OpenAI-compatible Speech-to-Text provider, sniffing, and runtime lifecycle.

Design goals:
    - Provider credentials stay strictly server-side (never accepted from clients).
    - Audio format is classified strictly from magic bytes (never trusting client
      filenames or declared Content-Type headers), and forwarded with a canonical
      safe filename matching the sniffed container so Whisper demuxers accept
      Chrome WebM, Safari MP4/M4A, Android MP3, WAV, Ogg, and FLAC reliably.
    - A shared persistent httpx.AsyncClient avoids repeated TCP/TLS handshakes
      across voice notes and is closed cleanly during FastAPI lifespan shutdown.
    - A per-user sliding-window rate limiter guards billed upstream STT calls
      and returns accurate Retry-After durations.
"""
from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import logging
import math
import re
import threading
import time
from typing import Any, Optional, Protocol, Tuple

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

MAX_STT_PROMPT_CHARS = 224
_READ_CHUNK_BYTES = 64 * 1024
_LANGUAGE_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")

# Known non-audio ISO BMFF brands that share the `ftyp` box layout (e.g. photos).
_NON_AUDIO_FTYP_BRANDS = frozenset(
    {
        b"avif",
        b"avis",
        b"heic",
        b"heix",
        b"hevc",
        b"hevx",
        b"mif1",
        b"msf1",
        b"jp2 ",
        b"jpx ",
        b"jpm ",
    }
)

AUDIO_TYPE_EXTENSIONS: dict[str, str] = {
    "audio/webm": ".webm",
    "audio/mp4": ".m4a",
    "audio/wav": ".wav",
    "audio/ogg": ".ogg",
    "audio/flac": ".flac",
    "audio/mpeg": ".mp3",
}


class TranscriptionError(Exception):
    """Base class for expected upstream transcription failures."""


class TranscriptionRejectedError(TranscriptionError):
    """Upstream rejected the request (bad payload / unsupported audio)."""


class TranscriptionRateLimitError(TranscriptionError):
    """Upstream rate limit (HTTP 429)."""

    def __init__(self, message: str, *, retry_after: Optional[int] = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class TranscriptionUnavailableError(TranscriptionError):
    """Upstream unreachable, timed out, or failed with a 5xx."""


class TranscriptionProvider(Protocol):
    """Audio upload -> plain transcript."""

    async def transcribe(
        self,
        *,
        audio: bytes,
        filename: str,
        content_type: str,
        language: Optional[str] = None,
        prompt: Optional[str] = None,
    ) -> str: ...

    async def aclose(self) -> None: ...


def sniff_audio_format(data: bytes) -> Optional[Tuple[str, str]]:
    """Classify audio strictly from magic bytes and return (content_type, canonical_filename).

    Returns ``None`` if the bytes do not match an allowlisted audio container.
    """
    if not data:
        return None
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        return "audio/wav", "recording.wav"
    if data.startswith(b"\x1a\x45\xdf\xa3"):  # EBML / WebM (Chrome / Firefox)
        return "audio/webm", "recording.webm"
    if len(data) >= 12 and data[4:8] == b"ftyp":  # MP4 / M4A (Safari / iOS)
        brand = data[8:12].lower()
        if brand in _NON_AUDIO_FTYP_BRANDS:
            return None
        return "audio/mp4", "recording.m4a"
    if data.startswith(b"OggS"):
        return "audio/ogg", "recording.ogg"
    if data.startswith(b"fLaC"):
        return "audio/flac", "recording.flac"
    if data.startswith(b"ID3"):
        return "audio/mpeg", "recording.mp3"
    # Raw MPEG audio frame sync: 11 sync bits (0xFFE0), valid MPEG version
    # (not reserved 01), and valid MPEG Layer I/II/III (not 00 which is ADTS/reserved).
    if (
        len(data) >= 2
        and data[0] == 0xFF
        and (data[1] & 0xE0) == 0xE0
        and (data[1] & 0x18) != 0x08
        and (data[1] & 0x06) != 0x00
    ):
        return "audio/mpeg", "recording.mp3"
    return None


def normalize_language(language: Optional[str]) -> Optional[str]:
    """Validate and normalize an optional ISO-639-1 / BCP-47 language hint.

    Whisper's ``/audio/transcriptions`` endpoint expects the primary language
    subtag (e.g. ``en``, ``zh``). Tags like ``zh-CN`` or ``en-US`` are normalized
    to their lowercase primary subtag; ``auto`` / empty strings become ``None``.
    """
    if language is None:
        return None
    stripped = language.strip()
    if not stripped or stripped.lower() == "auto":
        return None
    if not _LANGUAGE_RE.match(stripped):
        raise ValueError("Invalid language code")
    primary = stripped.split("-", 1)[0].lower()
    if len(primary) not in (2, 3):
        raise ValueError("Invalid language code")
    return primary


def normalize_prompt(prompt: Optional[str]) -> Optional[str]:
    """Sanitize and cap an optional STT context hint at Whisper's 224-char limit."""
    if prompt is None:
        return None
    cleaned = " ".join(prompt.split()).strip()
    if not cleaned:
        return None
    return cleaned[:MAX_STT_PROMPT_CHARS]


def parse_retry_after(header_value: Optional[str]) -> Optional[int]:
    """Parse an HTTP Retry-After header (delta-seconds or HTTP-date), clamped to 1..300s."""
    if not header_value:
        return None
    raw = header_value.strip()
    if not raw:
        return None
    try:
        seconds = int(raw)
        return max(1, min(seconds, 300))
    except ValueError:
        pass
    try:
        parsed_dt = parsedate_to_datetime(raw)
        if parsed_dt.tzinfo is None:
            parsed_dt = parsed_dt.replace(tzinfo=timezone.utc)
        delta = math.ceil((parsed_dt - datetime.now(timezone.utc)).total_seconds())
        return max(1, min(delta, 300))
    except (TypeError, ValueError, OverflowError):
        return None


async def read_bounded_upload(upload: Any, max_bytes: int) -> Tuple[bytes, bool]:
    """Read an UploadFile in bounded chunks up to ``max_bytes + 1``.

    Returns ``(data, exceeded)``. Always closes the upload handle before returning.
    """
    chunks: list[bytes] = []
    total = 0
    exceeded = False
    try:
        while True:
            remaining = (max_bytes + 1) - total
            if remaining <= 0:
                exceeded = True
                break
            chunk = await upload.read(min(_READ_CHUNK_BYTES, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > max_bytes:
                exceeded = True
                break
    finally:
        close = getattr(upload, "close", None)
        if callable(close):
            res = close()
            if asyncio.iscoroutine(res):
                await res
    if exceeded:
        return b"", True
    return b"".join(chunks), False


class OpenAICompatTranscriptionProvider:
    """Uploads audio to any OpenAI-compatible ``/audio/transcriptions`` endpoint."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 30.0,
        *,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def transcribe(
        self,
        *,
        audio: bytes,
        filename: str,
        content_type: str,
        language: Optional[str] = None,
        prompt: Optional[str] = None,
    ) -> str:
        """Upload one recording to an OpenAI-compatible transcription endpoint.

        ``response_format=text`` and the server-configured ``model`` are always
        pinned here regardless of client form fields.
        """
        data: dict[str, str] = {
            "model": self.model,
            "response_format": "text",
        }
        if language:
            data["language"] = language
        if prompt:
            data["prompt"] = prompt[:MAX_STT_PROMPT_CHARS]

        files = {
            "file": (filename, audio, content_type),
        }
        headers: dict[str, str] = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        try:
            response = await self._client.post(
                f"{self.base_url}/audio/transcriptions",
                data=data,
                files=files,
                headers=headers,
            )
        except httpx.RequestError as exc:
            # Never log audio bytes or API keys.
            logger.warning("Transcription request failed: %s", type(exc).__name__)
            raise TranscriptionUnavailableError(
                "Transcription service unavailable"
            ) from exc

        if response.status_code >= 500 or response.status_code in (401, 403):
            logger.warning(
                "Transcription provider HTTP %s: %s",
                response.status_code,
                response.text[:200],
            )
            raise TranscriptionUnavailableError("Transcription service unavailable")
        if response.status_code == 429:
            retry_after = parse_retry_after(response.headers.get("retry-after"))
            raise TranscriptionRateLimitError(
                "Rate limited, please try again shortly",
                retry_after=retry_after,
            )
        if response.status_code != 200:
            logger.warning(
                "Transcription provider HTTP %s: %s",
                response.status_code,
                response.text[:200],
            )
            raise TranscriptionRejectedError("Transcription failed")

        content_type_header = (response.headers.get("content-type") or "").lower()
        if "application/json" in content_type_header:
            try:
                body = response.json()
                if isinstance(body, dict):
                    raw_text = body.get("text")
                    if not isinstance(raw_text, str):
                        raw_text = body.get("transcript")
                    if isinstance(raw_text, str):
                        return raw_text.strip()
            except ValueError:
                pass
        return response.text.strip()


class _STTSlidingWindowRateLimiter:
    """In-process per-user 60-second sliding-window rate limiter with Retry-After."""

    def __init__(self, window_seconds: float = 60.0) -> None:
        self._window = window_seconds
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def check_and_record(self, key: str, *, limit: int) -> Tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self._window
        with self._lock:
            bucket = self._hits.get(key)
            if bucket is None:
                bucket = deque()
                self._hits[key] = bucket
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, math.ceil(self._window - (now - bucket[0])))
                return False, retry_after
            bucket.append(now)
            if len(self._hits) > 1024:
                stale = [
                    k
                    for k, dq in self._hits.items()
                    if k != key and (not dq or dq[-1] <= cutoff)
                ]
                for stale_k in stale:
                    self._hits.pop(stale_k, None)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


_stt_rate_limiter = _STTSlidingWindowRateLimiter()


def check_stt_rate_limit(user_id: str, *, limit: int) -> Tuple[bool, int]:
    """Check and record one transcription request for ``user_id``."""
    return _stt_rate_limiter.check_and_record(user_id, limit=limit)


def reset_stt_rate_limit() -> None:
    """Clear in-memory STT rate-limit buckets (test helper)."""
    _stt_rate_limiter.reset()


_runtime_lock = threading.Lock()
_provider: Optional[OpenAICompatTranscriptionProvider] = None
_config_fingerprint: Optional[Tuple[Any, ...]] = None


def _compute_fingerprint(cfg: Any) -> Tuple[Any, ...]:
    base_url = getattr(cfg, "STT_BASE_URL", None) or ""
    raw_key = getattr(cfg, "STT_API_KEY", "")
    key_val = raw_key.get_secret_value() if hasattr(raw_key, "get_secret_value") else str(raw_key or "")
    key_digest = hashlib.sha256(key_val.encode("utf-8")).hexdigest() if key_val else ""
    model = (getattr(cfg, "STT_MODEL", "") or "").strip()
    timeout = float(getattr(cfg, "STT_TIMEOUT_SECONDS", 30.0))
    return (base_url.rstrip("/"), key_digest, model, timeout)


def get_stt_provider() -> Optional[TranscriptionProvider]:
    """FastAPI dependency returning the cached STT provider, or ``None`` if unconfigured."""
    global _provider, _config_fingerprint
    if not settings.stt_configured or not settings.STT_BASE_URL:
        return None
    fp = _compute_fingerprint(settings)
    old_provider: Optional[OpenAICompatTranscriptionProvider] = None
    with _runtime_lock:
        if _provider is not None and _config_fingerprint == fp:
            return _provider
        old_provider = _provider
        api_key = settings.STT_API_KEY.get_secret_value()
        _provider = OpenAICompatTranscriptionProvider(
            base_url=settings.STT_BASE_URL,
            api_key=api_key,
            model=settings.STT_MODEL.strip(),
            timeout=settings.STT_TIMEOUT_SECONDS,
        )
        _config_fingerprint = fp
        current = _provider
    if old_provider is not None and old_provider is not current:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(old_provider.aclose())
        except RuntimeError:
            pass
    return current


async def close_stt_runtime() -> None:
    """Close shared STT HTTP client during application shutdown."""
    global _provider, _config_fingerprint
    with _runtime_lock:
        provider = _provider
        _provider = None
        _config_fingerprint = None
    if provider is not None:
        await provider.aclose()


def reset_stt_runtime() -> None:
    """Synchronously reset the cached STT provider (test helper)."""
    global _provider, _config_fingerprint
    with _runtime_lock:
        _provider = None
        _config_fingerprint = None
