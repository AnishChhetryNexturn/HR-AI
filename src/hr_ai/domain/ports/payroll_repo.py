from typing import Protocol

from hr_ai.domain.entities.payslip import Payslip


class PayrollRepository(Protocol):
    """Read payroll summaries."""

    def get_payslip(self, employee_id: str, period: str) -> Payslip: ...
