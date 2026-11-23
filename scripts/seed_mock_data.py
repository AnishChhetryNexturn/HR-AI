"""Validate bundled mock seed records."""

import json
import logging
from pathlib import Path

from hr_ai.domain.entities.attendance import AttendanceRecord
from hr_ai.domain.entities.employee import Employee
from hr_ai.domain.entities.leave import LeaveBalance, LeaveRequest
from hr_ai.domain.entities.payslip import Payslip

logger = logging.getLogger(__name__)
MOCK_DATA = (
    Path(__file__).parents[1] / "src" / "hr_ai" / "infrastructure" / "hrms" / "mock" / "data"
)


def main() -> None:
    """Validate all seed JSON against boundary entities."""
    employees = json.loads((MOCK_DATA / "employees.json").read_text(encoding="utf-8"))
    leave = json.loads((MOCK_DATA / "leave.json").read_text(encoding="utf-8"))
    Employee.model_validate(employees[0])
    for item in leave["balances"]:
        LeaveBalance.model_validate(item)
    for item in leave["requests"]:
        LeaveRequest.model_validate(item)
    AttendanceRecord.model_validate(
        json.loads((MOCK_DATA / "attendance.json").read_text(encoding="utf-8"))
    )
    Payslip.model_validate(json.loads((MOCK_DATA / "payroll.json").read_text(encoding="utf-8")))
    logger.info("Mock seed data validated.")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
