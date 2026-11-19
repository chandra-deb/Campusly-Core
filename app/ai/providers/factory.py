"""Build providers from AISettings. New providers add one branch here."""

from app.ai.config import AISettings
from app.ai.providers.base import LLMProvider, TranscriptionProvider
from app.ai.providers.openai_compat import OpenAICompatProvider


def build_provider(settings: AISettings) -> LLMProvider:
    """Select the configured LLM provider implementation."""
    if settings.AI_PROVIDER == "openai_compat":
        return OpenAICompatProvider(
            base_url=settings.AI_BASE_URL,
            api_key=settings.AI_API_KEY,
            model=settings.AI_MODEL,
            timeout=settings.AI_TIMEOUT_SECONDS,
        )
    # AISettings.AI_PROVIDER is a Literal, so this is unreachable today; the
    # explicit error keeps the seam honest if the Literal is widened later.
    raise ValueError(f"Unsupported AI provider: {settings.AI_PROVIDER}")


def build_stt_provider(settings: AISettings) -> TranscriptionProvider:
    """Build the transcription provider from its own server-side settings.

    STT has a separate base URL / key / model from chat so either side can be
    swapped without changing the other. No credentials come from requests.
    """
    return OpenAICompatProvider(
        base_url=settings.STT_BASE_URL,
        api_key=settings.STT_API_KEY,
        model=settings.STT_MODEL,
        timeout=settings.STT_TIMEOUT_SECONDS,
    )
