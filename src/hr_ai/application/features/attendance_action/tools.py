from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from hr_ai.application.runtime import RuntimeServices
from hr_ai.domain.entities.attendance import AttendanceEntry, AttendanceLocation
from hr_ai.domain.entities.audit import AuditEvent
from hr_ai.domain.errors import ConflictError


def current_attendance_time(services: RuntimeServices) -> datetime:
    """Return the current time in the organization's configured attendance timezone."""
    attendance = services.settings.zoho.get("attendance", {})
    timezone = attendance.get("timezone", "Asia/Kolkata") if isinstance(attendance, dict) else None
    if not isinstance(timezone, str) or not timezone:
        raise ValueError("A valid attendance timezone must be configured.")
    try:
        return datetime.now(ZoneInfo(timezone))
    except ZoneInfoNotFoundError as exc:
        raise ValueError("The configured attendance timezone is not available.") from exc


def record_attendance_punch(
    services: RuntimeServices,
    employee_id: str,
    punch_type: Literal["check_in", "check_out"],
    location: AttendanceLocation,
    punch_time: datetime | None = None,
) -> AttendanceEntry:
    """Check current punch state, record a GPS-tagged punch, and audit the write."""
    timestamp = punch_time or current_attendance_time(services)
    entries = services.attendance_repo.get_entries(employee_id, timestamp.date(), timestamp.date())
    open_entries = [entry for entry in entries if entry.check_in and entry.check_out is None]
    if punch_type == "check_in" and open_entries:
        raise ConflictError("You already have an open check-in today.")
    if punch_type == "check_out" and len(open_entries) != 1:
        raise ConflictError("You need exactly one open check-in before checking out.")
    entry = services.attendance_repo.record_punch(employee_id, punch_type, timestamp, location)
    services.auditor.record(
        AuditEvent(
            employee_id=employee_id,
            action=f"attendance_{punch_type}",
            details={"attendance_date": timestamp.date().isoformat()},
        )
    )
    return entry
