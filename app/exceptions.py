"""Custom exceptions for business logic and API errors."""


class ValidationError(Exception):
    """Raised when business logic validation fails.
    
    Example:
        - Invalid activity status transition
        - Registration rules violated
        - Attendance window rules broken
    """
    pass


class NotFoundError(Exception):
    """Raised when a requested resource is not found.
    
    Example:
        - Activity not found
        - User not found
        - Organization not found
    """
    pass


class AuthorizationError(Exception):
    """Raised when user lacks permission for an action.
    
    Example:
        - Non-president trying to publish activity
        - Student accessing another org's data
    """
    pass


class ConflictError(Exception):
    """Raised when operation conflicts with existing data.
    
    Example:
        - Duplicate registration
        - Overlapping activity sessions
    """
    pass