from typing import Any, Dict, Optional
from fastapi import Request, status
from fastapi.responses import JSONResponse
from app.exceptions import (
    ValidationError,
    NotFoundError,
    AuthorizationError,
    AuthenticationError,
    ConflictError,
    CAMSException
)


def create_exception_response(status_code: int, error_type: str, exc: Exception) -> JSONResponse:
    """Helper to create a consistent error response."""
    content: Dict[str, Any] = {
        "error": error_type,
        "message": str(exc),
    }
    
    # Check if it's our custom exception with details
    if isinstance(exc, CAMSException) and exc.details:
        content["details"] = exc.details
        
    return JSONResponse(
        status_code=status_code,
        content=content
    )


async def validation_exception_handler(request: Request, exc: Exception):
    """
    Handles ValidationError (400 Bad Request).
    Used when business logic rules are violated.
    """
    return create_exception_response(status.HTTP_400_BAD_REQUEST, "Validation Error", exc)


async def not_found_exception_handler(request: Request, exc: Exception):
    """
    Handles NotFoundError (404 Not Found).
    Used when a resource is not found.
    """
    return create_exception_response(status.HTTP_404_NOT_FOUND, "Not Found", exc)


async def authorization_exception_handler(request: Request, exc: Exception):
    """
    Handles AuthorizationError (403 Forbidden).
    Used when user lacks permission.
    """
    return create_exception_response(status.HTTP_403_FORBIDDEN, "Authorization Error", exc)


async def authentication_exception_handler(request: Request, exc: Exception):
    """
    Handles AuthenticationError (401 Unauthorized).
    Used when authentication fails.
    """
    return create_exception_response(status.HTTP_401_UNAUTHORIZED, "Authentication Error", exc)


async def conflict_exception_handler(request: Request, exc: Exception):
    """
    Handles ConflictError (409 Conflict).
    Used when resource already exists or state conflict.
    """
    return create_exception_response(status.HTTP_409_CONFLICT, "Conflict Error", exc)
