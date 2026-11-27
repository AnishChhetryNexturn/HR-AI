from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from hr_ai.application.runtime import RuntimeServices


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
