"""Configuration for the AI layer.

Mirrors the no-prefix pydantic-settings pattern in ``app/core/config.py``:
field names ARE the environment variable names, so there is no ``env_prefix``.
"""

import json
from typing import Annotated, Any, Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.core.config import ENV_FILE_PATH


class AISettings(BaseSettings):
    """Settings for the AI provider, orchestration loop and tool allow-list."""

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE_PATH),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    AI_PROVIDER: Literal["openai_compat"] = "openai_compat"
    AI_BASE_URL: str = ""
    AI_API_KEY: str = ""
    AI_MODEL: str = ""
    AI_TIMEOUT_SECONDS: int = 30
    AI_MAX_ITERATIONS: int = 5
    # Empty = all tools. Otherwise a JSON list, e.g.
    # AI_ENABLED_TOOLS='["list_activities","create_activity_draft"]'
    AI_ENABLED_TOOLS: Annotated[list[str], NoDecode] = []

    # Speech-to-text (separate endpoint from chat: OpenAI-compatible
    # /audio/transcriptions, e.g. Groq). Kept separate so chat and STT can use
    # different vendors without either leaking its key to the client.
    STT_BASE_URL: str = ""
    STT_API_KEY: str = ""
    STT_MODEL: str = "whisper-large-v3-turbo"
    STT_TIMEOUT_SECONDS: int = 30
    STT_MAX_AUDIO_BYTES: int = 25 * 1024 * 1024

    @field_validator("AI_ENABLED_TOOLS", mode="before")
    @classmethod
    def parse_enabled_tools(cls, value: Any) -> Any:
        # pydantic-settings would otherwise try json.loads("") on an unset
        # env var like ``AI_ENABLED_TOOLS=`` and fail at import time.
        if value is None or value == "":
            return []
        if isinstance(value, str):
            return json.loads(value)
        return value


# Global AI settings instance, loaded from the environment / .env file.
settings = AISettings()


def get_settings() -> AISettings:
    """Return the process-wide AI settings (kept as a seam for reloads/tests)."""
    return settings
