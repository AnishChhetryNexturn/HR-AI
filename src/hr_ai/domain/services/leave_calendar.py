from datetime import date, timedelta
from decimal import Decimal

from hr_ai.domain.entities.leave import LeaveDay, LeaveDuration

_WORKING_DAY_LEAVE_TYPES = {"earned leave", "casual leave"}
_BRIDGED_LEAVE_TYPES = {"casual leave"}


def uses_working_day_calendar(leave_type: str) -> bool:
    """Whether this leave type is charged using weekdays and public holidays."""
    normalized_type = " ".join(leave_type.casefold().split())
    return normalized_type in _WORKING_DAY_LEAVE_TYPES


def describe_nonworking_date(day: date, holidays: set[date]) -> str:
    reasons = []
    if day.weekday() >= 5:
        reasons.append("weekend")
    if day in holidays:
        reasons.append("holiday")
    return f"{day:%Y-%m-%d} ({day:%A}, {' and '.join(reasons)})"


def apply_leave_calendar(
    days: list[LeaveDay], leave_type: str, holidays: set[date]
) -> list[LeaveDay]:
    """Apply weekend and holiday charging rules used by Zoho leave policy."""
    normalized_type = " ".join(leave_type.casefold().split())
    if normalized_type not in _WORKING_DAY_LEAVE_TYPES:
        return sorted(days, key=lambda day: day.leave_date)

    def is_day_off(day: date) -> bool:
        return day.weekday() >= 5 or day in holidays

    working_days = [day for day in days if not is_day_off(day.leave_date)]
    if not working_days:
        labels = ", ".join(describe_nonworking_date(day.leave_date, holidays) for day in days)
        explanation = f"These dates are non-working days: {labels}. " if labels else ""
        raise ValueError(explanation + "Select at least one working day for this leave request.")

    chargeable_days = list(working_days)
    if normalized_type in _BRIDGED_LEAVE_TYPES:
        for first, last in zip(working_days, working_days[1:], strict=False):
            gap = [
                first.leave_date + timedelta(days=offset)
                for offset in range(1, (last.leave_date - first.leave_date).days)
            ]
            if gap and all(is_day_off(day) for day in gap):
                chargeable_days.extend(
                    LeaveDay(leave_date=day, duration=LeaveDuration.FULL_DAY) for day in gap
                )
    return sorted(chargeable_days, key=lambda day: day.leave_date)


def leave_day_count(days: list[LeaveDay]) -> Decimal:
    """Calculate the charged duration without floating-point rounding."""
    return sum(
        (
            Decimal("0.5") if day.duration == LeaveDuration.HALF_DAY else Decimal("1")
            for day in days
        ),
        Decimal("0"),
    )
