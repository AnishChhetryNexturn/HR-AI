from datetime import date

from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.leave import LeaveBalance, LeaveRequest


def get_leave_data(
    services: RuntimeServices,
    employee_id: str,
) -> tuple[list[LeaveBalance], list[LeaveRequest]]:
    """Return configured leave balances and the employee's request list."""
    balances = [
        services.leave_repo.get_balance(employee_id, category)
        for category in services.leave_rules.leave_categories
    ]
    requests = services.leave_repo.get_requests(employee_id)
    return balances, requests


def format_leave_data(
    services: RuntimeServices,
    balances: list[LeaveBalance],
    requests: list[LeaveRequest],
) -> str:
    """Format leave balances and requests as a concise employee-facing answer."""
    names: dict[str, str] = {}
    if services.settings.adapters.get("leave_repo") == "zoho_people":
        configured_names = services.settings.zoho.get("leave_type_names", {})
        if isinstance(configured_names, dict):
            names = {
                category: name
                for category, name in configured_names.items()
                if isinstance(category, str) and isinstance(name, str)
            }

    lines = ["Your leave balances:"]
    for balance in balances:
        leave_name = names.get(balance.leave_type, balance.leave_type.replace("_", " ").title())
        lines.append(
            f"- {leave_name}: {_format_days(balance.available_days)} available "
            f"({_format_days(balance.used_days)} used)"
        )

    if requests:
        lines.extend(["", "Leave requests on record:"])
        for request in requests:
            leave_name = request.leave_type.replace("_", " ").title()
            status = f" ({request.status})" if request.status else ""
            reference = f" · Reference: {request.request_id}" if request.request_id else ""
            lines.append(
                f"- {leave_name}: {_format_days(request.requested_days)} requested, "
                f"{_format_date(request.start_date)} to {_format_date(request.end_date)}"
                f"{status}{reference}"
            )
    else:
        lines.extend(["", "No leave requests on record for this year."])
    return "\n".join(lines)


def _format_days(days: float) -> str:
    amount = str(int(days)) if days.is_integer() else f"{days:g}"
    unit = "day" if days == 1 else "days"
    return f"{amount} {unit}"


def _format_date(value: date) -> str:
    return f"{value.strftime('%b')} {value.day}, {value.year}"
