"""Build a provider from AISettings. New providers add one branch here."""

from app.ai.config import AISettings
from app.ai.providers.base import LLMProvider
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
