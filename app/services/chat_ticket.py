"""Short-lived WebSocket admission, independent of login and invitation signing."""
from datetime import datetime, timezone
from uuid import UUID

from fastapi import HTTPException
from jose import JWTError, jwt

from app.core.config import settings


def key():
    if not settings.CHAT_SUBSCRIBE_KEY or len(settings.CHAT_SUBSCRIBE_KEY.encode()) < 32:
        raise HTTPException(503, "Discussion subscription unavailable")
    return settings.CHAT_SUBSCRIBE_KEY


def issue(student: int, activity: int, room: UUID) -> str:
    return jwt.encode({
        "sub": str(student), "room": str(room), "activity": activity,
        "type": "chat_subscribe", "exp": int(datetime.now(timezone.utc).timestamp()) + 60,
    }, key(), algorithm="HS256")


def verify(token: str, activity: int, room: UUID) -> int:
    claims = jwt.decode(token, key(), algorithms=["HS256"],
                        options={"require_sub": True, "require_exp": True})
    if (claims.get("activity") != activity or claims.get("room") != str(room)
            or claims.get("type") != "chat_subscribe" or not claims["sub"].isdigit()
            or claims["exp"] <= datetime.now(timezone.utc).timestamp()):
        raise JWTError("Invalid subscription")
    return int(claims["sub"])
