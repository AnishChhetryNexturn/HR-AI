import json
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from hr_ai.domain.entities.holiday import Holiday
from hr_ai.domain.entities.leave import (
    HalfDaySession,
    LeaveBalance,
    LeaveDay,
    LeaveDuration,
    LeaveRequest,
)
from hr_ai.domain.errors import ConflictError, IntegrationError, NotFoundError, ValidationError
from hr_ai.infrastructure.hrms.zoho_people.client import ZohoPeopleClient


class ZohoLeaveRepository:
    """Leave balances and requests backed by Zoho People."""

    def __init__(self, client: ZohoPeopleClient, leave_type_names: dict[str, str]) -> None:
        self._client = client
        self._leave_type_names = leave_type_names

    def get_balance(self, employee_id: str, leave_type: str) -> LeaveBalance:
        """Return the configured leave category balance for one employee."""
        result = self._client.get(
            employee_id,
            "/people/api/leave/getLeaveTypeDetails",
            params={"userId": employee_id},
        )
        response = result.get("response")
        records = response.get("result") if isinstance(response, dict) else None
        if not isinstance(records, list):
            raise RuntimeError("Zoho leave balance returned an invalid response")
        requested_name = self._leave_type_names.get(leave_type, leave_type).casefold()
        for record in records:
            if not isinstance(record, dict):
                continue
            name = record.get("Name")
            if isinstance(name, str) and name.casefold() == requested_name:
                try:
                    return LeaveBalance(
                        employee_id=employee_id,
                        leave_type=leave_type,
                        available_days=float(record.get("BalanceCount", 0)),
                        used_days=float(record.get("AvailedCount", 0)),
                    )
                except (TypeError, ValueError) as exc:
                    raise RuntimeError("Zoho returned an invalid leave balance") from exc
        raise NotFoundError(
            f"Zoho leave type {self._leave_type_names.get(leave_type, leave_type)!r} "
            "was not found; configure the mapping in config/app.yaml"
        )

    def get_requests(self, employee_id: str) -> list[LeaveRequest]:
        """Return the signed-in employee's current-year leave requests."""
        year = date.today().year
        result = self._client.get(
            employee_id,
            "/people/api/v3/leave-tracker/leaves",
            params={
                "from_date": date(year, 1, 1).strftime("%d-%b-%Y"),
                "to_date": date(year, 12, 31).strftime("%d-%b-%Y"),
                "approval_status": "ALL",
                "data_select": "MINE",
            },
        )
        records = result.get("data")
        if not isinstance(records, list):
            raise RuntimeError("Zoho leave requests returned an invalid response")
        return [
            request
            for record in records
            if isinstance(record, dict)
            if (request := self._map_request(employee_id, record)) is not None
        ]

    def get_request(self, employee_id: str, request_id: str) -> LeaveRequest:
        """Return one leave request only when Zoho confirms it belongs to the employee."""
        if not request_id.isascii() or not request_id.isdecimal():
            raise NotFoundError("Leave request was not found for this employee.")
        try:
            record = self._get_saved_leave_record(employee_id, request_id)
        except IntegrationError as exc:
            if exc.status_code == 404 or exc.provider_code == "7049":
                raise NotFoundError("Leave request was not found for this employee.") from exc
            if exc.status_code == 400 and not any(
                request.request_id == request_id for request in self.get_requests(employee_id)
            ):
                raise NotFoundError("Leave reference not found in the available history.") from exc
            raise
        employee_record_id = self._client.token_provider.get_employee_record_id(employee_id)
        owner = record.get("employee")
        if not isinstance(owner, dict) or str(owner.get("zoho_id", "")) != employee_record_id:
            raise NotFoundError("Leave request was not found for this employee.")
        request = self._map_request(employee_id, record)
        if request is None:
            raise RuntimeError("Zoho returned an invalid leave request")
        return request

    def get_holidays(self, employee_id: str, start_date: date, end_date: date) -> set[date]:
        """Return full-day public holidays in the requested interval."""
        holidays = self._list_holidays(employee_id, start_date, end_date, include_optional=False)
        if any(holiday.half_day for holiday in holidays):
            raise IntegrationError("Zoho returned a partial holiday that cannot be evaluated.")
        return {holiday.day for holiday in holidays}

    def list_holidays(self, employee_id: str, start_date: date, end_date: date) -> list[Holiday]:
        return self._list_holidays(employee_id, start_date, end_date, include_optional=True)

    def _list_holidays(
        self, employee_id: str, start_date: date, end_date: date, *, include_optional: bool
    ) -> list[Holiday]:
        if start_date > end_date:
            raise ValueError("Start date cannot be after end date.")
        result = self._client.get_allowing_api_error_status(
            employee_id,
            "/people/api/leave/getHolidays",
            params={"userId": employee_id},
        )
        response = result.get("response")
        if not isinstance(response, dict):
            raise IntegrationError("Zoho returned an invalid holiday calendar")
        status = response.get("status")
        errors = response.get("errors")
        error_code = errors.get("code") if isinstance(errors, dict) else None
        if str(status) == "1" and str(error_code) == "7024":
            return []
        records = response.get("result")
        if str(status) not in {"0", "success"} or not isinstance(records, list):
            raise IntegrationError(
                "Zoho could not provide the employee's holiday calendar",
                provider_code=str(error_code) if error_code is not None else None,
            )

        holidays: set[Holiday] = set()
        for item in records:
            if not isinstance(item, dict):
                raise IntegrationError("Zoho returned an invalid holiday record")
            holiday_id = str(item.get("Id", ""))
            if not holiday_id.isascii() or not holiday_id.isdecimal():
                raise IntegrationError("Zoho returned an invalid holiday ID")
            try:
                holiday_result = self._client.get(
                    employee_id,
                    f"/people/api/v3/leave-tracker/holidays/{holiday_id}",
                )
            except IntegrationError as exc:
                if exc.status_code == 403:
                    return self._employee_holidays(
                        employee_id, start_date, end_date, include_optional
                    )
                raise
            if holiday_result.get("status") != "success":
                raise IntegrationError("Zoho holiday lookup failed")
            holiday_data = holiday_result.get("data")
            if (
                not isinstance(holiday_data, dict)
                or str(holiday_data.get("holiday_id", "")) != holiday_id
            ):
                raise IntegrationError("Zoho returned a mismatched holiday record")
            optional = holiday_data.get("is_restricted_holiday") in (1, "1", True)
            if optional and not include_optional:
                continue
            name = str(holiday_data.get("holiday_name") or item.get("Name") or "Holiday")
            days = holiday_data.get("days")
            if not isinstance(days, dict):
                raise IntegrationError("Zoho returned an invalid holiday date list")
            for value, details in days.items():
                if not isinstance(details, dict):
                    raise IntegrationError("Zoho returned invalid holiday details")
                try:
                    holiday_date = self._date(str(value))
                    count = Decimal(str(details["holiday_count"]))
                except (KeyError, InvalidOperation, TypeError, ValueError) as exc:
                    raise IntegrationError("Zoho returned invalid holiday details") from exc
                if start_date <= holiday_date <= end_date:
                    if count not in {Decimal("1"), Decimal("0.5")}:
                        raise IntegrationError("Zoho returned an invalid holiday duration.")
                    holidays.add(Holiday(holiday_date, name, optional, half_day=count == 0.5))
        return sorted(holidays, key=lambda holiday: (holiday.day, holiday.name, holiday.optional))

    def _employee_holidays(
        self, employee_id: str, start: date, end: date, include_optional: bool
    ) -> list[Holiday]:
        result = self._client.get_allowing_api_error_status(
            employee_id,
            "/people/api/leave/v2/holidays/get",
            params={
                "employee": employee_id,
                "from": start.strftime("%d-%b-%Y"),
                "to": end.strftime("%d-%b-%Y"),
                "dateFormat": "dd-MMM-yyyy",
            },
        )
        records = result.get("data")
        if str(result.get("status")) != "1" or not isinstance(records, list):
            raise IntegrationError("Zoho could not provide the employee's holiday calendar")
        holidays: set[Holiday] = set()
        for item in records:
            if not isinstance(item, dict):
                raise IntegrationError("Zoho returned an invalid holiday record")
            try:
                day = self._date(item["Date"])
                name = item["Name"]
                optional = item["isRestrictedHoliday"]
                half_day = item["isHalfday"]
            except (KeyError, TypeError, ValueError) as exc:
                raise IntegrationError("Zoho returned invalid holiday details") from exc
            if (
                not isinstance(name, str)
                or type(optional) is not bool
                or type(half_day) is not bool
            ):
                raise IntegrationError("Zoho returned invalid holiday details")
            if start <= day <= end and (include_optional or not optional):
                holidays.add(Holiday(day, name, optional, half_day))
        return sorted(holidays, key=lambda holiday: (holiday.day, holiday.name, holiday.optional))

    def create_request(self, request: LeaveRequest) -> LeaveRequest:
        """Create a Zoho leave request for an already-approved domain request."""
        if request.start_date > request.end_date:
            raise ValueError("Start date cannot be after end date.")
        leave_types = self._client.get(
            request.employee_id,
            "/people/api/leave/getLeaveTypeDetails",
            params={"userId": request.employee_id},
        )
        response = leave_types.get("response")
        records = response.get("result") if isinstance(response, dict) else None
        if not isinstance(records, list):
            raise RuntimeError("Zoho leave types returned an invalid response")
        mapped_name = self._leave_type_names.get(request.leave_type, request.leave_type).casefold()
        leave_type_id: str | None = None
        for record in records:
            if (
                isinstance(record, dict)
                and isinstance(record.get("Name"), str)
                and record["Name"].casefold() == mapped_name
            ):
                if record.get("Id") is not None:
                    leave_type_id = str(record["Id"])
                break
        if leave_type_id is None:
            raise NotFoundError(f"Zoho leave type for {request.leave_type!r} was not found")
        record_id = self._client.token_provider.get_employee_record_id(request.employee_id)
        requested_days = request.days or [
            LeaveDay(leave_date=date.fromordinal(day), duration=LeaveDuration.FULL_DAY)
            for day in range(request.start_date.toordinal(), request.end_date.toordinal() + 1)
        ]
        sessions = {HalfDaySession.FIRST_HALF: 1, HalfDaySession.SECOND_HALF: 2}
        days: dict[str, dict[str, int | float]] = {}
        for leave_day in requested_days:
            details: dict[str, int | float] = {
                "leave_count": 0.5 if leave_day.duration == LeaveDuration.HALF_DAY else 1
            }
            if leave_day.duration == LeaveDuration.HALF_DAY:
                if leave_day.session is None:
                    raise ValueError("A half-day leave request must specify a session.")
                details["session"] = sessions[leave_day.session]
            days[leave_day.leave_date.strftime("%d-%b-%Y")] = details
        data = {
            "employee_zoho_id": record_id,
            "leave_type_id": leave_type_id,
            "from_date": request.start_date.strftime("%d-%b-%Y"),
            "to_date": request.end_date.strftime("%d-%b-%Y"),
            "unit": "Days",
            "days": json.dumps(days),
        }
        if request.reason:
            data["reason"] = request.reason.strip()
        try:
            result = self._client.post(
                request.employee_id,
                "/people/api/v3/leave-tracker/leaves",
                data=data,
            )
        except IntegrationError as exc:
            if exc.provider_code == "LEAVE_ALREADY_APPLIED_FOR_DATE":
                raise ConflictError(
                    "A leave request already exists for one or more of the selected dates. "
                    "Review your leave requests before submitting again."
                ) from exc
            if exc.provider_code == "LEAVETYPE_NOT_APPLICABLE":
                leave_name = self._leave_type_names.get(request.leave_type, request.leave_type)
                raise ValidationError(
                    f"Zoho People says {leave_name} is not applicable to your request. "
                    "No leave was submitted. Check which leave types, dates, and durations "
                    "are available in Zoho People."
                ) from exc
            raise
        if result.get("status") != "success":
            raise RuntimeError("Zoho rejected the leave request")
        response_data = result.get("data")
        if not isinstance(response_data, dict) or response_data.get("id") is None:
            raise RuntimeError("Zoho did not return the submitted leave request ID")
        try:
            submitted = self.get_request(request.employee_id, str(response_data["id"]))
        except IntegrationError as exc:
            raise IntegrationError(
                "Zoho accepted the leave request, but the saved details could not be verified"
            ) from exc
        except NotFoundError as exc:
            raise RuntimeError(
                "Zoho accepted the leave request, but its saved details could not be verified. "
                "Check Zoho before retrying."
            ) from exc
        if sorted(submitted.days, key=lambda day: day.leave_date) != sorted(
            requested_days, key=lambda day: day.leave_date
        ):
            raise RuntimeError(
                "Zoho accepted the leave request, but its saved dates or half-day sessions "
                "did not match the confirmed request. Check Zoho before retrying."
            )
        expected_reason = (request.reason or "").strip()
        if (
            submitted.leave_type.strip().casefold() != mapped_name.strip()
            or (submitted.reason or "").strip() != expected_reason
        ):
            raise RuntimeError(
                "Zoho accepted the leave request, but the saved leave type or reason "
                "did not match the confirmed request. Check Zoho before retrying."
            )
        return submitted

    def cancel_request(self, employee_id: str, request_id: str, *, reason: str) -> LeaveRequest:
        """Cancel an employee-owned Zoho leave request and verify its resulting status."""
        reason = reason.strip()
        if not reason:
            raise ValueError("A cancellation reason is required.")
        request = self.get_request(employee_id, request_id)
        if _normalized_status(request.status) not in {
            "pending",
            "approved",
            "submitted",
            "pending_approval",
            "awaiting_approval",
        }:
            raise ConflictError("This leave request is not in a cancellable status.")
        result = self._client.patch(
            employee_id,
            f"/people/api/v3/leave-tracker/leaves/{request_id}",
            data={"reason": reason},
        )
        if result.get("status") != "success":
            raise IntegrationError("Zoho did not confirm the leave cancellation")
        try:
            updated = self.get_request(employee_id, request_id)
        except NotFoundError:
            return request.model_copy(update={"status": "CANCELLED"})
        if _normalized_status(updated.status) in {
            "cancelled",
            "canceled",
            "withdrawn",
            "cancel_pending",
        }:
            return updated
        raise IntegrationError(
            "Zoho accepted the leave cancellation, but the updated status could not be verified."
        )

    @staticmethod
    def _map_request(employee_id: str, record: dict[str, Any]) -> LeaveRequest | None:
        leave_type = record.get("leave_type")
        name = leave_type.get("name") if isinstance(leave_type, dict) else None
        start = record.get("from_date")
        end = record.get("to_date")
        days = record.get("days")
        if not isinstance(name, str) or not isinstance(start, str) or not isinstance(end, str):
            return None
        requested_days: float | None = None
        mapped_days: list[LeaveDay] = []
        if isinstance(days, dict):
            total_days = Decimal("0")
            all_days_representable = True
            for day_text, details in days.items():
                if not isinstance(details, dict):
                    raise RuntimeError("Zoho returned invalid saved leave day details")
                try:
                    leave_date = ZohoLeaveRepository._date(str(day_text))
                    count = Decimal(str(details["leave_count"]))
                    if not count.is_finite() or count < 0:
                        raise ValueError("Zoho returned an invalid leave duration")
                    total_days += count
                    if count == Decimal("0"):
                        continue
                    if count == Decimal("1"):
                        mapped_days.append(
                            LeaveDay(leave_date=leave_date, duration=LeaveDuration.FULL_DAY)
                        )
                    elif count == Decimal("0.5"):
                        session_value = details.get("session", details.get("Session"))
                        session_map = {
                            "1": HalfDaySession.FIRST_HALF,
                            "2": HalfDaySession.SECOND_HALF,
                        }
                        session = session_map.get(str(session_value))
                        if session is None:
                            all_days_representable = False
                        else:
                            mapped_days.append(
                                LeaveDay(
                                    leave_date=leave_date,
                                    duration=LeaveDuration.HALF_DAY,
                                    session=session,
                                )
                            )
                    else:
                        all_days_representable = False
                except (InvalidOperation, KeyError, TypeError, ValueError) as exc:
                    raise RuntimeError("Zoho returned invalid saved leave day details") from exc
            requested_days = float(total_days)
            if not all_days_representable:
                mapped_days = []
        if requested_days is None:
            duration = (ZohoLeaveRepository._date(end) - ZohoLeaveRepository._date(start)).days + 1
            requested_days = float(duration)
        requested_on = record.get("date_of_request")
        return LeaveRequest(
            employee_id=employee_id,
            leave_type=name,
            start_date=ZohoLeaveRepository._date(start),
            end_date=ZohoLeaveRepository._date(end),
            requested_days=requested_days,
            days=mapped_days,
            request_id=(
                str(record.get("id") or record.get("leave_id"))
                if record.get("id") or record.get("leave_id")
                else None
            ),
            status=(
                str(record["approval_status"])
                if record.get("approval_status") is not None
                else None
            ),
            reason=str(record.get("reason")) if record.get("reason") else None,
            requested_on=ZohoLeaveRepository._date(requested_on) if requested_on else None,
        )

    @staticmethod
    def _date(value: str) -> date:
        try:
            return date.fromisoformat(value)
        except ValueError:
            return datetime.strptime(value, "%d-%b-%Y").date()

    def _get_saved_leave_record(self, employee_id: str, request_id: str) -> dict[str, Any]:
        response = self._client.get(
            employee_id,
            f"/people/api/v3/leave-tracker/leaves/{request_id}",
        )
        if response.get("status") != "success":
            raise RuntimeError("Zoho did not return the saved leave request")
        record = response.get("data")
        if not isinstance(record, dict):
            raise RuntimeError("Zoho returned an invalid saved leave request")
        if str(record.get("leave_id", "")) != request_id:
            raise NotFoundError("Leave request was not found for this employee")
        return record


def _normalized_status(status: str | None) -> str:
    return "_".join(status.casefold().replace("-", " ").split()) if status else ""
