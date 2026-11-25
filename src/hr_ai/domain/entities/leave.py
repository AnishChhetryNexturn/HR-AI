from datetime import date

from pydantic import BaseModel, ConfigDict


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
