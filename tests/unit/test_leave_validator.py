from datetime import date

import pytest

from app.domain.models.leave import (
    CreateLeaveRequest,
    LeaveDayRequest,
    LeaveDuration,
    HalfDaySession,
)
from app.domain.validators.leave_validator import validate_leave_request


def make_request(days):
    return CreateLeaveRequest(
        employee_id="EMP001",
        leave_type_id="CL",
        from_date=date(2026, 11, 24),
        to_date=date(2026, 11, 26),
        days=days,
    )


def test_valid_full_day_leave():
    request = make_request([
        LeaveDayRequest(
            leave_date=date(2026, 11, 24),
            duration=LeaveDuration.FULL_DAY,
        )
    ])

    validate_leave_request(request)


def test_valid_half_day_leave():
    request = make_request([
        LeaveDayRequest(
            leave_date=date(2026, 11, 24),
            duration=LeaveDuration.HALF_DAY,
            session=HalfDaySession.FIRST_HALF,
        )
    ])

    validate_leave_request(request)


def test_half_day_requires_session():
    request = make_request([
        LeaveDayRequest(
            leave_date=date(2026, 11, 24),
            duration=LeaveDuration.HALF_DAY,
        )
    ])

    with pytest.raises(ValueError, match="Half-day leave must specify"):
        validate_leave_request(request)


def test_full_day_rejects_session():
    request = make_request([
        LeaveDayRequest(
            leave_date=date(2026, 11, 24),
            duration=LeaveDuration.FULL_DAY,
            session=HalfDaySession.FIRST_HALF,
        )
    ])

    with pytest.raises(ValueError, match="Full-day leave must not"):
        validate_leave_request(request)


def test_duplicate_dates_are_rejected():
    request = make_request([
        LeaveDayRequest(
            leave_date=date(2026, 11, 24),
            duration=LeaveDuration.FULL_DAY,
        ),
        LeaveDayRequest(
            leave_date=date(2026, 11, 24),
            duration=LeaveDuration.HALF_DAY,
            session=HalfDaySession.FIRST_HALF,
        ),
    ])

    with pytest.raises(ValueError, match="Duplicate leave date"):
        validate_leave_request(request)


def test_date_outside_range_is_rejected():
    request = make_request([
        LeaveDayRequest(
            leave_date=date(2026, 11, 27),
            duration=LeaveDuration.FULL_DAY,
        )
    ])

    with pytest.raises(ValueError, match="outside the requested date range"):
        validate_leave_request(request)
