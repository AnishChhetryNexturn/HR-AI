class ApplicationError(Exception):
    """Base exception for application-level errors."""


class ConfigurationError(ApplicationError):
    """Raised when application configuration is invalid."""


class AuthenticationError(ApplicationError):
    """Raised when authentication with an external provider fails."""


class ExternalServiceError(ApplicationError):
    """Raised when an external service request fails."""


class UnsupportedOperationError(ApplicationError):
    """Raised when an HRMS provider does not support an operation."""


class ResourceNotFoundError(ApplicationError):
    """Raised when a requested resource cannot be found."""


class PermissionDeniedError(ApplicationError):
    """Raised when an operation is not permitted."""

class ProfileUpdatePermissionError(PermissionDeniedError):
    """The employee is not permitted to update one or more profile fields."""
