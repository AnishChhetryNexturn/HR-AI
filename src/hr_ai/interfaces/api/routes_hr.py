from calendar import monthrange
from datetime import date, datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from hr_ai.domain.entities.attendance import AttendanceEntry, AttendanceRecord
from hr_ai.domain.entities.audit import AuditEvent
from hr_ai.domain.entities.employee import Employee
from hr_ai.domain.entities.leave import LeaveBalance, LeaveRequest
from hr_ai.domain.entities.payslip import Payslip
from hr_ai.domain.errors import ConflictError, NotFoundError
from hr_ai.interfaces.api.deps import authenticate_employee, get_container
from hr_ai.interfaces.api.schemas import AttendancePunchRequest, LeaveSubmissionRequest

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


def _attendance_now(request: Request) -> datetime:
    config = get_container(request).settings.zoho.get("attendance", {})
    timezone = config.get("timezone", "Asia/Kolkata") if isinstance(config, dict) else None
    if not isinstance(timezone, str) or not timezone:
        raise HTTPException(
            status_code=500, detail="A valid attendance timezone must be configured"
        )
    try:
        return datetime.now(ZoneInfo(timezone))
    except ZoneInfoNotFoundError as exc:
        raise HTTPException(
            status_code=500, detail="The attendance timezone is not available"
        ) from exc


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


@router.post("/leave/requests", response_model=LeaveRequest, status_code=201)
def submit_leave_request(
    body: LeaveSubmissionRequest,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> LeaveRequest:
    """Validate, confirm, and submit a full-day leave request."""
    if body.confirmed is not True:
        raise HTTPException(status_code=400, detail="Explicit confirmation is required")
    if body.start_date > body.end_date:
        raise HTTPException(status_code=422, detail="start_date must not be after end_date")
    leave_type = body.leave_type.strip()
    if not leave_type:
        raise HTTPException(status_code=422, detail="leave_type must not be empty")
    container = get_container(request)
    employee_id = _employee_id(request, credentials)
    requested_days = float((body.end_date - body.start_date).days + 1)
    try:
        balance = container.leave_repo.get_balance(employee_id, leave_type)
        eligibility = container.eligibility.evaluate(balance, requested_days)
        if eligibility["eligible"] is not True:
            raise HTTPException(status_code=422, detail=str(eligibility["reason"]))
        submitted = container.leave_repo.create_request(
            LeaveRequest(
                employee_id=employee_id,
                leave_type=leave_type,
                start_date=body.start_date,
                end_date=body.end_date,
                requested_days=requested_days,
                reason=body.reason.strip() if body.reason and body.reason.strip() else None,
            )
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    container.auditor.record(
        AuditEvent(
            employee_id=employee_id,
            action="leave_request_submitted",
            details={
                "leave_type": submitted.leave_type,
                "start_date": submitted.start_date.isoformat(),
                "end_date": submitted.end_date.isoformat(),
                "requested_days": submitted.requested_days,
            },
        )
    )
    return submitted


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
    today = _attendance_now(request).date()
    resolved_start = start_date or date(today.year, today.month, 1)
    resolved_end = end_date or date(today.year, today.month, monthrange(today.year, today.month)[1])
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


@router.get("/attendance/today", response_model=list[AttendanceEntry])
def get_today_attendance(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> list[AttendanceEntry]:
    """Get today's detailed attendance punches for the signed-in employee."""
    container = get_container(request)
    employee_id = _employee_id(request, credentials)
    today = _attendance_now(request).date()
    try:
        return container.attendance_repo.get_entries(employee_id, today, today)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _submit_attendance_punch(
    punch_type: Literal["check_in", "check_out"],
    body: AttendancePunchRequest,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
) -> AttendanceEntry:
    if body.confirmed is not True:
        raise HTTPException(status_code=400, detail="Explicit confirmation is required")
    container = get_container(request)
    employee_id = _employee_id(request, credentials)
    punch_time = _attendance_now(request)
    try:
        entries = container.attendance_repo.get_entries(
            employee_id, punch_time.date(), punch_time.date()
        )
        open_entries = [entry for entry in entries if entry.check_in and entry.check_out is None]
        if punch_type == "check_in" and open_entries:
            raise HTTPException(status_code=409, detail="You already have an open check-in today")
        if punch_type == "check_out" and len(open_entries) != 1:
            raise HTTPException(
                status_code=409,
                detail="You need exactly one open check-in before checking out",
            )
        entry = container.attendance_repo.record_punch(
            employee_id,
            punch_type,
            punch_time,
            body.location,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    container.auditor.record(
        AuditEvent(
            employee_id=employee_id,
            action=f"attendance_{punch_type}",
            details={"attendance_date": punch_time.date().isoformat()},
        )
    )
    return entry


@router.post("/attendance/check-in", response_model=AttendanceEntry)
def check_in(
    body: AttendancePunchRequest,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> AttendanceEntry:
    """Submit and verify a confirmed Zoho People check-in."""
    return _submit_attendance_punch("check_in", body, request, credentials)


@router.post("/attendance/check-out", response_model=AttendanceEntry)
def check_out(
    body: AttendancePunchRequest,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> AttendanceEntry:
    """Submit and verify a confirmed Zoho People check-out."""
    return _submit_attendance_punch("check_out", body, request, credentials)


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
