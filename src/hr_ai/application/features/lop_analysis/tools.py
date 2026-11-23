from calendar import monthrange
from datetime import date

from hr_ai.application.runtime import RuntimeServices


def analyze_lop(services: RuntimeServices, employee_id: str) -> dict[str, float]:
    """Calculate an estimate from mock attendance and payroll data."""
    period = services.settings.payroll.get("default_period")
    if period is None:
        raise ValueError("A payroll default_period must be configured")
    payslip = services.payroll_repo.get_payslip(employee_id, period)
    year, month = (int(value) for value in period.split("-"))
    start_date = date(year, month, 1)
    end_date = date(year, month, monthrange(year, month)[1])
    attendance = services.attendance_repo.get_summary(employee_id, start_date, end_date)
    return services.lop_analyzer.analyze(attendance, payslip.gross_pay)
