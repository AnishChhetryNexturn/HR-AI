"""Domain-level errors."""


class DomainError(Exception):
    """Base error for invalid domain operations."""


class NotFoundError(DomainError):
    """Requested domain record does not exist."""


class RuleConfigurationError(DomainError):
    """Business rules are missing or invalid."""


class IntegrationError(DomainError):
    """An external service request failed."""


class ValidationError(DomainError):
    """A requested change violates configured validation rules."""
