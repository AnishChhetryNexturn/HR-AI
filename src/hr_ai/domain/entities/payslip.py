from pydantic import BaseModel, ConfigDict


class Payslip(BaseModel):
    """Payroll summary for a period."""

    model_config = ConfigDict(frozen=True)

    employee_id: str
    period: str
    currency: str
    gross_pay: float
    deductions: float
    net_pay: float
