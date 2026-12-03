from datetime import date
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class LeaveDuration(str, Enum):
    """Supported duration for one requested leave date."""

    FULL_DAY = "full_day"
    HALF_DAY = "half_day"


class HalfDaySession(str, Enum):
    """Part of the workday covered by a half-day request."""

    FIRST_HALF = "first_half"
    SECOND_HALF = "second_half"


class LeaveDay(BaseModel):
    """A full- or half-day leave selection for one date."""

    model_config = ConfigDict(frozen=True)

    leave_date: date
    duration: LeaveDuration
    session: HalfDaySession | None = None

    @model_validator(mode="after")
    def validate_session(self) -> "LeaveDay":
        if self.duration == LeaveDuration.HALF_DAY and self.session is None:
            raise ValueError("Half-day leave requires a first- or second-half session.")
        if self.duration == LeaveDuration.FULL_DAY and self.session is not None:
            raise ValueError("Full-day leave cannot include a half-day session.")
        return self


class LeaveBalance(BaseModel):
    """Employee leave balance for a configured leave category."""

    model_config = ConfigDict(frozen=True)

    employee_id: str
    leave_type: str
    available_days: float
    used_days: float = 0


class LeaveRequest(BaseModel):
    """Leave request interval."""

    model_config = ConfigDict(frozen=True)

    employee_id: str
    leave_type: str
    start_date: date
    end_date: date
    requested_days: float
    request_id: str | None = None
    status: str | None = None
    reason: str | None = None
    requested_on: date | None = None
    days: list[LeaveDay] = Field(default_factory=list)
