from calendar import monthrange
from datetime import date, datetime
from typing import Annotated, Any

# from typing import Literal
# from hr_ai.application.features.attendance_action.tools import record_attendance_punch
# from hr_ai.interfaces.api.schemas import AttendancePunchRequest
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from hr_ai.application.attendance import current_attendance_time
from hr_ai.application.attendance_regularization import (
    RegularizationConfirmation,
    RegularizationRangeConfirmation,
    RegularizationRangeDraft,
    prepare_correction,
    prepare_range,
)
from hr_ai.application.features.leave_request.tools import (
    prepare_leave_request,
)
from hr_ai.application.features.leave_request.tools import (
    submit_leave_request as submit_prepared_leave_request,
)
from hr_ai.container import RuntimeContainer
from hr_ai.domain.entities.attendance import AttendanceEntry, AttendanceRecord
from hr_ai.domain.entities.employee import Employee
from hr_ai.domain.entities.leave import LeaveBalance, LeaveDay, LeaveDuration, LeaveRequest
from hr_ai.domain.entities.regularization import (
    AttendanceCorrection,
    MissingPunch,
    RegularizationRequest,
)
from hr_ai.domain.errors import ConflictError, NotFoundError
from hr_ai.domain.ports.attendance_repo import RegularizationRepository
from hr_ai.infrastructure.hrms.zoho_people.employee import ZohoEmployeeRepository
from hr_ai.interfaces.api.deps import authenticate_employee, get_container
from hr_ai.interfaces.api.schemas import (
    LeaveBalanceResponse,
    LeavePreviewResponse,
    LeaveSubmissionRequest,
)

router = APIRouter(tags=["HR data"])
bearer = HTTPBearer(auto_error=False)


def _employee_id(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
) -> str:
    return authenticate_employee(get_container(request), credentials, request)


def _leave_display_name(container: RuntimeContainer, leave_type: str) -> str:
    mappings = container.settings.zoho.get("leave_type_names", {})
    display_name = mappings.get(leave_type) if isinstance(mappings, dict) else None
    if isinstance(display_name, str):
        return display_name
    return leave_type.replace("_", " ").title()


def _attendance_now(request: Request) -> datetime:
    try:
        return current_attendance_time(get_container(request))
    except ValueError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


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


@router.get("/me/address-read-back-diagnostic", include_in_schema=False)
def diagnose_address_read_back(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> dict[str, Any]:
    container = get_container(request)
    repository = container.employee_repo
    if (
        container.settings.environment != "local"
        or request.client is None
        or request.client.host not in {"127.0.0.1", "::1"}
        or not isinstance(repository, ZohoEmployeeRepository)
    ):
        raise HTTPException(status_code=404, detail="Address read-back diagnostic unavailable")
    return repository.diagnose_address_read_back(_employee_id(request, credentials))


@router.get("/leave/balances", response_model=list[LeaveBalanceResponse])
def get_leave_balances(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> list[LeaveBalanceResponse]:
    """Get all configured leave balances for the authenticated employee."""
    container = get_container(request)
    employee_id = _employee_id(request, credentials)
    balances: list[LeaveBalanceResponse] = []
    for leave_type in container.leave_rules.leave_categories:
        try:
            balance = container.leave_repo.get_balance(employee_id, leave_type)
            balances.append(
                LeaveBalanceResponse(
                    **balance.model_dump(),
                    display_name=_leave_display_name(container, leave_type),
                )
            )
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


@router.get("/leave/requests/{request_id}", response_model=LeaveRequest)
def get_leave_request_status(
    request_id: str,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> LeaveRequest:
    """Get an individual leave request status, restricted to its employee owner."""
    container = get_container(request)
    employee_id = _employee_id(request, credentials)
    try:
        return container.leave_repo.get_request(employee_id, request_id)
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _selected_leave_days(body: LeaveSubmissionRequest) -> list[LeaveDay]:
    if body.days is None:
        return [
            LeaveDay(leave_date=date.fromordinal(day), duration=LeaveDuration.FULL_DAY)
            for day in range(body.start_date.toordinal(), body.end_date.toordinal() + 1)
        ]
    try:
        return [day.to_domain() for day in body.days]
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _prepare_leave_request(
    body: LeaveSubmissionRequest,
    container: RuntimeContainer,
    employee_id: str,
) -> tuple[LeaveRequest, LeaveBalance, dict[str, str | bool | float]]:
    if body.start_date > body.end_date:
        raise HTTPException(status_code=422, detail="start_date must not be after end_date")
    leave_type = body.leave_type.strip()
    if not leave_type:
        raise HTTPException(status_code=422, detail="leave_type must not be empty")
    selected_days = _selected_leave_days(body)
    for day in selected_days:
        if not body.start_date <= day.leave_date <= body.end_date:
            raise HTTPException(
                status_code=422,
                detail="Every selected leave date must be within the requested date range",
            )
    try:
        return prepare_leave_request(
            container,
            employee_id,
            leave_type,
            selected_days,
            body.reason,
            start_date=body.start_date,
            end_date=body.end_date,
        )
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/leave/requests/preview", response_model=LeavePreviewResponse)
def preview_leave_request(
    body: LeaveSubmissionRequest,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> LeavePreviewResponse:
    """Calculate chargeable dates and balance before an employee confirms leave."""
    container = get_container(request)
    employee_id = _employee_id(request, credentials)
    prepared, balance, eligibility = _prepare_leave_request(body, container, employee_id)
    return LeavePreviewResponse(
        leave_type=prepared.leave_type,
        start_date=prepared.start_date,
        end_date=prepared.end_date,
        days=prepared.days,
        requested_days=prepared.requested_days,
        available_days=balance.available_days,
        eligible=bool(eligibility["eligible"]),
        reason=str(eligibility["reason"]),
        calendar_note=str(eligibility.get("calendar_note", "")),
    )


@router.post("/leave/requests", response_model=LeaveRequest, status_code=201)
def submit_leave_request(
    body: LeaveSubmissionRequest,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> LeaveRequest:
    """Validate, confirm, and submit a full-day leave request."""
    if body.confirmed is not True:
        raise HTTPException(status_code=400, detail="Explicit confirmation is required")
    container = get_container(request)
    employee_id = _employee_id(request, credentials)
    prepared, _balance, eligibility = _prepare_leave_request(body, container, employee_id)
    if body.expected_days is not None:
        try:
            expected_days = [day.to_domain() for day in body.expected_days]
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if expected_days != prepared.days:
            raise HTTPException(
                status_code=409,
                detail="The leave calendar changed. Review the updated dates and confirm again.",
            )
    elif body.days is not None:
        raise HTTPException(
            status_code=400,
            detail="Preview and confirm the calculated leave dates before submitting.",
        )
    if eligibility["eligible"] is not True:
        raise HTTPException(status_code=422, detail=str(eligibility["reason"]))
    try:
        submitted = submit_prepared_leave_request(container, prepared)
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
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


@router.post("/attendance/regularization/preview")
def preview_regularization(
    body: MissingPunch,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> AttendanceCorrection:
    employee_id = _employee_id(request, credentials)
    repository = get_container(request).attendance_repo
    if not isinstance(repository, RegularizationRepository):
        raise HTTPException(status_code=501, detail="Regularization requires Zoho attendance.")
    try:
        return prepare_correction(repository, employee_id, body, _attendance_now(request))
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/attendance/regularization", status_code=201)
def submit_regularization(
    body: RegularizationConfirmation,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> RegularizationRequest:
    if not body.confirmed:
        raise HTTPException(status_code=400, detail="Explicit confirmation is required")
    employee_id = _employee_id(request, credentials)
    repository = get_container(request).attendance_repo
    if not isinstance(repository, RegularizationRepository):
        raise HTTPException(status_code=501, detail="Regularization requires Zoho attendance.")
    try:
        current = prepare_correction(repository, employee_id, body.punch, _attendance_now(request))
        if current != body.expected:
            raise ConflictError("Attendance changed. Review and confirm a fresh preview.")
        return repository.submit_regularization(employee_id, [current])
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/attendance/regularization/range/preview")
def preview_regularization_range(
    body: RegularizationRangeDraft,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> list[AttendanceCorrection]:
    employee_id = _employee_id(request, credentials)
    repository = get_container(request).attendance_repo
    if not isinstance(repository, RegularizationRepository):
        raise HTTPException(status_code=501, detail="Regularization requires Zoho attendance.")
    try:
        return prepare_range(
            repository, employee_id, body.window, body.punches, _attendance_now(request)
        )
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/attendance/regularization/range", status_code=201)
def submit_regularization_range(
    body: RegularizationRangeConfirmation,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> RegularizationRequest:
    if not body.confirmed:
        raise HTTPException(status_code=400, detail="Explicit confirmation is required")
    employee_id = _employee_id(request, credentials)
    repository = get_container(request).attendance_repo
    if not isinstance(repository, RegularizationRepository):
        raise HTTPException(status_code=501, detail="Regularization requires Zoho attendance.")
    try:
        current = prepare_range(
            repository, employee_id, body.window, body.punches, _attendance_now(request)
        )
        if current != body.expected:
            raise ConflictError("Attendance changed. Review and confirm a fresh preview.")
        return repository.submit_regularization(employee_id, current, window=body.window)
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


# def _submit_attendance_punch(
#     punch_type: Literal["check_in", "check_out"],
#     body: AttendancePunchRequest,
#     request: Request,
#     credentials: HTTPAuthorizationCredentials | None,
# ) -> AttendanceEntry:
#     if body.confirmed is not True:
#         raise HTTPException(status_code=400, detail="Explicit confirmation is required")
#     container = get_container(request)
#     employee_id = _employee_id(request, credentials)
#     punch_time = _attendance_now(request)
#     try:
#         entry = record_attendance_punch(
#             container,
#             employee_id,
#             punch_type,
#             body.location,
#             punch_time,
#         )
#     except NotFoundError as exc:
#         raise HTTPException(status_code=404, detail=str(exc)) from exc
#     except ConflictError as exc:
#         raise HTTPException(status_code=409, detail=str(exc)) from exc
#     except ValueError as exc:
#         raise HTTPException(status_code=409, detail=str(exc)) from exc
#     return entry


# @router.post("/attendance/check-in", response_model=AttendanceEntry)
# def check_in(
#     body: AttendancePunchRequest,
#     request: Request,
#     credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
# ) -> AttendanceEntry:
#     """Submit and verify a confirmed Zoho People check-in."""
#     return _submit_attendance_punch("check_in", body, request, credentials)


# @router.post("/attendance/check-out", response_model=AttendanceEntry)
# def check_out(
#     body: AttendancePunchRequest,
#     request: Request,
#     credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
# ) -> AttendanceEntry:
#     """Submit and verify a confirmed Zoho People check-out."""
#     return _submit_attendance_punch("check_out", body, request, credentials)
