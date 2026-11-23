import json
from pathlib import Path

from hr_ai.domain.entities.leave import LeaveBalance, LeaveRequest
from hr_ai.domain.errors import NotFoundError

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

    def create_request(self, request: LeaveRequest) -> LeaveRequest:
        self._requests.append(request)
        return request
