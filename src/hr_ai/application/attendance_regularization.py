from datetime import date, datetime, time

from pydantic import BaseModel, Field, StrictBool

from hr_ai.domain.entities.attendance import AttendanceEntry
from hr_ai.domain.entities.regularization import (
    AttendanceCorrection,
    MissingPunch,
    RegularizationRange,
    RegularizationReason,
)
from hr_ai.domain.errors import ConflictError, IntegrationError
from hr_ai.domain.ports.attendance_repo import AttendanceRepository


class RegularizationConfirmation(BaseModel):
    punch: MissingPunch
    expected: AttendanceCorrection
    confirmed: StrictBool


class RegularizationRangeDraft(BaseModel):
    window: RegularizationRange
    punches: list[MissingPunch] = Field(min_length=1, max_length=31)


class RegularizationRangeConfirmation(RegularizationRangeDraft):
    expected: list[AttendanceCorrection] = Field(min_length=1, max_length=31)
    confirmed: StrictBool


def prepare_correction(
    repository: AttendanceRepository, employee_id: str, punch: MissingPunch, now: datetime
) -> AttendanceCorrection:
    """Resolve one missing-punch correction from the employee's current attendance."""
    day = punch.worked_date
    if day > now.date():
        raise ValueError("Select today or a past worked date.")
    entries = _get_entries(repository, employee_id, day, day)
    return _resolve_correction(punch, entries, now)


def prepare_range(
    repository: AttendanceRepository,
    employee_id: str,
    window: RegularizationRange,
    punches: list[MissingPunch],
    now: datetime,
) -> list[AttendanceCorrection]:
    """Validate every selected date before returning a range preview."""
    dates = {punch.worked_date for punch in punches}
    if not dates:
        raise ValueError("Select at least one worked date.")
    if len(dates) != len(punches):
        raise ValueError("Select each worked date only once.")
    if any(not window.start_date <= day <= window.end_date for day in dates):
        raise ValueError("Every correction must be within the selected range.")
    if any(day > now.date() for day in dates):
        raise ValueError("Select today or a past worked date.")
    entries_by_date: dict[date, list[AttendanceEntry]] = {}
    start, end = min(dates), max(dates)
    for entry in _get_entries(repository, employee_id, start, end):
        if not start <= entry.attendance_date <= end:
            raise IntegrationError("Zoho returned attendance outside the requested dates.")
        entries_by_date.setdefault(entry.attendance_date, []).append(entry)
    corrections = []
    for punch in sorted(punches, key=lambda item: item.worked_date):
        try:
            corrections.append(
                _resolve_correction(punch, entries_by_date.get(punch.worked_date, []), now)
            )
        except (ConflictError, ValueError) as exc:
            raise type(exc)(f"{punch.worked_date}: {exc}") from exc
    return corrections


def _get_entries(
    repository: AttendanceRepository, employee_id: str, start: date, end: date
) -> list[AttendanceEntry]:
    try:
        return repository.get_entries(employee_id, start, end)
    except (RuntimeError, ValueError) as exc:
        raise IntegrationError("Zoho returned invalid attendance entries.") from exc


def _resolve_correction(
    punch: MissingPunch, entries: list[AttendanceEntry], now: datetime
) -> AttendanceCorrection:
    day = punch.worked_date
    for value in (punch.missing_time, punch.check_out_time):
        if value is not None and (value.tzinfo is not None or value.second or value.microsecond):
            raise ValueError("Enter local punch times to the nearest minute.")
    if len(entries) > 1 or any(entry.attendance_date != day for entry in entries):
        raise ConflictError("Multiple or unexpected attendance entries exist for this date.")

    def local_time(value: datetime | None) -> time | None:
        if value is None:
            return None
        local = value.astimezone(now.tzinfo) if value.tzinfo is not None else value
        if local.date() != day:
            raise ConflictError("Overnight attendance must be regularized in Zoho People.")
        return local.time().replace(second=0, microsecond=0)

    check_in = local_time(entries[0].check_in) if entries else None
    check_out = local_time(entries[0].check_out) if entries else None
    missing_in = punch.reason == RegularizationReason.FORGOT_CHECK_IN
    if check_in is None and check_out is None:
        if not missing_in or punch.check_out_time is None:
            raise ValueError(
                "No punches are recorded. Select Forgot to check-in and enter both times."
            )
        check_in, check_out = punch.missing_time, punch.check_out_time
    elif punch.check_out_time is not None:
        raise ValueError("Leave the extra check-out time blank when a punch is already recorded.")
    elif missing_in and check_in is None:
        check_in = punch.missing_time
    elif not missing_in and check_out is None:
        check_out = punch.missing_time
    else:
        raise ConflictError("Recorded punches do not match the selected missing-punch reason.")
    assert check_in is not None and check_out is not None
    if check_out <= check_in:
        raise ValueError("Check-out must be after check-in on the worked date.")
    if day == now.date() and check_out > now.time():
        raise ValueError("Both proposed punches must already have occurred.")
    return AttendanceCorrection(
        worked_date=day,
        check_in=check_in,
        check_out=check_out,
        reason=punch.reason,
        description=(punch.description or "").strip() or None,
    )
