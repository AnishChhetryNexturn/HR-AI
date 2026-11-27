import json
from datetime import date

# from datetime import datetime
from pathlib import Path

# from typing import Literal
from hr_ai.domain.entities.attendance import (
    AttendanceEntry,
    # AttendanceLocation,
    AttendanceRecord,
)
from hr_ai.domain.errors import NotFoundError

_DATA = Path(__file__).parent / "data" / "attendance.json"


class MockAttendanceRepository:
    """Attendance repository backed by a seeded summary."""

    def __init__(self, path: Path = _DATA) -> None:
        with path.open(encoding="utf-8") as file:
            self._record = AttendanceRecord.model_validate(json.load(file))
        self._entries: list[AttendanceEntry] = []

    def get_summary(self, employee_id: str, start_date: date, end_date: date) -> AttendanceRecord:
        if employee_id != self._record.employee_id:
            raise NotFoundError(f"Attendance for {employee_id!r} was not found")
        return self._record

    def get_entries(
        self, employee_id: str, start_date: date, end_date: date
    ) -> list[AttendanceEntry]:
        if employee_id != self._record.employee_id:
            raise NotFoundError(f"Attendance for {employee_id!r} was not found")
        return [entry for entry in self._entries if start_date <= entry.attendance_date <= end_date]

    # def record_punch(
    #     self,
    #     employee_id: str,
    #     punch_type: Literal["check_in", "check_out"],
    #     punch_time: datetime,
    #     location: AttendanceLocation,
    # ) -> AttendanceEntry:
    #     del location
    #     day = punch_time.date()
    #     entries = self.get_entries(employee_id, day, day)
    #     open_entries = [entry for entry in entries if entry.check_in and entry.check_out is None]
    #     if punch_type == "check_in":
    #         if open_entries:
    #             raise ValueError("An open check-in already exists.")
    #         entry = AttendanceEntry(
    #             employee_id=employee_id,
    #             attendance_date=day,
    #             check_in=punch_time,
    #         )
    #         self._entries.append(entry)
    #         return entry
    #     if len(open_entries) != 1:
    #         raise ValueError("Exactly one open check-in is required before checking out.")
    #     entry = open_entries[0].model_copy(update={"check_out": punch_time})
    #     self._entries[self._entries.index(open_entries[0])] = entry
    #     return entry
