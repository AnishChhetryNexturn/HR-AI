import json
from pathlib import Path

from hr_ai.domain.entities.payslip import Payslip
from hr_ai.domain.errors import NotFoundError

_DATA = Path(__file__).parent / "data" / "payroll.json"


class MockPayrollRepository:
    """Payroll repository backed by a seeded payslip."""

    def __init__(self, path: Path = _DATA) -> None:
        with path.open(encoding="utf-8") as file:
            self._record = Payslip.model_validate(json.load(file))

    def get_payslip(self, employee_id: str, period: str) -> Payslip:
        if employee_id != self._record.employee_id or period != self._record.period:
            raise NotFoundError(f"Payslip for {employee_id!r} and {period!r} was not found")
        return self._record
