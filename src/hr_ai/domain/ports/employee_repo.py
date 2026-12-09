from typing import Protocol, runtime_checkable

from hr_ai.domain.entities.employee import Employee


class EmployeeRepository(Protocol):
    """Read employee records."""

    def get_employee(self, employee_id: str) -> Employee: ...

    def update_profile(self, employee_id: str, changes: dict[str, str]) -> Employee: ...


@runtime_checkable
class ReportingLeadOptions(Protocol):
    def get_reporting_lead_options(self, employee_id: str, field: str) -> dict[str, str]: ...
