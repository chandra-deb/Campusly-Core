"""Request/response schemas for authenticated push-device registration."""

from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator


def _validate_fcm_token(value: str) -> str:
    token = str(value).strip()
    if not token:
        raise ValueError("FCM token must not be empty")
    if len(token) > 512:
        raise ValueError("FCM token is too long")
    if any(ord(char) < 33 or ord(char) > 126 or char.isspace() for char in token):
        raise ValueError("FCM token contains invalid characters")
    return token


class DeviceRegisterRequest(BaseModel):
    token: str = Field(min_length=10, max_length=512)
    platform: Literal["android"] = "android"
    previous_token: Optional[str] = Field(default=None, max_length=512)

    @field_validator("token")
    @classmethod
    def validate_token(cls, value: str) -> str:
        cleaned = _validate_fcm_token(value)
        if len(cleaned) < 10:
            raise ValueError("FCM token is too short")
        return cleaned

    @field_validator("previous_token")
    @classmethod
    def validate_previous_token(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        if not str(value).strip():
            return None
        return _validate_fcm_token(value)


class DeviceUnregisterRequest(BaseModel):
    token: str = Field(min_length=10, max_length=512)

    @field_validator("token")
    @classmethod
    def validate_token(cls, value: str) -> str:
        cleaned = _validate_fcm_token(value)
        if len(cleaned) < 10:
            raise ValueError("FCM token is too short")
        return cleaned


class DeviceMessageResponse(BaseModel):
    message: str
