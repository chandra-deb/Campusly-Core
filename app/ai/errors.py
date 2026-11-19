"""Provider-agnostic transcription failures.

These carry no HTTP concerns: the API layer decides which status each one maps
to. Keeping them out of ``fastapi`` lets adapters be reused outside HTTP.
"""


class TranscriptionError(Exception):
    """Base class for expected upstream transcription failures."""


class TranscriptionRejectedError(TranscriptionError):
    """Upstream rejected the request (bad payload / unsupported audio)."""


class TranscriptionRateLimitError(TranscriptionError):
    """Upstream rate limit (HTTP 429)."""


class TranscriptionUnavailableError(TranscriptionError):
    """Upstream unreachable, timed out, or failed with a 5xx."""
