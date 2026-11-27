from datetime import date

from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.leave import LeaveRequest


def format_leave_balances(services: RuntimeServices, employee_id: str) -> str:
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

    lines = ["**Your leave balances:**"]
    for category in services.leave_rules.leave_categories:
        balance = services.leave_repo.get_balance(employee_id, category)
        leave_name = names.get(balance.leave_type, balance.leave_type.replace("_", " ").title())
        lines.append(
            f"- {leave_name}: **{_format_days(balance.available_days)} available** "
            f"({_format_days(balance.used_days)} used)"
        )

    return "\n".join(lines)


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
