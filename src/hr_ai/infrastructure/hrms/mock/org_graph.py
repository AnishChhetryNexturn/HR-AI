from hr_ai.domain.entities.employee import Employee


class MockOrganizationGraph:
    """Resolve manager relationships from the employee repository."""

    def __init__(self, employees: dict[str, Employee]) -> None:
        self._employees = employees

    def get_manager_id(self, employee_id: str) -> str | None:
        employee = self._employees.get(employee_id)
        return employee.manager_id if employee else None
