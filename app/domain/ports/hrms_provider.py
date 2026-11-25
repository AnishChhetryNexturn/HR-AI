from abc import ABC, abstractmethod
from datetime import date, datetime
from typing import Any

from app.domain.models.attendance_location import AttendanceLocation
from app.domain.models.employee import Employee
from app.domain.models.leave import (
    CreateLeaveRequest,
    LeaveBalance,
    LeaveRequest,
)
from app.domain.models.attendance import AttendanceRecord


class HRMSProvider(ABC):

    @abstractmethod
    async def get_employee(
        self,
        employee_id: str,
    ) -> Employee:
        """Fetch an employee's basic information."""
        raise NotImplementedError

    @abstractmethod
    async def get_leave_balances(
        self,
        employee_id: str,
    ) -> list[LeaveBalance]:
        """Fetch an employee's leave balances."""
        raise NotImplementedError

    @abstractmethod
    async def get_leave_history(
        self,
        employee_id: str,
    ) -> list[LeaveRequest]:
        """Fetch an employee's leave history."""
        raise NotImplementedError

    @abstractmethod
    async def get_attendance(
        self,
        employee_id: str,
        start_date: date,
        end_date: date,
    ) -> list[AttendanceRecord]:
        """Fetch attendance records for a date range."""
        raise NotImplementedError

    @abstractmethod
    async def create_leave_request(
        self,
        request: CreateLeaveRequest,
    ) -> LeaveRequest:
        """Submit a leave application."""
        raise NotImplementedError

    @abstractmethod
    async def update_employee_profile(
        self,
        employee_id: str,
        updates: dict[str, Any],
    ) -> None:
        """Update approved employee profile fields."""
        raise NotImplementedError

    @abstractmethod
    async def check_in(
        self,
        employee_id: str,
        check_in_time: datetime,
        location: AttendanceLocation,
    ) -> dict:
        raise NotImplementedError

    @abstractmethod
    async def check_out(
        self,
        employee_id: str,
        check_out_time: datetime,
        location: AttendanceLocation,
    ) -> dict:
        raise NotImplementedError