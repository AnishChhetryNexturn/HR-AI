from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

# from hr_ai.domain.entities.attendance import AttendanceLocation
from hr_ai.domain.entities.leave import HalfDaySession, LeaveBalance, LeaveDay, LeaveDuration


class ChatRequest(BaseModel):
    """Chat message or interrupt-resume payload."""

    thread_id: str = Field(min_length=1)
    message: str | None = None
    resume_payload: Any | None = None


class ChatResponse(BaseModel):
    """Graph response, including an optional human confirmation interrupt."""

    thread_id: str
    intent: str | None = None
    response: str | None = None
    citations: list[str] = Field(default_factory=list)
    interrupts: list[Any] = Field(default_factory=list)


class HealthResponse(BaseModel):
    """Service liveness response."""

    status: str


class AuthStatusResponse(BaseModel):
    """Whether external sign-in is required and whether this request is signed in."""

    login_required: bool
    authenticated: bool


class LeaveBalanceResponse(LeaveBalance):
    """Leave balance with the configured provider-facing category name."""

    display_name: str


class LeaveDaySubmission(BaseModel):
    """One explicitly selected full- or half-day leave date."""

    leave_date: date
    duration: Literal["full_day", "half_day"]
    session: Literal["first_half", "second_half"] | None = None

    def to_domain(self) -> LeaveDay:
        return LeaveDay(
            leave_date=self.leave_date,
            duration=LeaveDuration(self.duration),
            session=HalfDaySession(self.session) if self.session is not None else None,
        )


class LeaveSubmissionRequest(BaseModel):
    """A leave application submitted from the employee web app."""

    leave_type: str = Field(min_length=1, max_length=80)
    start_date: date
    end_date: date
    reason: str | None = Field(default=None, max_length=1000)
    confirmed: bool = False
    days: list[LeaveDaySubmission] | None = None
    expected_days: list[LeaveDaySubmission] | None = None


class LeavePreviewResponse(BaseModel):
    """Chargeable dates and balance shown for employee confirmation."""

    leave_type: str
    start_date: date
    end_date: date
    days: list[LeaveDay]
    requested_days: float
    available_days: float
    eligible: bool
    reason: str
    calendar_note: str = ""


# class AttendancePunchRequest(BaseModel):
#     """An explicitly confirmed attendance punch with browser-provided location."""

#     confirmed: bool
#     location: AttendanceLocation
