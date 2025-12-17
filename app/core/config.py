"""
Application configuration management.
Loads settings from environment variables.
"""
from typing import List
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

# Get the project root directory (where .env file is located)
PROJECT_ROOT = Path(__file__).parent.parent.parent
ENV_FILE_PATH = PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""
    
    # Application
    APP_NAME: str = "Campus Activity Management System"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = True
    # ALLOWED_ORIGINS: str = "http://localhost:3000,http://localhost:8000"  # Comma-separated string
    ALLOWED_ORIGINS: str = "*"  # Allow all origins in development. In production, set to specific domains.
    
    # Database
    DATABASE_URL: str = "postgresql+asyncpg://user:password@localhost:5432/cams_db"
    
    # Redis Configuration
    REDIS_URL: str = "redis://localhost:6379"
    REDIS_REGISTRATION_STREAM: str = "cams:registration:events"
    REDIS_PENDING_KEY_PREFIX: str = "cams:pending_reg"
    REDIS_PENDING_KEY_TTL: int = 120  # 2 minutes
    
    # JWT Configuration
    SECRET_KEY: str = "your-secret-key-change-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    
    # Admin Setup
    ADMIN_EMAIL: str = "admin@university.edu"
    ADMIN_PASSWORD: str = "changeme123"
    ADMIN_NAME: str = "System Administrator"
    
    @property
    def allowed_origins_list(self) -> List[str]:
        """Parse comma-separated origins into a list."""
        if self.ALLOWED_ORIGINS == "*":
            return ["*"]
        return [origin.strip() for origin in self.ALLOWED_ORIGINS.split(",")]
    
    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE_PATH),
        env_file_encoding="utf-8",
        case_sensitive=True
    )


# Global settings instance
settings = Settings()
