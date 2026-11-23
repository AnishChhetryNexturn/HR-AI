from hr_ai.application.runtime import RuntimeServices


def validate_profile_changes(services: RuntimeServices, changes: dict[str, str]) -> dict[str, str]:
    """Validate proposed profile edits before user confirmation."""
    return services.change_validator.validate(changes)
