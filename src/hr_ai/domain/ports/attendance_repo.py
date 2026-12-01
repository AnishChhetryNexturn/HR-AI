from datetime import date

# from datetime import datetime
from typing import Protocol, runtime_checkable

# from typing import Literal
from hr_ai.domain.entities.attendance import AttendanceEntry, AttendanceRecord

# from hr_ai.domain.entities.attendance import AttendanceLocation
from hr_ai.domain.entities.regularization import (
    AttendanceCorrection,
    RegularizationRange,
    RegularizationRequest,
)


class AttendanceRepository(Protocol):
    """Read attendance summaries."""

    def get_summary(
        self, employee_id: str, start_date: date, end_date: date
    ) -> AttendanceRecord: ...

    def get_entries(
        self, employee_id: str, start_date: date, end_date: date
    ) -> list[AttendanceEntry]: ...

    # def record_punch(
    #     self,
    #     employee_id: str,
    #     punch_type: Literal["check_in", "check_out"],
    #     punch_time: datetime,
    #     location: AttendanceLocation,
    # ) -> AttendanceEntry: ...


@runtime_checkable
class RegularizationRepository(Protocol):
    """Submit attendance corrections through a provider's approval workflow."""

    def submit_regularization(
        self,
        employee_id: str,
        corrections: list[AttendanceCorrection],
        *,
        window: RegularizationRange | None = None,
    ) -> RegularizationRequest: ...


@runtime_checkable
class RegularizationHistoryRepository(Protocol):
    """Read an employee's submitted regularization requests."""

    def get_regularization_requests(
        self, employee_id: str, start: date, end: date
    ) -> list[RegularizationRequest]: ...


@runtime_checkable
class RegularizationStatusRepository(Protocol):
    """Read one employee-owned regularization request."""

    def get_regularization_request(
        self, employee_id: str, request_id: str
    ) -> RegularizationRequest: ...


@runtime_checkable
class AttendanceAbsenceRepository(Protocol):
    """Read dates explicitly recorded as absent."""

    def get_absent_dates(
        self, employee_id: str, start_date: date, end_date: date
    ) -> list[date]: ...
