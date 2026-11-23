from datetime import date
from typing import Protocol

from hr_ai.domain.entities.attendance import AttendanceRecord


class AttendanceRepository(Protocol):
    """Read attendance summaries."""

    def get_summary(
        self, employee_id: str, start_date: date, end_date: date
    ) -> AttendanceRecord: ...
