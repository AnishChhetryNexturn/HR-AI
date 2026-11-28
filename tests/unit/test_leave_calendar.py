from datetime import date

import pytest

from hr_ai.domain.entities.leave import HalfDaySession, LeaveDay, LeaveDuration
from hr_ai.domain.services.leave_calendar import apply_leave_calendar, leave_day_count


def test_casual_leave_bridges_non_working_dates_between_requested_days() -> None:
    friday = date(2026, 11, 20)
    monday = date(2026, 11, 23)
    tuesday = date(2026, 11, 24)
    selected = [
        LeaveDay(
            leave_date=friday,
            duration=LeaveDuration.HALF_DAY,
            session=HalfDaySession.FIRST_HALF,
        ),
        LeaveDay(leave_date=tuesday, duration=LeaveDuration.FULL_DAY),
    ]

    chargeable = apply_leave_calendar(selected, "Casual Leave", {monday})

    assert [day.leave_date for day in chargeable] == [
        date(2026, 11, 20),
        date(2026, 11, 21),
        date(2026, 11, 22),
        date(2026, 11, 23),
        date(2026, 11, 24),
    ]
    assert chargeable[0].duration == LeaveDuration.HALF_DAY
    assert leave_day_count(chargeable) == 4.5


def test_earned_leave_excludes_selected_weekends_and_holidays() -> None:
    selected = [
        LeaveDay(leave_date=date(2026, 11, 20), duration=LeaveDuration.FULL_DAY),
        LeaveDay(leave_date=date(2026, 11, 21), duration=LeaveDuration.FULL_DAY),
        LeaveDay(leave_date=date(2026, 11, 23), duration=LeaveDuration.FULL_DAY),
        LeaveDay(leave_date=date(2026, 11, 24), duration=LeaveDuration.FULL_DAY),
    ]

    chargeable = apply_leave_calendar(selected, "Earned Leave", {date(2026, 11, 23)})

    assert [day.leave_date for day in chargeable] == [
        date(2026, 11, 20),
        date(2026, 11, 24),
    ]
    assert leave_day_count(chargeable) == 2


def test_calendar_based_leave_requires_a_working_date() -> None:
    saturday = LeaveDay(leave_date=date(2026, 11, 21), duration=LeaveDuration.FULL_DAY)

    monday = LeaveDay(leave_date=date(2026, 11, 23), duration=LeaveDuration.FULL_DAY)
    with pytest.raises(ValueError, match="at least one working day") as error:
        apply_leave_calendar([saturday, monday], "Earned Leave", {monday.leave_date})
    assert "2026-11-21 (Saturday, weekend)" in str(error.value)
    assert "2026-11-23 (Monday, holiday)" in str(error.value)
