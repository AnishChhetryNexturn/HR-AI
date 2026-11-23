from datetime import date

from pydantic import BaseModel, ConfigDict


class AttendanceRecord(BaseModel):
    """Attendance totals for a date range."""

    model_config = ConfigDict(frozen=True)

    employee_id: str
    period_start: date
    period_end: date
    scheduled_days: float
    present_days: float
    unpaid_days: float = 0
