"""
Application configuration management.
Loads settings from environment variables.
"""
from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""
    
    # Application
    APP_NAME: str = "Campus Activity Management System"
    APP_VERSION: str = "0.1.0"
    DEBUG: bool = True
    # ALLOWED_ORIGINS: str = "http://localhost:3000,http://localhost:8000"  # Comma-separated string
    ALLOWED_ORIGINS: str = "http://localhost:42975,http://localhost:8000,http://localhost:3000"  # Comma-separated string
    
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
        return [origin.strip() for origin in self.ALLOWED_ORIGINS.split(",")]
    
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True
    )


# Global settings instance
settings = Settings()
