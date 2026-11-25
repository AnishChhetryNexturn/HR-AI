from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import Enum

class LeaveDuration(str, Enum):
    FULL_DAY = "FULL_DAY"
    HALF_DAY = "HALF_DAY"

class HalfDaySession(str, Enum):
    FIRST_HALF = "FIRST_HALF"
    SECOND_HALF = "SECOND_HALF"

@dataclass
class LeaveDayRequest:
    leave_date: date
    duration: LeaveDuration
    session: HalfDaySession | None = None

@dataclass
class CreateLeaveRequest:
    employee_id: str
    leave_type_id: str
    from_date: date
    to_date: date
    days: list[LeaveDayRequest]
    reason: str | None = None
    leave_type_name: str | None = None

@dataclass
class LeaveBalance:
    leave_type_id: str
    leave_type_name: str
    available_balance: Decimal
    unit: str = "days"

@dataclass
class LeaveRequest:
    request_id: str
    leave_type_name: str
    from_date: date
    to_date: date
    status: str
    number_of_days: Decimal | None = None