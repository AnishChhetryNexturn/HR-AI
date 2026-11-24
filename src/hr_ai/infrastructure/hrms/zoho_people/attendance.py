from datetime import date
from typing import Any

from hr_ai.domain.entities.attendance import AttendanceRecord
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
