import json
from datetime import date
from urllib.parse import parse_qs

import httpx

from hr_ai.domain.entities.leave import (
    HalfDaySession,
    LeaveDay,
    LeaveDuration,
    LeaveRequest,
)
from hr_ai.infrastructure.hrms.zoho_people.client import ZohoPeopleClient
from hr_ai.infrastructure.hrms.zoho_people.leave import ZohoLeaveRepository


class TokenProvider:
    def get_access_token(self, _employee_id: str) -> str:
        return "access-token"

    def get_employee_email(self, _employee_id: str) -> str:
        return "alex@example.test"

    def get_employee_record_id(self, _employee_id: str) -> str:
        return "zoho-record-1"


def test_zoho_leave_submission_sends_full_day_dates_and_reason() -> None:
    requests: list[httpx.Request] = []
    saved_request: dict[str, object] = {}

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET" and request.url.path.endswith("/1001"):
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "leave_id": "1001",
                        "employee": {"zoho_id": "zoho-record-1"},
                        "leave_type": {"name": "Earned Leave"},
                        "from_date": "01-Dec-2026",
                        "to_date": "02-Dec-2026",
                        "approval_status": "PENDING",
                        "days": saved_request["days"],
                        "reason": saved_request["reason"],
                    },
                },
            )
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "response": {
                        "status": 0,
                        "result": [{"Name": "Earned Leave", "Id": "annual-id"}],
                    }
                },
            )
        body = parse_qs(request.content.decode())
        saved_request["days"] = json.loads(body["days"][0])
        saved_request["reason"] = body["reason"][0]
        return httpx.Response(200, json={"status": "success", "data": {"id": "1001"}})

    http_client = httpx.Client(transport=httpx.MockTransport(respond))
    repository = ZohoLeaveRepository(
        ZohoPeopleClient(TokenProvider(), "https://people.zoho.in", http_client),
        {"annual": "Earned Leave"},
    )
    request = LeaveRequest(
        employee_id="E1001",
        leave_type="annual",
        start_date=date(2026, 12, 1),
        end_date=date(2026, 12, 2),
        requested_days=2,
        reason="Personal time",
    )

    submitted = repository.create_request(request)

    body = parse_qs(requests[1].content.decode())
    assert body["employee_zoho_id"] == ["zoho-record-1"]
    assert body["leave_type_id"] == ["annual-id"]
    assert body["from_date"] == ["01-Dec-2026"]
    assert body["to_date"] == ["02-Dec-2026"]
    assert body["reason"] == ["Personal time"]
    assert json.loads(body["days"][0]) == {
        "01-Dec-2026": {"leave_count": 1},
        "02-Dec-2026": {"leave_count": 1},
    }
    assert len(requests) == 3
    assert submitted.request_id == "1001"
    assert submitted.status == "PENDING"
    http_client.close()


def test_zoho_leave_submission_serializes_and_verifies_half_day_session() -> None:
    saved_days: dict[str, object] = {}

    def respond(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/1002"):
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "leave_id": "1002",
                        "employee": {"zoho_id": "zoho-record-1"},
                        "leave_type": {"name": "Earned Leave"},
                        "from_date": "01-Dec-2026",
                        "to_date": "01-Dec-2026",
                        "approval_status": "PENDING",
                        "days": saved_days,
                    },
                },
            )
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "response": {
                        "status": 0,
                        "result": [{"Name": "Earned Leave", "Id": "annual-id"}],
                    }
                },
            )
        body = parse_qs(request.content.decode())
        saved_days.update(json.loads(body["days"][0]))
        return httpx.Response(200, json={"status": "success", "data": {"id": "1002"}})

    http_client = httpx.Client(transport=httpx.MockTransport(respond))
    repository = ZohoLeaveRepository(
        ZohoPeopleClient(TokenProvider(), "https://people.zoho.in", http_client),
        {"annual": "Earned Leave"},
    )
    day = LeaveDay(
        leave_date=date(2026, 12, 1),
        duration=LeaveDuration.HALF_DAY,
        session=HalfDaySession.SECOND_HALF,
    )

    result = repository.create_request(
        LeaveRequest(
            employee_id="E1001",
            leave_type="annual",
            start_date=day.leave_date,
            end_date=day.leave_date,
            requested_days=0.5,
            days=[day],
        )
    )

    assert saved_days == {"01-Dec-2026": {"leave_count": 0.5, "session": 2}}
    assert result.days == [day]
    http_client.close()
