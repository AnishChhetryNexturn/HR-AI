from datetime import date

from app.domain.ports.hrms_provider import HRMSProvider
from app.core.exceptions import ResourceNotFoundError
from app.domain.validators.leave_validator import validate_leave_request
from app.domain.models.leave import (
    CreateLeaveRequest,
    LeaveBalance,
    LeaveDayRequest,
    LeaveRequest,
)


class LeaveService:
    """
    Application service responsible for employee leave-related operations.
    """

    def __init__(self, hrms_provider: HRMSProvider):
        self.hrms_provider = hrms_provider

    def _validate_employee_id(self, employee_id: str) -> str:
        """
        Validate and normalize the employee ID.
        """
        if not employee_id or not employee_id.strip():
            raise ValueError("Employee ID cannot be empty.")

        return employee_id.strip()

    async def get_leave_balances(
        self,
        employee_id: str,
    ) -> list[LeaveBalance]:
        """
        Retrieve the employee's available leave balances.
        """
        employee_id = self._validate_employee_id(employee_id)

        return await self.hrms_provider.get_leave_balances(employee_id)

    async def get_leave_history(
        self,
        employee_id: str,
    ) -> list[LeaveRequest]:
        """
        Retrieve the employee's leave request history.
        """
        employee_id = self._validate_employee_id(employee_id)

        return await self.hrms_provider.get_leave_history(employee_id)

    async def resolve_leave_type(
        self,
        employee_id: str,
        requested_leave_type: str,
    ) -> LeaveBalance:
        """
        Resolve a leave type name to the employee's Zoho leave type.

        """

        if not employee_id or not employee_id.strip():
            raise ValueError("Employee ID cannot be empty.")

        if not requested_leave_type or not requested_leave_type.strip():
            raise ValueError("Leave type cannot be empty.")

        # Fetch this employee's leave balances from Zoho.
        balances = await self.get_leave_balances(employee_id)

        # Normalize the requested name.
        requested_name = " ".join(requested_leave_type.casefold().split())

        # Find exact name match, ignoring case and extra whitespace.
        matches = [
            balance
            for balance in balances
            if " ".join(balance.leave_type_name.casefold().split())
            == requested_name
        ]

        if not matches:
            raise ResourceNotFoundError(
                f"Leave type '{requested_leave_type}' "
                f"was not found for this employee."
            )

        if len(matches) > 1:
            raise ValueError(
                f"Multiple leave types matched '{requested_leave_type}'."
            )

        return matches[0]

    
    async def prepare_leave_request(
        self,
        employee_id: str,
        requested_leave_type: str,
        from_date: date,
        to_date: date,
        days: list[LeaveDayRequest],
        reason: str | None = None,
    ) -> CreateLeaveRequest:
        """
        Resolve the leave type and prepare a validated request.
        This method does not submit anything to Zoho.
        """

        employee_id = self._validate_employee_id(employee_id)

        # Resolve the human-readable leave type to its actual ID.
        leave_balance = await self.resolve_leave_type(
            employee_id,
            requested_leave_type,
        )

        request = CreateLeaveRequest(
            employee_id=employee_id,
            leave_type_id=leave_balance.leave_type_id,
            leave_type_name=leave_balance.leave_type_name,
            from_date=from_date,
            to_date=to_date,
            days=days,
            reason=reason.strip() if reason and reason.strip() else None,
        )

        # Apply the existing domain validation rules.
        validate_leave_request(request)

        return request

    async def submit_leave_request(
        self,
        request: CreateLeaveRequest,
        confirmed: bool = False,
    ) -> LeaveRequest:
        """
        Submit a prepared leave request after explicit confirmation.
        """

        if not confirmed:
            raise ValueError(
                "Employee confirmation is required before submitting leave."
            )

        if not isinstance(request, CreateLeaveRequest):
            raise TypeError("Expected a CreateLeaveRequest object.")

        request.employee_id = self._validate_employee_id(
            request.employee_id
        )

        # Validate again immediately before submission.
        validate_leave_request(request)

        return await self.hrms_provider.create_leave_request(request)
