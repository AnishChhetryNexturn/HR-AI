import re

from hr_ai.application.runtime import RuntimeServices


def validate_profile_changes(services: RuntimeServices, changes: dict[str, str]) -> dict[str, str]:
    """Validate proposed profile edits before user confirmation."""
    return services.change_validator.validate(changes)


PROFILE_UPDATE = re.compile(
    r"^(?:(?:can|could|would) you |please )?(?:update|change|edit|set) "
    r"(?:my )?(?P<field>.+?)(?:(?: to | as | is |: *)\s*(?P<value>.*))?$",
    re.IGNORECASE | re.DOTALL,
)


def asks_about_editable_profile_fields(message: str) -> bool:
    return (
        bool(re.match(r"\s*(?:what|which|list|show)\b", message, re.IGNORECASE))
        and bool(re.search(r"\b(?:profile|contact details)\b", message, re.IGNORECASE))
        and bool(re.search(r"\b(?:update|change|edit|editable)\b", message, re.IGNORECASE))
    )


def editable_profile_fields(services: RuntimeServices) -> dict[str, str]:
    fields = services.field_policy.editable_fields
    if services.settings.adapters.get("employee_repo") == "zoho_people":
        mappings = services.settings.zoho.get("profile_update_fields", {})
        fields = {
            field: constraints
            for field, constraints in fields.items()
            if isinstance(mappings, dict) and mappings.get(field)
        }
    return {
        field: "phone number" if field == "phone" else field.replace("_", " ") for field in fields
    }


def match_profile_field(text: str, labels: dict[str, str]) -> str | None:
    name = " ".join(text.casefold().strip(" .?!").replace("_", " ").split())
    return next(
        (field for field, label in labels.items() if name in {field.replace("_", " "), label}),
        None,
    )
