import json
from datetime import date
from pathlib import Path

from hr_ai.domain.entities.holiday import Holiday
from hr_ai.domain.entities.leave import LeaveBalance, LeaveRequest
from hr_ai.domain.errors import ConflictError, NotFoundError

_DATA = Path(__file__).parent / "data" / "leave.json"


class MockLeaveRepository:
    """Leave repository backed by local seed JSON."""

    def __init__(self, path: Path = _DATA) -> None:
        with path.open(encoding="utf-8") as file:
            data = json.load(file)
        self._balances = {
            (item["employee_id"], item["leave_type"]): LeaveBalance.model_validate(item)
            for item in data["balances"]
        }
        self._requests = [LeaveRequest.model_validate(item) for item in data["requests"]]

    def get_balance(self, employee_id: str, leave_type: str) -> LeaveBalance:
        try:
            return self._balances[(employee_id, leave_type)]
        except KeyError as exc:
            raise NotFoundError(f"No {leave_type!r} leave balance for {employee_id!r}") from exc

    def get_requests(self, employee_id: str) -> list[LeaveRequest]:
        return [item for item in self._requests if item.employee_id == employee_id]

    def get_request(self, employee_id: str, request_id: str) -> LeaveRequest:
        for item in self._requests:
            if item.employee_id == employee_id and item.request_id == request_id:
                return item
        raise NotFoundError("Leave request was not found for this employee")

    def get_holidays(self, employee_id: str, start_date: date, end_date: date) -> set[date]:
        if not employee_id or start_date > end_date:
            raise ValueError("A valid employee and date range are required.")
        return set()

    def create_request(self, request: LeaveRequest) -> LeaveRequest:
        created = request.model_copy(
            update={
                "request_id": request.request_id or f"mock-{len(self._requests) + 1}",
                "status": request.status or "SUBMITTED",
                "requested_on": request.requested_on or date.today(),
            }
        )
        self._requests.append(created)
        return created

    def list_holidays(self, employee_id: str, start_date: date, end_date: date) -> list[Holiday]:
        return [
            Holiday(day, "Public holiday", optional=False)
            for day in sorted(self.get_holidays(employee_id, start_date, end_date))
        ]

    def cancel_request(self, employee_id: str, request_id: str, *, reason: str) -> LeaveRequest:
        if not reason.strip():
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
        cancelled = request.model_copy(update={"status": "CANCELLED"})
        self._requests[self._requests.index(request)] = cancelled
        return cancelled


def _normalized_status(status: str | None) -> str:
    return "_".join(status.casefold().replace("-", " ").split()) if status else ""
