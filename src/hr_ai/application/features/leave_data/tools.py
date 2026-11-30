import re
from datetime import date

from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.leave import LeaveRequest
from hr_ai.domain.errors import NotFoundError


def format_leave_balances(
    services: RuntimeServices, employee_id: str, leave_type: str | None = None, message: str = ""
) -> str:
    """Fetch and format the employee's configured balances."""
    names: dict[str, str] = {}
    if services.settings.adapters.get("leave_repo") == "zoho_people":
        configured_names = services.settings.zoho.get("leave_type_names", {})
        if isinstance(configured_names, dict):
            names = {
                category: name
                for category, name in configured_names.items()
                if isinstance(category, str) and isinstance(name, str)
            }

    categories = services.leave_rules.leave_categories
    labels = {key: names.get(key, key.replace("_", " ").title()) for key in categories}
    requested = re.search(
        r"\b(?:how much|balance (?:for|of)|(?:check|show)(?: me)? my)\s+(?:my\s+)?"
        r"(?!remaining leave\b|available leave\b|unused leave\b)"
        r"([a-z]+(?:[ -][a-z]+){0,2} leave)\b",
        message,
        re.IGNORECASE,
    )
    if requested:
        label = requested[1].title()
        leave_type = next(
            (
                key
                for key, name in labels.items()
                if name.casefold().removesuffix(" leave") == label.casefold().removesuffix(" leave")
            ),
            None,
        )
        if leave_type is None:
            return f"**{label}** isn't listed as a leave type for your account."
    if leave_type is not None and leave_type not in categories:
        return "Which leave type should I check? Choose a leave type configured for your account."
    lines = ["**Your leave balances:**"]
    for category in (leave_type,) if leave_type else categories:
        try:
            balance = services.leave_repo.get_balance(employee_id, category)
        except NotFoundError:
            if leave_type:
                return f"I couldn't find a **{labels[category]}** balance for your account."
            continue
        leave_name = labels[category]
        lines.append(
            f"- {leave_name}: **{_format_days(balance.available_days)} available** "
            f"({_format_days(balance.used_days)} used)"
        )

    return "\n".join(lines) if len(lines) > 1 else "No leave balances are available."


def format_leave_requests(requests: list[LeaveRequest]) -> str:
    """Display recorded leave requests and their provider-reported statuses."""
    if not requests:
        return "No leave requests on record for this year."
    lines = ["**Leave requests on record:**"]
    for request in requests:
        leave_name = request.leave_type.replace("_", " ").title()
        status = (request.status or "").strip().replace("_", " ").title() or "Unavailable"
        dates = _format_date(request.start_date)
        if request.end_date != request.start_date:
            dates += f" to {_format_date(request.end_date)}"
        lines.append(
            f"- {leave_name}: {_format_days(request.requested_days)} requested, "
            f"{dates} · Status: **{status}**"
        )
    return "\n".join(lines)


def _format_days(days: float) -> str:
    amount = str(int(days)) if days.is_integer() else f"{days:g}"
    unit = "day" if days == 1 else "days"
    return f"{amount} {unit}"


def _format_date(value: date) -> str:
    return f"{value.strftime('%b')} {value.day}, {value.year}"
