from hr_ai.application.runtime import RuntimeServices


def check_eligibility(
    services: RuntimeServices, employee_id: str, leave_type: str, requested_days: float
) -> dict[str, str | bool | float]:
    """Check eligibility for the authenticated employee."""
    balance = services.leave_repo.get_balance(employee_id, leave_type)
    return {
        "eligible": 0 < requested_days <= balance.available_days,
        "available_days": balance.available_days,
    }
