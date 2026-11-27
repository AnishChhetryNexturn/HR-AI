from datetime import date, datetime

from pydantic import BaseModel, ConfigDict

# from pydantic import Field


class AttendanceEntry(BaseModel):
    """An employee's daily attendance punches."""

    model_config = ConfigDict(frozen=True)

    employee_id: str
    attendance_date: date
    check_in: datetime | None = None
    check_out: datetime | None = None


# class AttendanceLocation(BaseModel):
#     """GPS coordinates and optional accuracy supplied for an attendance punch."""

#     model_config = ConfigDict(frozen=True)

#     latitude: float = Field(ge=-90, le=90)
#     longitude: float = Field(ge=-180, le=180)
#     accuracy: float | None = Field(default=None, ge=0)
#     altitude: float | None = None


class AttendanceRecord(BaseModel):
    """Attendance totals for a date range."""

    model_config = ConfigDict(frozen=True)

    employee_id: str
    period_start: date
    period_end: date
    scheduled_days: float
    present_days: float
    unpaid_days: float = 0
