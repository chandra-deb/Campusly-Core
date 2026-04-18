"""Custom exceptions for business logic and API errors."""
from typing import Any, Dict, Optional


class CAMSException(Exception):
    """Base exception for CAMS application."""
    def __init__(self, message: str, details: Optional[Dict[str, Any]] = None):
        self.message = message
        self.details = details
        super().__init__(message)


class ValidationError(CAMSException):
    """Raised when business logic validation fails.
    
    Example:
        - Invalid activity status transition
        - Registration rules violated
        - Attendance window rules broken
    """
    pass


class NotFoundError(CAMSException):
    """Raised when a requested resource is not found.
    
    Example:
        - Activity not found
        - User not found
        - Organization not found
    """
    pass


class AuthorizationError(CAMSException):
    """Raised when user lacks permission for an action.
    
    Example:
        - Non-president trying to publish activity
        - Student accessing another org's data
    """
    pass


class AuthenticationError(CAMSException):
    """Raised when authentication fails.
    
    Example:
        - Invalid credentials
        - Token expired
        - User not found during login
    """
    pass


class ConflictError(CAMSException):
    """Raised when operation conflicts with existing data.
    
    Example:
        - Duplicate registration
        - Overlapping activity sessions
    """
    pass


class TencentProviderError(CAMSException):
    """Raised when Tencent returns a structured provider-side error."""

    def __init__(
        self,
        message: str,
        *,
        error_code: int | None = None,
        action_status: str | None = None,
        raw_response: Optional[Dict[str, Any]] = None,
    ):
        details = {
            "error_code": error_code,
            "action_status": action_status,
            "raw_response": raw_response or {},
        }
        super().__init__(message, details=details)
        self.error_code = error_code
        self.action_status = action_status
        self.raw_response = raw_response or {}
