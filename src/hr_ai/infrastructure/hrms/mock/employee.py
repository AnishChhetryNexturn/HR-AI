import json
from pathlib import Path

from hr_ai.domain.entities.employee import Employee
from hr_ai.domain.errors import NotFoundError

_DATA = Path(__file__).parent / "data" / "employees.json"


class MockEmployeeRepository:
    """Employee repository backed by local seed JSON."""

    def __init__(self, path: Path = _DATA) -> None:
        with path.open(encoding="utf-8") as file:
            records = json.load(file)
        self._employees = {item["employee_id"]: Employee.model_validate(item) for item in records}

    def get_employee(self, employee_id: str) -> Employee:
        try:
            return self._employees[employee_id]
        except KeyError as exc:
            raise NotFoundError(f"Employee {employee_id!r} was not found") from exc

    def update_profile(self, employee_id: str, changes: dict[str, str]) -> Employee:
        employee = self.get_employee(employee_id)
        updated = employee.model_copy(update={"attributes": {**employee.attributes, **changes}})
        self._employees[employee_id] = updated
        return updated
