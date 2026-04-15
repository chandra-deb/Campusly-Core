"""
Application configuration management.
Loads settings from environment variables.
"""
from typing import List, Literal, Optional
from pathlib import Path
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Get the project root directory (where .env file is located)
PROJECT_ROOT = Path(__file__).parent.parent.parent
ENV_FILE_PATH = PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""
    
    # Environment
    ENVIRONMENT: Literal["local", "staging", "production"] = "local"

    # Application
    APP_NAME: str = "Campus Activity Management System"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = True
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


    # AI Evaluation Worker Queue (independent from registration worker pipeline)
    REDIS_EVALUATION_STREAM: str = "cams:evaluation:events"
    REDIS_EVALUATION_DLQ_STREAM: str = "cams:evaluation:dead_letter"
    REDIS_EVALUATION_CONSUMER_GROUP: str = "evaluation_workers"
    REDIS_EVALUATION_BATCH_SIZE: int = 10
    REDIS_EVALUATION_BLOCK_MS: int = 5000
    REDIS_EVALUATION_MAX_RETRIES: int = 3
    REDIS_EVALUATION_RETRY_BACKOFF_SECONDS: int = 2
    REDIS_EVALUATION_RETRY_BACKOFF_MAX_SECONDS: int = 30

    # AI Evaluation (LiteLLM)
    AI_EVALUATION_MODEL: str = "openai/gpt-5.4-nano"
    AI_EVALUATION_TEMPERATURE: float = 0.1
    AI_EVALUATION_MAX_TOKENS: int = 300
    AI_EVALUATION_TIMEOUT_SECONDS: int = 30
    AI_EVALUATION_PROMPT_VERSION: str = "v1"

    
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
    EMAIL_PROVIDER: Literal["sendcloud", "resend"] = "sendcloud"

    # SendCloud Email Configuration
    SENDCLOUD_API_USER: str = ""
    SENDCLOUD_API_KEY: str = ""
    SENDCLOUD_FROM_EMAIL: str = "noreply@yourdomain.com"
    SENDCLOUD_FROM_NAME: str = "CAMS"
    SENDCLOUD_API_URL: str = "https://api.sendcloud.net/apiv2/mail/send"

    # Resend Email Configuration
    RESEND_API_KEY: str = ""
    RESEND_FROM_EMAIL: str = "onboarding@resend.dev"
    
    # Email Verification & Password Reset
    EMAIL_VERIFICATION_EXPIRE_MINUTES: int = 10
    REQUIRE_EMAIL_VERIFICATION_FOR_LOGIN: bool = False
    SEND_VERIFICATION_EMAIL_ON_REGISTER: bool = False
    PASSWORD_RESET_EXPIRE_HOURS: int = 1

    OPENAI_API_KEY:str = ''

    # Chat provider configuration
    CHAT_PROVIDER_MODE: Literal["mock", "tencent"] = "mock"
    TENCENT_API_DOMAIN: str = "trtc.intl.tencentcloudapi.com"
    TENCENT_SDK_APP_ID: int = 0
    TENCENT_SECRET_KEY: str = ""
    TENCENT_USERSIG_EXPIRE_SECONDS: int = 3600
    
    # Cloudflare R2 / S3 Configuration
    R2_ACCOUNT_ID: str = ""
    R2_ACCESS_KEY: str = ""
    R2_SECRET_KEY: str = ""
    R2_BUCKET_NAME: str = "cams-media"
    R2_PUBLIC_URL_PREFIX: str = "https://media.cams.edu" # Change in production
    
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
    def assemble_redis_url(self) -> 'Settings':
        """Construct REDIS_URL if not explicitly set."""
        if not self.REDIS_URL:
            self.REDIS_URL = f"redis://{self.REDIS_HOST}:{self.REDIS_PORT}/0"
        return self

    @model_validator(mode='after')
    def validate_production_security(self) -> 'Settings':
        """Enforce security constraints in production."""
        if self.ENVIRONMENT == "production":
            assert self.DEBUG is False, "DEBUG must be False in production."
            assert self.SECRET_KEY != "your-secret-key-change-in-production", "Default SECRET_KEY usage in production."
            assert self.ALLOWED_ORIGINS != "*", "Wildcard ALLOWED_ORIGINS not allowed in production."
            if self.CHAT_PROVIDER_MODE == "tencent":
                assert self.TENCENT_SDK_APP_ID > 0, "TENCENT_SDK_APP_ID must be set in production Tencent mode."
                assert self.TENCENT_SECRET_KEY, "TENCENT_SECRET_KEY must be set in production Tencent mode."
        return self

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE_PATH),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore" # Allow extra fields in .env
    )


# Global settings instance
settings = Settings()
