from datetime import date, timedelta

import pytest

from hr_ai.domain.entities.leave import LeaveDay, LeaveDuration, LeaveRequest
from hr_ai.domain.rules.rule_models import LeaveCategoryRule
from hr_ai.domain.services.leave_policy import validate_leave_request_policy


def _day(value: date) -> LeaveDay:
    return LeaveDay(leave_date=value, duration=LeaveDuration.FULL_DAY)


def _validate(
    rule: LeaveCategoryRule,
    leave_type: str,
    display_name: str,
    days: list[LeaveDay],
    *,
    existing: list[LeaveRequest] | None = None,
    today: date = date(2026, 6, 1),
) -> None:
    validate_leave_request_policy(
        rule=rule,
        leave_type=leave_type,
        display_name=display_name,
        requested_days=days,
        existing_requests=existing or [],
        holidays=set(),
        today=today,
    )


def test_earned_leave_requires_seven_days_notice_and_rejects_backdating() -> None:
    rule = LeaveCategoryRule(entitlement_days=None, minimum_notice_days=7)
    today = date(2026, 6, 1)

    _validate(rule, "annual", "Earned Leave", [_day(today + timedelta(days=7))], today=today)

    with pytest.raises(ValueError, match="at least 7 day"):
        _validate(rule, "annual", "Earned Leave", [_day(today + timedelta(days=6))], today=today)
    with pytest.raises(ValueError, match="cannot be requested for a past date"):
        _validate(rule, "annual", "Earned Leave", [_day(today - timedelta(days=1))], today=today)


def test_casual_leave_allows_late_requests_only_within_seven_days() -> None:
    rule = LeaveCategoryRule(
        entitlement_days=None,
        minimum_notice_days=1,
        backdate_window_days=7,
    )
    today = date(2026, 6, 1)

    _validate(rule, "personal", "Casual Leave", [_day(today + timedelta(days=1))], today=today)
    _validate(rule, "personal", "Casual Leave", [_day(today - timedelta(days=7))], today=today)

    with pytest.raises(ValueError, match="within 7 day"):
        _validate(
            rule,
            "personal",
            "Casual Leave",
            [_day(today - timedelta(days=8))],
            today=today,
        )


def test_earned_leave_monthly_limit_counts_existing_requests() -> None:
    rule = LeaveCategoryRule(entitlement_days=None, max_days_per_month=10)
    existing = LeaveRequest(
        employee_id="person",
        leave_type="Earned Leave",
        start_date=date(2026, 6, 1),
        end_date=date(2026, 6, 9),
        requested_days=9,
        days=[_day(date(2026, 6, ordinal)) for ordinal in range(1, 10)],
    )

    with pytest.raises(ValueError, match="limited to 10 leave days per calendar month"):
        _validate(
            rule,
            "annual",
            "Earned Leave",
            [_day(date(2026, 6, 10)), _day(date(2026, 6, 11))],
            existing=[existing],
        )


def test_casual_leave_weekly_limit_counts_existing_requests() -> None:
    rule = LeaveCategoryRule(entitlement_days=None, max_days_per_week=2)
    existing = LeaveRequest(
        employee_id="person",
        leave_type="personal",
        start_date=date(2026, 6, 1),
        end_date=date(2026, 6, 2),
        requested_days=2,
        days=[_day(date(2026, 6, 1)), _day(date(2026, 6, 2))],
    )

    with pytest.raises(ValueError, match="limited to 2 leave days per calendar week"):
        _validate(
            rule,
            "personal",
            "Casual Leave",
            [_day(date(2026, 6, 3))],
            existing=[existing],
        )


def test_compensatory_leave_yearly_limit_counts_existing_requests() -> None:
    rule = LeaveCategoryRule(entitlement_days=None, max_days_per_year=12)
    existing = LeaveRequest(
        employee_id="person",
        leave_type="compensatory_off",
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 12),
        requested_days=12,
        days=[_day(date(2026, 1, ordinal)) for ordinal in range(1, 13)],
    )

    with pytest.raises(ValueError, match="limited to 12 leave days per calendar year"):
        _validate(
            rule,
            "compensatory_off",
            "Compensatory Off",
            [_day(date(2026, 6, 1))],
            existing=[existing],
        )
