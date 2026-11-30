"""Domain-level errors."""


class DomainError(Exception):
    """Base error for invalid domain operations."""


class NotFoundError(DomainError):
    """Requested domain record does not exist."""


class ConflictError(DomainError):
    """Requested operation conflicts with existing state."""


class LeaveOverlapError(ConflictError):
    """A leave preview overlaps employee-owned requests."""

    def __init__(self, message: str, request_ids: list[str]) -> None:
        super().__init__(message)
        self.request_ids = request_ids


class RuleConfigurationError(DomainError):
    """Business rules are missing or invalid."""


class IntegrationError(DomainError):
    """An external service request failed."""

    def __init__(
        self,
        message: str,
        *,
        provider_code: str | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.provider_code = provider_code
        self.status_code = status_code


class RequestRejectedError(IntegrationError):
    """The external service explicitly rejected the operation."""


class ProfileVerificationError(IntegrationError):
    """The profile write was acknowledged but its read-back could not be verified."""


class ValidationError(DomainError):
    """A requested change violates configured validation rules."""
