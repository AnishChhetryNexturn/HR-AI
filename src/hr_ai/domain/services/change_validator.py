from hr_ai.domain.errors import ValidationError
from hr_ai.domain.rules.rule_models import FieldPolicy


class ChangeValidator:
    """Validate profile field edits against a configurable allow-list."""

    def __init__(self, policy: FieldPolicy) -> None:
        self._policy = policy

    def validate(self, changes: dict[str, str]) -> dict[str, str]:
        allowed = self._policy.editable_fields
        unknown = set(changes) - set(allowed)
        if unknown:
            raise ValidationError(f"Fields are not editable: {', '.join(sorted(unknown))}")
        validated: dict[str, str] = {}
        for field, value in changes.items():
            constraints = allowed[field]
            max_length = constraints.get("max_length")
            if isinstance(max_length, int) and len(value) > max_length:
                raise ValidationError(f"{field} exceeds the configured maximum length")
            if not value.strip():
                raise ValidationError(f"{field} cannot be empty")
            validated[field] = value.strip()
        return validated
