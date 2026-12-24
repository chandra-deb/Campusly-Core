"""
Application configuration management.
Loads settings from environment variables.
"""
from typing import Any, List, Literal, Optional
from pathlib import Path
import os
from urllib.parse import urlparse
from pydantic import field_validator, model_validator, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Get the project root directory (where .env file is located)
PROJECT_ROOT = Path(__file__).parent.parent.parent
ENV_FILE_PATH = os.environ.get("CAMS_ENV_FILE", str(PROJECT_ROOT / ".env"))


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""
    
    # Environment
    ENVIRONMENT: Literal["local", "staging", "production"] = "local"

    # Application
    APP_NAME: str = "Campusly"
    APP_VERSION: str = "0.1.0"
    TEAM_REGISTRATION_ENABLED: bool = False
    TEAM_MEMBERSHIP_GRACE_MINUTES: Optional[int] = None
    TEAM_CANDIDATE_SEARCH_PER_MINUTE: int = Field(30, gt=0)
    TEAM_CANDIDATE_SEARCH_PER_HOUR: int = Field(300, gt=0)
    DEBUG: bool = True
    # Campus Writing ships disabled; use the same environment values on all instances.
    WRITING_ENABLED: bool = False
    WRITING_POST_BODY_MIN_CHARS: int = 500
    WRITING_POST_BODY_MAX_CHARS: int = 10000
    WRITING_COMMENT_MIN_CHARS: int = 50
    WRITING_COMMENT_MAX_CHARS: int = 2000
    ALLOWED_ORIGINS: str = "*"  # Allow all origins in development. In production, set to specific domains.
    ALLOWED_ORIGIN_REGEX: Optional[str] = None
    
    # Database (Atomic Variables)
    POSTGRES_USER: Optional[str] = "cams_user"
    POSTGRES_PASSWORD: Optional[str] = "secret"
    POSTGRES_HOST: Optional[str] = "localhost"
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: Optional[str] = "cams_db"
    
    # Database (Computed or Explicit)
    DATABASE_URL: Optional[str] = None
    
    # Redis Configuration
    REDIS_HOST: Optional[str] = "localhost"
    REDIS_PORT: int = 6379
    REDIS_URL: Optional[str] = None
    
    REDIS_REGISTRATION_STREAM: str = "cams:registration:events"
    REDIS_PENDING_KEY_PREFIX: str = "cams:pending_reg"
    REDIS_PENDING_KEY_TTL: int = 120  # 2 minutes
    
    # JWT Configuration
    SECRET_KEY: str = "your-secret-key-change-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    
    # Admin Setup
    ADMIN_EMAIL: str = "admin@nuist.edu.cn"
    ADMIN_PASSWORD: str = "changeme123"
    ADMIN_NAME: str = "System Administrator"

    # University Email Policy
    UNIVERSITY_EMAIL_DOMAIN: str = "nuist.edu.cn"
    
    # Email Provider Configuration
    EMAIL_PROVIDER: Literal["sendcloud", "resend", "smtp"] = "sendcloud"

    # SendCloud Email Configuration
    SENDCLOUD_API_USER: str = ""
    SENDCLOUD_API_KEY: str = ""
    SENDCLOUD_FROM_EMAIL: str = "noreply@yourdomain.com"
    SENDCLOUD_FROM_NAME: str = "Campusly"
    SENDCLOUD_API_URL: str = "https://api.sendcloud.net/apiv2/mail/send"

    # Email branding: logo URL defaults to FRONTEND_BASE_URL/static/icon-192.png.
    EMAIL_LOGO_URL: str = ""

    # Resend Email Configuration
    RESEND_API_KEY: str = ""
    RESEND_FROM_EMAIL: str = "onboarding@resend.dev"
    # When EMAIL_PROVIDER=resend and SMTP credentials are configured, emails
    # use Resend until this many sends have been counted today (UTC), then use
    # SMTP for the rest of the day. Resend rate-limit responses also switch to
    # SMTP immediately. Set to 0 to route all emails to SMTP.
    RESEND_DAILY_LIMIT: int = 99

    # SMTP Email Configuration (university mailbox overflow / direct provider)
    SMTP_HOST: str = "smtp.exmail.qq.com"
    SMTP_PORT: int = 465
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    # Defaults to SMTP_USER when empty; set to the alias allowed by the mailbox.
    SMTP_FROM_EMAIL: str = ""
    SMTP_FROM_NAME: str = "Campusly"

    # Notification email throttling (in-process queue, like Webpushr pushes)
    # Promotions and reminders are drained one at a time, spaced by this
    # interval, so a burst does not exceed the provider's send rate.
    EMAIL_SEND_INTERVAL_SEC: float = 1.0
    # A rate_limit response is retried this many times with exponential backoff
    # (delay = EMAIL_RETRY_BASE_DELAY_SEC * 2^(attempt-1)) before being dropped.
    EMAIL_MAX_RETRIES: int = 3
    EMAIL_RETRY_BASE_DELAY_SEC: float = 2.0
    # Max queued emails (0 = unlimited). When full, new emails are dropped+logged.
    EMAIL_QUEUE_MAXSIZE: int = 10000
    # On shutdown, wait this long for the queue to drain before cancelling it.
    EMAIL_SHUTDOWN_DRAIN_SEC: float = 10.0

    # Email Verification & Password Reset
    EMAIL_VERIFICATION_EXPIRE_MINUTES: int = 10
    REQUIRE_EMAIL_VERIFICATION_FOR_LOGIN: bool = False
    SEND_VERIFICATION_EMAIL_ON_REGISTER: bool = False
    PASSWORD_RESET_EXPIRE_HOURS: int = 1

    # SMS Notifications (TextBee Android SMS gateway)
    # Disabled by default: when off, SMS content is logged instead of sent.
    SMS_ENABLED: bool = False
    TEXTBEE_API_KEY: str = ""
    TEXTBEE_BASE_URL: str = "https://api.textbee.dev/api/v1"
    # Prepended to local phone numbers that have no country code (e.g. 13812345678)
    SMS_DEFAULT_COUNTRY_CODE: str = "+86"
    # Public app URL included in SMS links (no trailing slash).
    FRONTEND_BASE_URL: str = "https://ncams.tech"

    # Webpushr Browser Push Notifications (one-by-one, addressed by CAMS user id)
    # Disabled by default: when off, the payload is logged instead of sent.
    WEBPUSHR_ENABLED: bool = False
    WEBPUSHR_KEY: str = ""
    WEBPUSHR_AUTH_TOKEN: str = ""
    WEBPUSHR_BASE_URL: str = "https://api.webpushr.com/v1"
    # The frontend tags each subscriber once, after login:
    #   webpushr('attributes', {"cams_user_id": "<cams user id>"})
    WEBPUSHR_USER_ID_ATTRIBUTE: str = "cams_user_id"
    # Pushes are queued and drained by a single worker at this interval (seconds)
    # to respect Webpushr's ~1 request/second API limit.
    WEBPUSHR_SEND_INTERVAL_SEC: float = 1.0
    # A rate_limit response is retried this many times with exponential backoff
    # (delay = WEBPUSHR_RETRY_BASE_DELAY_SEC * 2^(attempt-1)) before being dropped.
    WEBPUSHR_MAX_RETRIES: int = 3
    WEBPUSHR_RETRY_BASE_DELAY_SEC: float = 2.0
    # Max queued pushes (0 = unlimited). When full, new pushes are dropped+logged.
    WEBPUSHR_QUEUE_MAXSIZE: int = 10000
    # On shutdown, wait this long for the queue to drain before cancelling it.
    WEBPUSHR_SHUTDOWN_DRAIN_SEC: float = 10.0

    # Messaging Engine Integration (disabled by default; fail-closed startup when enabled)
    MESSAGING_ENABLED: bool = False
    MESSAGING_APP_ID: str = "campusly"
    MESSAGING_TOKEN_ISSUER: str = "campusly-core-local"
    MESSAGING_SERVICE_SUB: str = "cams-core"
    MESSAGING_ENGINE_HTTP_URL: str = "http://127.0.0.1:28094"
    MESSAGING_PUBLIC_HTTP_URL: str = "http://127.0.0.1:28094"
    MESSAGING_PUBLIC_WS_URL: str = "ws://127.0.0.1:28096/v1/ws"
    MESSAGING_SIGNING_KID: str = ""
    MESSAGING_SIGNING_KEY_FILE: Optional[str] = None
    MESSAGING_SIGNING_KEY_PEM: Optional[SecretStr] = None
    MESSAGING_HUMAN_TOKEN_TTL_SECONDS: int = 600
    MESSAGING_SERVICE_TOKEN_TTL_SECONDS: int = 60
    MESSAGING_AGENT_TOKEN_TTL_SECONDS: int = 600
    MESSAGING_HUMAN_SCOPES: str = (
        "join send history leave discover invites:write invites:read members:read"
    )

    # AI Engine Integration (disabled by default; fail-closed startup when enabled)
    AI_ENGINE_ENABLED: bool = False
    AI_ENGINE_HTTP_URL: str = "http://127.0.0.1:8095"
    AI_CORE_JWT_ISSUER: str = "campusly-core"
    AI_CORE_SIGNING_KID: str = ""
    AI_CORE_SIGNING_KEY_FILE: Optional[str] = None
    AI_CORE_SIGNING_KEY_PEM: Optional[SecretStr] = None
    AI_CORE_TOKEN_TTL_SECONDS: int = 120
    AI_TOOLS_JWT_ISSUER: str = "campusly-ai"
    AI_TOOLS_PUBLIC_KEYS_DIR: Optional[str] = None
    AI_TOOLS_PUBLIC_KEYS_JSON: Optional[str] = None
    AI_GROUP_SYNC_SWEEP_INTERVAL_SECONDS: int = Field(default=60, ge=5)
    AI_RECEIPT_SYNC_SWEEP_INTERVAL_SECONDS: int = Field(default=60, ge=5)
    AI_DRAFT_REPLY_RATE_LIMIT_PER_MINUTE: int = Field(default=10, ge=1)
    AI_DEFAULT_TIMEZONE: str = "Asia/Shanghai"

    # Speech-to-Text (OpenAI-compatible /audio/transcriptions, e.g. Groq Whisper).
    # Optional and independent of AI_ENGINE_ENABLED; fails closed with 503 when unset.
    STT_BASE_URL: Optional[str] = None
    STT_API_KEY: SecretStr = SecretStr("")
    STT_MODEL: str = "whisper-large-v3-turbo"
    STT_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0)
    STT_MAX_AUDIO_BYTES: int = Field(default=25 * 1024 * 1024, gt=0)
    STT_RATE_LIMIT_PER_MINUTE: int = Field(default=20, ge=1)

    @field_validator("STT_BASE_URL", mode="before")
    @classmethod
    def normalize_stt_base_url(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip().rstrip("/")
            if not stripped:
                return None
            parsed = urlparse(stripped)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValueError("STT_BASE_URL must be an http:// or https:// URL")
            return stripped
        return value

    @field_validator("STT_MODEL", mode="before")
    @classmethod
    def normalize_stt_model(cls, value: Any) -> str:
        if value is None:
            return "whisper-large-v3-turbo"
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or "whisper-large-v3-turbo"
        return value

    @field_validator("STT_TIMEOUT_SECONDS", mode="before")
    @classmethod
    def normalize_stt_timeout(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return 30.0
        return value

    @field_validator("STT_MAX_AUDIO_BYTES", mode="before")
    @classmethod
    def normalize_stt_max_audio_bytes(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return 25 * 1024 * 1024
        return value

    @field_validator("STT_RATE_LIMIT_PER_MINUTE", mode="before")
    @classmethod
    def normalize_stt_rate_limit(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return 20
        return value

    @property
    def stt_configured(self) -> bool:
        """True when speech-to-text has enough configuration to build a provider."""
        return bool(self.STT_BASE_URL and self.STT_MODEL.strip())
    
    @property
    def allowed_origins_list(self) -> List[str]:
        """Parse comma-separated origins into a list."""
        allowed_origins = (self.ALLOWED_ORIGINS or "").strip()
        if allowed_origins == "*":
            return ["*"]

        if not allowed_origins:
            return []

        return [origin.strip() for origin in allowed_origins.split(",") if origin.strip()]

    @property
    def allowed_origin_regex(self) -> Optional[str]:
        """Normalized CORS origin regex (if configured)."""
        origin_regex = (self.ALLOWED_ORIGIN_REGEX or "").strip()
        return origin_regex or None
    
    @model_validator(mode='after')
    def assemble_db_connection(self) -> 'Settings':
        """Construct DATABASE_URL if not explicitly set."""
        if not self.DATABASE_URL:
            self.DATABASE_URL = (
                f"postgresql+asyncpg://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}"
                f"@{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
            )
        return self

    @model_validator(mode='after')
    def validate_team_configuration(self) -> 'Settings':
        if self.TEAM_MEMBERSHIP_GRACE_MINUTES is not None and self.TEAM_MEMBERSHIP_GRACE_MINUTES <= 0:
            raise ValueError("TEAM_MEMBERSHIP_GRACE_MINUTES must be positive")
        if self.TEAM_REGISTRATION_ENABLED and self.TEAM_MEMBERSHIP_GRACE_MINUTES is None:
            raise ValueError("Team enablement requires TEAM_MEMBERSHIP_GRACE_MINUTES")
        return self

    @model_validator(mode='after')
    def validate_messaging_configuration(self) -> 'Settings':
        if self.MESSAGING_ENABLED:
            from app.messaging.tokens import validate_messaging_settings

            validate_messaging_settings(self)
        return self

    @model_validator(mode='after')
    def validate_ai_configuration(self) -> 'Settings':
        if self.AI_ENGINE_ENABLED:
            from app.ai.tokens import validate_ai_settings

            validate_ai_settings(self)
        return self

    @model_validator(mode='after')
    def assemble_redis_url(self) -> 'Settings':
        """Construct REDIS_URL if not explicitly set."""
        if not self.REDIS_URL:
            self.REDIS_URL = f"redis://{self.REDIS_HOST}:{self.REDIS_PORT}/0"
        return self

    @model_validator(mode='after')
    def validate_production_security(self) -> 'Settings':
        """Enforce security constraints in production."""
        if self.ENVIRONMENT in ("staging", "production"):
            if self.SECRET_KEY == "your-secret-key-change-in-production" or len(self.SECRET_KEY) < 32:
                raise ValueError("A unique SECRET_KEY of at least 32 characters is required for staging and production.")
        if self.ENVIRONMENT == "production":
            assert self.DEBUG is False, "DEBUG must be False in production."
            assert self.SECRET_KEY != "your-secret-key-change-in-production", "Default SECRET_KEY usage in production."
            assert self.ALLOWED_ORIGINS != "*", "Wildcard ALLOWED_ORIGINS not allowed in production."
        return self

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE_PATH),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore" # Allow extra fields in .env
    )


# Global settings instance
settings = Settings()
