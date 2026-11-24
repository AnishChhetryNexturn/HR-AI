from calendar import monthrange
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from hr_ai.domain.entities.attendance import AttendanceRecord
from hr_ai.domain.entities.employee import Employee
from hr_ai.domain.entities.leave import LeaveBalance, LeaveRequest
from hr_ai.domain.entities.payslip import Payslip
from hr_ai.domain.errors import NotFoundError
from hr_ai.interfaces.api.deps import authenticate_employee, get_container

router = APIRouter(tags=["HR data"])
bearer = HTTPBearer(auto_error=False)


def _employee_id(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
) -> str:
    return authenticate_employee(get_container(request), credentials, request)


def _require_payroll(request: Request) -> None:
    if not get_container(request).settings.features.get("payroll", True):
        raise HTTPException(status_code=404, detail="Payroll is not enabled for this workspace")


@router.get("/me", response_model=Employee)
@router.get("/employee/me", response_model=Employee, include_in_schema=False)
@router.get("/profile", response_model=Employee)
def get_profile(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Employee:
    """Get the authenticated employee's profile."""
    container = get_container(request)
    employee_id = _employee_id(request, credentials)
    try:
        return container.employee_repo.get_employee(employee_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/leave/balances", response_model=list[LeaveBalance])
def get_leave_balances(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> list[LeaveBalance]:
    """Get all configured leave balances for the authenticated employee."""
    container = get_container(request)
    employee_id = _employee_id(request, credentials)
    balances: list[LeaveBalance] = []
    for leave_type in container.leave_rules.leave_categories:
        try:
            balances.append(container.leave_repo.get_balance(employee_id, leave_type))
        except NotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return balances


@router.get("/leave/balance/{leave_type}", response_model=LeaveBalance)
def get_leave_balance(
    leave_type: str,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> LeaveBalance:
    """Get one leave balance for the authenticated employee."""
    container = get_container(request)
    employee_id = _employee_id(request, credentials)
    try:
        return container.leave_repo.get_balance(employee_id, leave_type)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/leave/requests", response_model=list[LeaveRequest])
def get_leave_requests(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> list[LeaveRequest]:
    """Get leave requests for the authenticated employee."""
    container = get_container(request)
    employee_id = _employee_id(request, credentials)
    return container.leave_repo.get_requests(employee_id)


@router.get("/attendance", response_model=AttendanceRecord)
def get_attendance(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    start_date: date | None = None,
    end_date: date | None = None,
) -> AttendanceRecord:
    """Get the attendance summary for the requested period."""
    container = get_container(request)
    employee_id = _employee_id(request, credentials)
    period = container.settings.payroll.get("default_period")
    if period is None:
        raise HTTPException(status_code=500, detail="A payroll default_period must be configured")
    year, month = (int(value) for value in period.split("-"))

    resolved_start = start_date or date(year, month, 1)
    resolved_end = end_date or date(year, month, monthrange(year, month)[1])
    if resolved_start > resolved_end:
        raise HTTPException(status_code=422, detail="start_date must not be after end_date")
    try:
        return container.attendance_repo.get_summary(
            employee_id,
            resolved_start,
            resolved_end,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/payslip/{period}", response_model=Payslip)
@router.get("/payroll/{period}", response_model=Payslip, include_in_schema=False)
def get_payslip(
    period: str,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Payslip:
    """Get the authenticated employee's payslip for a period."""
    _require_payroll(request)
    container = get_container(request)
    employee_id = _employee_id(request, credentials)
    try:
        return container.payroll_repo.get_payslip(employee_id, period)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/payslip", response_model=Payslip)
def get_current_payslip(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Payslip:
    """Get the configured default-period payslip for the authenticated employee."""
    _require_payroll(request)
    container = get_container(request)
    employee_id = _employee_id(request, credentials)
    period = container.settings.payroll.get("default_period")
    if period is None:
        raise HTTPException(status_code=500, detail="A payroll default_period must be configured")
    try:
        return container.payroll_repo.get_payslip(employee_id, period)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
