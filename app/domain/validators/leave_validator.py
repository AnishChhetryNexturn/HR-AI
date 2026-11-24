from app.domain.models.leave import (
    CreateLeaveRequest,
    LeaveDuration,
    HalfDaySession,
)


def validate_leave_request(request: CreateLeaveRequest) -> None:
    """
    Validate a leave request before submitting it to the HRMS provider.

    Raises:
        ValueError: If any validation rule is violated.
    """

    # 1. Validate employee and leave type IDs
    if not request.employee_id or not request.employee_id.strip():
        raise ValueError("Employee ID cannot be empty.")

    if not request.leave_type_id or not request.leave_type_id.strip():
        raise ValueError("Leave type ID cannot be empty.")

    # 2. Validate date range
    if request.from_date > request.to_date:
        raise ValueError("Start date cannot be after end date.")

    # 3. At least one leave day must be provided
    if not request.days:
        raise ValueError("At least one leave date must be provided.")

    seen_dates = set()

    for day in request.days:

        # 4. Every leave date must be within the requested range
        if not request.from_date <= day.leave_date <= request.to_date:
            raise ValueError(
                f"Leave date {day.leave_date} is outside the requested date range."
            )

        # 5. Duplicate dates are not allowed
        if day.leave_date in seen_dates:
            raise ValueError(
                f"Duplicate leave date: {day.leave_date}"
            )

        seen_dates.add(day.leave_date)

        # 6. Validate full-day and half-day sessions
        if day.duration == LeaveDuration.FULL_DAY:
            if day.session is not None:
                raise ValueError(
                    "Full-day leave must not specify a half-day session."
                )

        elif day.duration == LeaveDuration.HALF_DAY:
            if day.session not in (
                HalfDaySession.FIRST_HALF,
                HalfDaySession.SECOND_HALF,
            ):
                raise ValueError(
                    "Half-day leave must specify FIRST_HALF or SECOND_HALF."
                )

        else:
            raise ValueError(
                f"Unsupported leave duration: {day.duration}"
            )
