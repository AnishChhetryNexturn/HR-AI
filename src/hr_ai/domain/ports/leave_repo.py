from datetime import date
from typing import Protocol

from hr_ai.domain.entities.holiday import Holiday
from hr_ai.domain.entities.leave import LeaveBalance, LeaveRequest


class LeaveRepository(Protocol):
    """Read, submit, and cancel leave requests."""

    def get_balance(self, employee_id: str, leave_type: str) -> LeaveBalance: ...

    def get_requests(self, employee_id: str) -> list[LeaveRequest]: ...

    def get_request(self, employee_id: str, request_id: str) -> LeaveRequest: ...

    def get_holidays(self, employee_id: str, start_date: date, end_date: date) -> set[date]: ...

    def list_holidays(
        self, employee_id: str, start_date: date, end_date: date
    ) -> list[Holiday]: ...

    def create_request(self, request: LeaveRequest) -> LeaveRequest: ...

    def cancel_request(self, employee_id: str, request_id: str, *, reason: str) -> LeaveRequest: ...
