from datetime import date
from typing import Any

from pydantic import BaseModel, Field

from hr_ai.domain.entities.attendance import AttendanceLocation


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
    payroll_enabled: bool = True


class LeaveSubmissionRequest(BaseModel):
    """A full-day leave application submitted from the employee web app."""

    leave_type: str = Field(min_length=1, max_length=80)
    start_date: date
    end_date: date
    reason: str | None = Field(default=None, max_length=1000)
    confirmed: bool


class AttendancePunchRequest(BaseModel):
    """An explicitly confirmed attendance punch with browser-provided location."""

    confirmed: bool
    location: AttendanceLocation
