from datetime import date

from hr_ai.domain.entities.leave import (
    HalfDaySession,
    LeaveDay,
    LeaveDuration,
    LeaveRequest,
)
from hr_ai.domain.errors import LeaveOverlapError
from hr_ai.domain.rules.rule_models import LeaveCategoryRule
from hr_ai.domain.services.leave_calendar import apply_leave_calendar

_NON_COUNTED_STATUSES = {"cancelled", "canceled", "denied", "rejected", "withdrawn"}


_ACTIVE_REQUEST_STATUSES = {
    "approved",
    "pending",
    "submitted",
    "pending approval",
    "awaiting approval",
    "waiting for approval",
    "cancel pending",
    "cancellation pending",
}


def reject_overlapping_leave(
    days: list[LeaveDay], requests: list[LeaveRequest], display_names: dict[str, str]
) -> None:
    """Reject overlaps when saved dates and sessions establish a conflict."""
    conflicts = []
    request_ids: list[str] = []
    for request in requests:
        status = " ".join(
            (request.status or "").lower().replace("_", " ").replace("-", " ").split()
        )
        if status not in _ACTIVE_REQUEST_STATUSES:
            continue
        saved = {day.leave_date: day for day in request.days}
        span = (request.end_date - request.start_date).days + 1
        overlaps = []
        for day in days:
            existing = saved.get(day.leave_date)
            if existing is not None:
                overlap = (
                    existing.duration == LeaveDuration.FULL_DAY
                    or day.duration == LeaveDuration.FULL_DAY
                    or existing.session == day.session
                )
            else:
                overlap = (
                    not saved
                    and request.start_date <= day.leave_date <= request.end_date
                    and (
                        request.requested_days == span
                        or span == 1
                        and request.requested_days == 0.5
                        and day.duration == LeaveDuration.FULL_DAY
                    )
                )
            if overlap:
                overlaps.append(day.leave_date)
        if overlaps:
            dates = ", ".join(f"{value:%Y-%m-%d}" for value in sorted(overlaps))
            name = display_names.get(
                request.leave_type, request.leave_type.replace("_", " ").title()
            )
            reference = f", request {request.request_id}" if request.request_id else ""
            if request.request_id and request.request_id not in request_ids:
                request_ids.append(request.request_id)
            conflicts.append(f"{dates}: {name} ({status.title()}{reference})")
    if conflicts:
        raise LeaveOverlapError(
            "A leave request already exists for the following date(s).\n"
            + "\n".join(f"- {conflict}" for conflict in conflicts)
            + "\nChoose different dates or review the existing request.",
            request_ids,
        )


def validate_leave_request_policy(
    *,
    rule: LeaveCategoryRule,
    leave_type: str,
    display_name: str,
    requested_days: list[LeaveDay],
    existing_requests: list[LeaveRequest],
    holidays: set[date],
    today: date,
) -> None:
    """Enforce request timing and date-based quotas from one leave category rule."""
    _validate_request_dates(rule, display_name, requested_days, today)

    quotas = (
        ("month", rule.max_days_per_month, "calendar month"),
        ("week", rule.max_days_per_week, "calendar week"),
        ("year", rule.max_days_per_year, "calendar year"),
    )
    active_quotas = [(period, limit, label) for period, limit, label in quotas if limit is not None]
    if not active_quotas:
        return

    leave_names = {leave_type.casefold(), display_name.casefold()}
    matching_requests = [
        request
        for request in existing_requests
        if request.leave_type.casefold() in leave_names
        and (request.status or "").strip().casefold() not in _NON_COUNTED_STATUSES
    ]
    existing_days = [
        day
        for request in matching_requests
        for day in _saved_request_days(request, display_name, holidays)
    ]

    for period, limit, period_label in active_quotas:
        existing_usage = _period_usage(existing_days, period)
        requested_usage = _period_usage(requested_days, period)
        for bucket, amount in requested_usage.items():
            total = existing_usage.get(bucket, 0) + amount
            if total > limit:
                raise ValueError(
                    f"{display_name} is limited to {limit:g} leave days per {period_label}; "
                    f"this request would bring the total to {total:g}."
                )


def _validate_request_dates(
    rule: LeaveCategoryRule,
    display_name: str,
    requested_days: list[LeaveDay],
    today: date,
) -> None:
    if rule.minimum_notice_days is None and rule.backdate_window_days is None:
        return

    for day in requested_days:
        days_until_leave = (day.leave_date - today).days
        if days_until_leave > 0:
            if rule.minimum_notice_days is not None and days_until_leave < rule.minimum_notice_days:
                raise ValueError(
                    f"{display_name} must be requested at least "
                    f"{rule.minimum_notice_days} day(s) in advance. "
                    f"{day.leave_date:%Y-%m-%d} is only {days_until_leave} day(s) away."
                )
        elif rule.backdate_window_days is None:
            raise ValueError(
                f"{display_name} cannot be requested for "
                f"{'today' if days_until_leave == 0 else 'a past date'}. "
                f"The requested date is {day.leave_date:%Y-%m-%d}."
            )
        elif -days_until_leave > rule.backdate_window_days:
            raise ValueError(
                f"{display_name} can only be requested within "
                f"{rule.backdate_window_days} day(s) after the leave date. "
                f"{day.leave_date:%Y-%m-%d} is {-days_until_leave} day(s) ago."
            )


def _saved_request_days(
    request: LeaveRequest,
    display_name: str,
    holidays: set[date],
) -> list[LeaveDay]:
    if request.days:
        return request.days
    if request.start_date > request.end_date:
        raise ValueError("A saved leave request has an invalid date range.")

    dates = [
        date.fromordinal(ordinal)
        for ordinal in range(request.start_date.toordinal(), request.end_date.toordinal() + 1)
    ]
    full_days = [LeaveDay(leave_date=value, duration=LeaveDuration.FULL_DAY) for value in dates]
    chargeable = apply_leave_calendar(full_days, display_name, holidays)
    chargeable_count = sum(
        0.5 if day.duration == LeaveDuration.HALF_DAY else 1 for day in chargeable
    )
    if chargeable_count == request.requested_days:
        return chargeable
    if len(chargeable) == 1 and request.requested_days == 0.5:
        return [
            LeaveDay(
                leave_date=chargeable[0].leave_date,
                duration=LeaveDuration.HALF_DAY,
                session=HalfDaySession.FIRST_HALF,
            )
        ]
    raise ValueError(
        f"Zoho did not return enough date details to validate an existing {display_name} quota."
    )


def _period_usage(
    days: list[LeaveDay],
    period: str,
) -> dict[tuple[int, ...], float]:
    usage: dict[tuple[int, ...], float] = {}
    for day in days:
        bucket: tuple[int, ...]
        if period == "month":
            bucket = (day.leave_date.year, day.leave_date.month)
        elif period == "week":
            week = day.leave_date.isocalendar()
            bucket = (week.year, week.week)
        else:
            bucket = (day.leave_date.year,)
        usage[bucket] = usage.get(bucket, 0) + (
            0.5 if day.duration == LeaveDuration.HALF_DAY else 1
        )
    return usage
