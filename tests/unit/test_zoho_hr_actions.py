import json
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

import httpx

from hr_ai.domain.entities.attendance import AttendanceLocation
from hr_ai.domain.entities.leave import (
    HalfDaySession,
    LeaveDay,
    LeaveDuration,
    LeaveRequest,
)
from hr_ai.infrastructure.hrms.zoho_people.attendance import ZohoAttendanceRepository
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


def test_zoho_leave_cancellation_uses_employee_owned_request_and_verifies_status() -> None:
    calls: list[tuple[str, str]] = []
    cancelled = False

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal cancelled
        calls.append((request.method, request.url.path))
        if request.method == "PATCH":
            cancelled = True
            return httpx.Response(
                200,
                json={
                    "data": {"id": 123},
                    "message": "Record(s) cancelled successfully.",
                    "status": "success",
                },
            )
        if request.url.path.endswith("/123"):
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "leave_id": "123",
                        "employee": {"zoho_id": "zoho-record-1"},
                        "leave_type": {"name": "Earned Leave"},
                        "from_date": "10-Dec-2026",
                        "to_date": "11-Dec-2026",
                        "approval_status": "CANCELLED" if cancelled else "PENDING",
                        "days": {
                            "10-Dec-2026": {"leave_count": 1},
                            "11-Dec-2026": {"leave_count": 1},
                        },
                    },
                },
            )
        raise AssertionError(f"Unexpected Zoho endpoint {request.url.path}")

    http_client = httpx.Client(transport=httpx.MockTransport(respond))
    repository = ZohoLeaveRepository(
        ZohoPeopleClient(TokenProvider(), "https://people.zoho.in", http_client),
        {},
    )

    cancelled = repository.cancel_request("E1001", "123")

    assert cancelled.request_id == "123"
    assert cancelled.status == "CANCELLED"
    assert calls == [
        ("GET", "/people/api/v3/leave-tracker/leaves/123"),
        ("PATCH", "/people/api/v3/leave-tracker/leaves/123"),
        ("GET", "/people/api/v3/leave-tracker/leaves/123"),
    ]
    http_client.close()


def test_zoho_attendance_punches_are_sent_and_verified() -> None:
    records: list[dict[str, object]] = []
    posted: list[dict[str, list[str]]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/api/v3/attendance/entries"):
            return httpx.Response(200, json={"status": "success", "data": records})
        if request.url.path.endswith("/people/api/attendance"):
            data = parse_qs(request.content.decode())
            posted.append(data)
            punch_key = "punch_in" if "checkIn" in data else "punch_out"
            timestamp_key = "checkIn" if punch_key == "punch_in" else "checkOut"
            raw = datetime.strptime(data[timestamp_key][0], "%d/%m/%Y %H:%M:%S")
            if timestamp_key == "checkIn":
                raw += timedelta(minutes=1)
            formatted = raw.strftime("%d-%b-%Y %I:%M %p")
            if not records:
                records.append(
                    {
                        "entry_id": "entry-1",
                        "origin_day": raw.strftime("%d-%b-%Y"),
                        "employee": {"zoho_id": "zoho-record-1"},
                        "punch_in": {"punch": formatted},
                        "punch_out": {},
                    }
                )
            else:
                records[0][punch_key] = {"punch": formatted}
            return httpx.Response(200, json=[])
        raise AssertionError(f"Unexpected Zoho endpoint {request.url.path}")

    http_client = httpx.Client(transport=httpx.MockTransport(respond))
    repository = ZohoAttendanceRepository(
        ZohoPeopleClient(TokenProvider(), "https://people.zoho.in", http_client),
        {"Present"},
        {"Absent"},
        {"Present", "Absent"},
    )
    location = AttendanceLocation(latitude=25.5, longitude=85.1, accuracy=8)
    check_in_time = datetime(2026, 11, 25, 9, 30, 45, tzinfo=ZoneInfo("Asia/Kolkata"))
    check_out_time = datetime(2026, 11, 25, 17, 0, 10, tzinfo=ZoneInfo("Asia/Kolkata"))

    checked_in = repository.record_punch("E1001", "check_in", check_in_time, location)
    checked_out = repository.record_punch("E1001", "check_out", check_out_time, location)

    assert checked_in.check_in == datetime(2026, 11, 25, 9, 31)
    assert checked_out.check_out == datetime(2026, 11, 25, 17, 0)
    assert posted[0]["latitude"] == ["25.5"]
    assert posted[0]["longitude"] == ["85.1"]
    assert posted[0]["checkIn"] == ["25/11/2026 09:30:45"]
    assert posted[1]["checkOut"] == ["25/11/2026 17:00:10"]
    http_client.close()
