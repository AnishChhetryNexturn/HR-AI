from typing import Protocol

from hr_ai.domain.entities.employee import Employee


class EmployeeRepository(Protocol):
    """Read employee records."""

    def get_employee(self, employee_id: str) -> Employee: ...

    def update_profile(self, employee_id: str, changes: dict[str, str]) -> Employee: ...
