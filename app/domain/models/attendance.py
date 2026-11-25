from dataclasses import dataclass
from datetime import date, datetime


@dataclass
class AttendanceRecord:
    attendance_id: str
    attendance_date: date
    check_in: datetime | None = None
    check_out: datetime | None = None
    status: str | None = None
    total_hours: float | None = None
    lop_days: float | None = None