from fastapi import Request, status
from fastapi.responses import JSONResponse
from app.exceptions import (
    ValidationError,
    NotFoundError,
    AuthorizationError,
    ConflictError
)

async def validation_exception_handler(request: Request, exc: Exception):
    """
    Handles ValidationError (400 Bad Request).
    Used when business logic rules are violated.
    """
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={
            "error": "Validation Error",
            "message": str(exc),
            "detail": str(exc)
        }
    )

async def not_found_exception_handler(request: Request, exc: Exception):
    """
    Handles NotFoundError (404 Not Found).
    Used when a resource is not found.
    """
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={
            "error": "Not Found",
            "message": str(exc),
            "detail": str(exc)
        }
    )

async def authorization_exception_handler(request: Request, exc: Exception):
    """
    Handles AuthorizationError (403 Forbidden).
    Used when user lacks permission.
    """
    return JSONResponse(
        status_code=status.HTTP_403_FORBIDDEN,
        content={
            "error": "Authorization Error",
            "message": str(exc),
            "detail": str(exc)
        }
    )

async def conflict_exception_handler(request: Request, exc: Exception):
    """
    Handles ConflictError (409 Conflict).
    Used when resource already exists or state conflict.
    """
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={
            "error": "Conflict Error",
            "message": str(exc),
            "detail": str(exc)
        }
    )
