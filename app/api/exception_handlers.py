from typing import Any, Dict, Optional
import json
import logging
from fastapi import Request, status
from fastapi.responses import JSONResponse
import sqlalchemy.exc
from app.core.config import settings
from app.exceptions import (
    ValidationError,
    NotFoundError,
    AuthorizationError,
    AuthenticationError,
    ConflictError,
    CAMSException
)
from typing import Any
from fastapi.responses import JSONResponse


def create_exception_response(status_code: int, error_type: str, exc: Exception) -> JSONResponse:
    """Helper to create a consistent error response."""
    content: Dict[str, Any] = {
        "error": error_type,
        "message": str(exc),
    }
    
    # Check if it's our custom exception with details
    if isinstance(exc, CAMSException) and exc.details:
        content["details"] = exc.details
        
    # Log and print the response content before sending it to the client
    logger = logging.getLogger(__name__)
    try:
        logger.info("Exception response: %s", json.dumps(content))
    except Exception:
        logger.info("Exception response (non-jsonable): %s", content)
    # Keep a console print for quick dev visibility
    print("Exception response:", content)

    return JSONResponse(
        status_code=status_code,
        content=content
    )


async def sqlalchemy_enum_lookup_handler(request: Request, exc: LookupError):
    """
    Handle SQLAlchemy Enum LookupError when DB contains an unknown enum value.
    Convert to a 400 Validation-like response with details preserved when possible.
    """
    # The LookupError message from SQLAlchemy often contains helpful text
    # like "Enum name: <name>. Possible values: ..." — include it for frontend.
    content: Dict[str, Any] = {
        "error": "Invalid Enum Value",
        "message": str(exc),
    }
    # Log and print for visibility before returning
    logger = logging.getLogger(__name__)
    try:
        logger.info("SQLAlchemy enum lookup error response: %s", json.dumps(content))
    except Exception:
        logger.info("SQLAlchemy enum lookup error response (non-jsonable): %s", content)
    print("SQLAlchemy enum lookup error response:", content)

    return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=content)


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


async def service_unavailable_exception_handler(request: Request, exc: Exception):
    return create_exception_response(status.HTTP_503_SERVICE_UNAVAILABLE, "Service Unavailable", exc)


async def database_error_handler(request: Request, exc: sqlalchemy.exc.DBAPIError):
    """
    Handles database errors from SQLAlchemy (500 → 400).
    Converts low-level database errors into user-friendly validation errors.
    """
    logger = logging.getLogger(__name__)
    logger.error(f"Database error: {exc}", exc_info=True)
    
    error_msg = str(exc.orig) if hasattr(exc, 'orig') else str(exc)
    
    # Handle specific database error types
    if "StringDataRightTruncationError" in error_msg or "value too long" in error_msg.lower():
        # Extract field name from error if possible
        if "character varying" in error_msg.lower():
            user_message = "Input data is too long for one or more fields. Please check your input and try again."
        else:
            user_message = "Input data exceeds maximum allowed length."
    elif "unique constraint" in error_msg.lower() or "duplicate key" in error_msg.lower():
        user_message = "A record with this information already exists."
    elif "foreign key" in error_msg.lower():
        user_message = "Referenced record does not exist."
    elif "not null" in error_msg.lower():
        user_message = "Required field is missing."
    else:
        user_message = "Database operation failed. Please check your input data."
    
    content: Dict[str, Any] = {
        "error": "Database Error",
        "message": user_message,
        "details": error_msg if settings.DEBUG else None
    }
    
    logger.info("Database error response: %s", json.dumps({k: v for k, v in content.items() if v is not None}))
    print("Database error response:", {k: v for k, v in content.items() if v is not None})
    
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={k: v for k, v in content.items() if v is not None}
    )


async def rate_limit_exception_handler(request: Request, exc: CAMSException):
    response = create_exception_response(status.HTTP_429_TOO_MANY_REQUESTS, "Rate Limited", exc)
    response.headers['Retry-After'] = str((exc.details or {}).get('retry_after', 60))
    return response
