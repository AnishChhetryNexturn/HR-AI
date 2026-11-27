from calendar import monthrange
from datetime import date, time
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RegularizationReason(StrEnum):
    FORGOT_CHECK_IN = "Forgot to check-in"
    FORGOT_CHECK_OUT = "Forgot to check-out"


class MissingPunch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    worked_date: date
    reason: RegularizationReason
    missing_time: time
    check_out_time: time | None = None
    description: str | None = Field(default=None, max_length=500)


class AttendanceCorrection(BaseModel):
    model_config = ConfigDict(frozen=True)

    worked_date: date
    check_in: time
    check_out: time
    reason: RegularizationReason
    description: str | None = None


class RegularizationRequest(BaseModel):
    request_id: str
    status: str
    corrections: dict[date, tuple[time, time]]


class RegularizationRange(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    period: Literal["Week", "Month", "Custom"]
    start_date: date
    end_date: date

    @model_validator(mode="after")
    def validate_range(self) -> "RegularizationRange":
        start, end = self.start_date, self.end_date
        days = (end - start).days + 1
        if not 1 <= days <= 31:
            raise ValueError("Select a date range of 1 to 31 days.")
        if self.period == "Week" and (start.weekday() != 6 or days != 7):
            raise ValueError("A week runs from Sunday through Saturday.")
        if self.period == "Month" and (
            start.day != 1 or days != monthrange(start.year, start.month)[1]
        ):
            raise ValueError("Select a full calendar month.")
        return self
