"""Writing gate; config and administrator routers deliberately omit this gate."""
from fastapi import HTTPException
from app.core.config import settings


async def require_writing_enabled() -> None:
    if not getattr(settings, "WRITING_ENABLED", False):
        raise HTTPException(status_code=503, detail={"code": "WRITING_DISABLED"})
