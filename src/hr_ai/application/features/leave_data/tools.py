from hr_ai.application.runtime import RuntimeServices


def get_leave_data(services: RuntimeServices, employee_id: str) -> dict[str, object]:
    """Return all configured category balances and the employee's request list."""
    balances = [
        services.leave_repo.get_balance(employee_id, category)
        for category in services.leave_rules.leave_categories
    ]
    requests = services.leave_repo.get_requests(employee_id)
    return {
        "balances": [item.model_dump(mode="json") for item in balances],
        "requests": [item.model_dump(mode="json") for item in requests],
    }
