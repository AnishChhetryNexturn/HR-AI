from datetime import date, datetime
from typing import Literal, Protocol

from hr_ai.domain.entities.attendance import AttendanceEntry, AttendanceLocation, AttendanceRecord


class AttendanceRepository(Protocol):
    """Read attendance summaries."""

    def get_summary(
        self, employee_id: str, start_date: date, end_date: date
    ) -> AttendanceRecord: ...

    def get_entries(
        self, employee_id: str, start_date: date, end_date: date
    ) -> list[AttendanceEntry]: ...

    def record_punch(
        self,
        employee_id: str,
        punch_type: Literal["check_in", "check_out"],
        punch_time: datetime,
        location: AttendanceLocation,
    ) -> AttendanceEntry: ...
