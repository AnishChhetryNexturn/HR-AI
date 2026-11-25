from calendar import monthrange
from datetime import date, datetime, timedelta
from typing import Any, Literal

from hr_ai.domain.entities.attendance import (
    AttendanceEntry,
    AttendanceLocation,
    AttendanceRecord,
)
from hr_ai.domain.errors import NotFoundError
from hr_ai.infrastructure.hrms.zoho_people.client import ZohoPeopleClient


class ZohoAttendanceRepository:
    """Attendance summaries backed by Zoho People attendance reports."""

    def __init__(
        self,
        client: ZohoPeopleClient,
        present_statuses: set[str],
        unpaid_statuses: set[str],
        scheduled_statuses: set[str],
    ) -> None:
        self._client = client
        self._present_statuses = {status.casefold() for status in present_statuses}
        self._unpaid_statuses = {status.casefold() for status in unpaid_statuses}
        self._scheduled_statuses = {status.casefold() for status in scheduled_statuses}

    def get_summary(self, employee_id: str, start_date: date, end_date: date) -> AttendanceRecord:
        """Summarize Zoho's per-day attendance report over the requested period."""
        result = self._client.get(
            employee_id,
            "/people/api/attendance/getUserReport",
            params={
                "sdate": start_date.isoformat(),
                "edate": end_date.isoformat(),
                "emailId": self._client.token_provider.get_employee_email(employee_id),
                "dateFormat": "yyyy-MM-dd",
            },
        )
        report: Any = result.get("attendanceDetails", result)
        if not isinstance(report, dict):
            raise RuntimeError("Zoho attendance report returned an invalid response")
        statuses = [
            str(item.get("Status", "")).casefold()
            for item in report.values()
            if isinstance(item, dict)
        ]
        scheduled = [status for status in statuses if status in self._scheduled_statuses]
        if not scheduled:
            raise NotFoundError(f"Attendance for {employee_id!r} was not found")
        return AttendanceRecord(
            employee_id=employee_id,
            period_start=start_date,
            period_end=end_date,
            scheduled_days=float(len(scheduled)),
            present_days=float(sum(status in self._present_statuses for status in statuses)),
            unpaid_days=float(sum(status in self._unpaid_statuses for status in statuses)),
        )

    def get_entries(
        self, employee_id: str, start_date: date, end_date: date
    ) -> list[AttendanceEntry]:
        if start_date > end_date:
            raise ValueError("Start date cannot be after end date.")
        record_id = self._client.token_provider.get_employee_record_id(employee_id)
        entries: list[AttendanceEntry] = []
        current_date = start_date
        while current_date <= end_date:
            chunk_end = min(
                end_date,
                date(
                    current_date.year,
                    current_date.month,
                    monthrange(current_date.year, current_date.month)[1],
                ),
            )
            result = self._client.get(
                employee_id,
                "/api/v3/attendance/entries",
                params={
                    "employee_zoho_id": record_id,
                    "from_date": current_date.strftime("%d-%b-%Y"),
                    "to_date": chunk_end.strftime("%d-%b-%Y"),
                },
            )
            if str(result.get("status", "")).casefold() != "success":
                raise RuntimeError(
                    f"Zoho attendance entries failed: {result.get('message', 'unknown error')}"
                )
            records = result.get("data")
            if not isinstance(records, list):
                raise RuntimeError("Zoho returned an invalid attendance entries response")
            for item in records:
                if not isinstance(item, dict):
                    raise RuntimeError("Zoho returned an invalid attendance entry")
                employee = item.get("employee")
                if not isinstance(employee, dict) or str(employee.get("zoho_id", "")) != record_id:
                    raise RuntimeError("Zoho returned attendance for a different employee")
                try:
                    attendance_date = datetime.strptime(str(item["origin_day"]), "%d-%b-%Y").date()
                    punches = {
                        key: self._parse_punch(item.get(key)) for key in ("punch_in", "punch_out")
                    }
                except (KeyError, TypeError, ValueError) as exc:
                    raise RuntimeError("Zoho returned an invalid attendance entry") from exc
                entries.append(
                    AttendanceEntry(
                        employee_id=employee_id,
                        attendance_date=attendance_date,
                        check_in=punches["punch_in"],
                        check_out=punches["punch_out"],
                    )
                )
            current_date = date.fromordinal(chunk_end.toordinal() + 1)
        return entries

    def record_punch(
        self,
        employee_id: str,
        punch_type: Literal["check_in", "check_out"],
        punch_time: datetime,
        location: AttendanceLocation,
    ) -> AttendanceEntry:
        if punch_time.tzinfo is None:
            raise ValueError("Attendance punch time must include a timezone.")
        today = punch_time.date()
        entries = self.get_entries(employee_id, today, today)
        open_entries = [entry for entry in entries if entry.check_in and entry.check_out is None]
        if punch_type == "check_in" and open_entries:
            raise ValueError("An open check-in already exists. Check out before checking in.")
        if punch_type == "check_out" and len(open_entries) != 1:
            raise ValueError("Exactly one open check-in is required before checking out.")
        original_open_entry = open_entries[0] if punch_type == "check_out" else None

        punch_field = "checkIn" if punch_type == "check_in" else "checkOut"
        data = {
            "dateFormat": "dd/MM/yyyy HH:mm:ss",
            punch_field: punch_time.strftime("%d/%m/%Y %H:%M:%S"),
            "empId": employee_id,
            "latitude": str(location.latitude),
            "longitude": str(location.longitude),
        }
        if location.accuracy is not None:
            data["accuracy"] = str(location.accuracy)
        if location.altitude is not None:
            data["altitude"] = str(location.altitude)
        self._client.post_allowing_non_object_success(
            employee_id,
            "/people/api/attendance",
            data=data,
        )

        verified_entries = self.get_entries(employee_id, today, today)
        expected = "check_in" if punch_type == "check_in" else "check_out"
        verified = next(
            (
                entry
                for entry in verified_entries
                if (timestamp := getattr(entry, expected)) is not None
                and ZohoAttendanceRepository._within_punch_tolerance(timestamp, punch_time)
                and (
                    original_open_entry is None
                    or (
                        entry.attendance_date == original_open_entry.attendance_date
                        and entry.check_in is not None
                        and original_open_entry.check_in is not None
                        and ZohoAttendanceRepository._same_minute(
                            entry.check_in,
                            original_open_entry.check_in,
                        )
                    )
                )
            ),
            None,
        )
        if verified is None:
            raise RuntimeError(
                f"Zoho accepted the {punch_type.replace('_', '-')} request, "
                "but the attendance entry could not be verified. Check Zoho before retrying."
            )
        return verified

    @staticmethod
    def _same_minute(first: datetime, second: datetime) -> bool:
        return first.strftime("%Y-%m-%d %H:%M") == second.strftime("%Y-%m-%d %H:%M")

    @staticmethod
    def _within_punch_tolerance(saved_time: datetime, punch_time: datetime) -> bool:
        saved_minute = saved_time.replace(second=0, microsecond=0, tzinfo=None)
        submitted_minute = punch_time.replace(second=0, microsecond=0, tzinfo=None)
        return abs(saved_minute - submitted_minute) <= timedelta(minutes=1)

    @staticmethod
    def _parse_punch(value: Any) -> datetime | None:
        if not isinstance(value, dict) or not value.get("punch"):
            return None
        raw = str(value["punch"])
        for date_format in ("%d-%b-%Y %I:%M %p", "%d/%m/%Y %H:%M:%S"):
            try:
                return datetime.strptime(raw, date_format)
            except ValueError:
                continue
        raise ValueError("Invalid Zoho attendance punch timestamp")
