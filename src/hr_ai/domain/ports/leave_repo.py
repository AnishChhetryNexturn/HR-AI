from typing import Protocol

from hr_ai.domain.entities.leave import LeaveBalance, LeaveRequest


class LeaveRepository(Protocol):
    """Read and submit leave requests."""

    def get_balance(self, employee_id: str, leave_type: str) -> LeaveBalance: ...

    def get_requests(self, employee_id: str) -> list[LeaveRequest]: ...

    def create_request(self, request: LeaveRequest) -> LeaveRequest: ...
