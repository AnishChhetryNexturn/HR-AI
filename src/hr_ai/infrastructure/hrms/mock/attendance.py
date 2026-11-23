import json
from datetime import date
from pathlib import Path

from hr_ai.domain.entities.attendance import AttendanceRecord
from hr_ai.domain.errors import NotFoundError

_DATA = Path(__file__).parent / "data" / "attendance.json"


class MockAttendanceRepository:
    """Attendance repository backed by a seeded summary."""

    def __init__(self, path: Path = _DATA) -> None:
        with path.open(encoding="utf-8") as file:
            self._record = AttendanceRecord.model_validate(json.load(file))

    def get_summary(self, employee_id: str, start_date: date, end_date: date) -> AttendanceRecord:
        if employee_id != self._record.employee_id:
            raise NotFoundError(f"Attendance for {employee_id!r} was not found")
        return self._record
