import json
from datetime import date, datetime
from typing import Any

from hr_ai.domain.entities.leave import LeaveBalance, LeaveRequest
from hr_ai.domain.errors import ConflictError, IntegrationError, NotFoundError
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
        days = {
            date.fromordinal(day).strftime("%d-%b-%Y"): {"leave_count": 1}
            for day in range(
                request.start_date.toordinal(),
                request.end_date.toordinal() + 1,
            )
        }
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
            raise
        if result.get("status") != "success":
            raise RuntimeError("Zoho rejected the leave request")
        response_data = result.get("data")
        if not isinstance(response_data, dict) or response_data.get("id") is None:
            raise RuntimeError("Zoho did not return the submitted leave request ID")
        return request.model_copy(
            update={
                "request_id": str(response_data["id"]),
                "status": "SUBMITTED",
            }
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
        if isinstance(days, dict):
            counts = [
                float(item["leave_count"])
                for item in days.values()
                if isinstance(item, dict) and item.get("leave_count") is not None
            ]
            requested_days = sum(counts) if counts else None
        if requested_days is None:
            duration = (ZohoLeaveRepository._date(end) - ZohoLeaveRepository._date(start)).days + 1
            requested_days = float(duration)
        return LeaveRequest(
            employee_id=employee_id,
            leave_type=name,
            start_date=ZohoLeaveRepository._date(start),
            end_date=ZohoLeaveRepository._date(end),
            requested_days=requested_days,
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
        )

    @staticmethod
    def _date(value: str) -> date:
        try:
            return date.fromisoformat(value)
        except ValueError:
            return datetime.strptime(value, "%d-%b-%Y").date()
