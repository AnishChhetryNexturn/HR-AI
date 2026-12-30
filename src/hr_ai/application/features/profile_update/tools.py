import re

from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.ports.employee_repo import ReportingLeadOptions
from hr_ai.domain.services.reporting_leads import REPORTING_LEAD_FIELDS

PROFILE_FIELD_LABELS = {
    "phone": "personal mobile number",
    "work_phone": "work phone number",
    "address": "permanent address",
    "present_address": "present address",
    "nickname": "nickname",
    "personal_email": "personal email address",
    "nearest_airport_city": "nearest major city with an airport",
    "reporting_lead": "Reporting Lead",
    "project_lead": "Project Lead",
}

_FIELD_ALIASES = {
    "phone number": "phone",
    "mobile": "phone",
    "mobile number": "phone",
    "personal mobile": "phone",
    "personal phone": "phone",
    "personal phone number": "phone",
    "nick name": "nickname",
    "personal email id": "personal_email",
    "nearest major city name with airport": "nearest_airport_city",
    "nearest major city with airport": "nearest_airport_city",
    "nearest major city with an airport": "nearest_airport_city",
    "nearest major city name with an airport": "nearest_airport_city",
    "nearest airport": "nearest_airport_city",
    "nearest airport city": "nearest_airport_city",
    "reporting to": "reporting_lead",
    "second reporting to": "project_lead",
}


_PHONE_FORMAT = re.compile(r"\+?(?:[0-9]|\([0-9]+\))(?:[ .-]?(?:[0-9]|\([0-9]+\)))*")
_EMAIL_LOCAL = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*")
_DOMAIN_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")


def valid_profile_phone(value: str, *, mobile: bool) -> bool:
    if len(value) > 32 or not _PHONE_FORMAT.fullmatch(value):
        return False
    digits = re.sub(r"[^0-9]", "", value)
    minimum = 10 if mobile else 7
    return minimum <= len(digits) <= 15 and not (value.startswith("+") and digits.startswith("0"))


def valid_profile_email(value: str) -> bool:
    local, _, domain = value.partition("@")
    labels = domain.split(".")
    return (
        len(value) <= 254
        and len(local) <= 64
        and bool(_EMAIL_LOCAL.fullmatch(local))
        and len(labels) >= 2
        and all(_DOMAIN_LABEL.fullmatch(label) for label in labels)
        and len(labels[-1]) >= 2
        and not labels[-1].isdigit()
    )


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
    supports_lookups = isinstance(services.employee_repo, ReportingLeadOptions)
    fields = {
        field: constraints
        for field, constraints in fields.items()
        if field not in REPORTING_LEAD_FIELDS or supports_lookups
    }
    if services.settings.adapters.get("employee_repo") == "zoho_people":
        mappings = services.settings.zoho.get("profile_update_fields", {})
        fields = {
            field: constraints
            for field, constraints in fields.items()
            if isinstance(mappings, dict) and mappings.get(field)
        }
    return {field: PROFILE_FIELD_LABELS.get(field, field.replace("_", " ")) for field in fields}


def match_profile_field(text: str, labels: dict[str, str]) -> str | None:
    name = " ".join(text.casefold().strip(" .?!").replace("_", " ").split())
    alias = _FIELD_ALIASES.get(name)
    if alias in labels:
        return alias
    return next(
        (
            field
            for field, label in labels.items()
            if name in {field.replace("_", " "), label.casefold()}
        ),
        None,
    )
