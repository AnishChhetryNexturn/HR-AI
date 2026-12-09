import json
from datetime import date, time, timedelta
from urllib.parse import parse_qs

import httpx
import pytest

from hr_ai.domain.entities.leave import (
    HalfDaySession,
    LeaveDay,
    LeaveDuration,
    LeaveRequest,
)
from hr_ai.domain.entities.regularization import (
    AttendanceCorrection,
    RegularizationRange,
    RegularizationReason,
)
from hr_ai.domain.errors import ConflictError, IntegrationError, NotFoundError, ValidationError
from hr_ai.infrastructure.hrms.zoho_people.attendance import ZohoAttendanceRepository
from hr_ai.infrastructure.hrms.zoho_people.client import ZohoPeopleClient
from hr_ai.infrastructure.hrms.zoho_people.employee import ZohoEmployeeRepository
from hr_ai.infrastructure.hrms.zoho_people.leave import ZohoLeaveRepository


class TokenProvider:
    def get_access_token(self, employee_id: str) -> str:
        assert employee_id == "E1001"
        return "access-token"

    def get_employee_email(self, employee_id: str) -> str:
        assert employee_id == "E1001"
        return "alex@example.test"

    def get_employee_record_id(self, employee_id: str) -> str:
        assert employee_id == "E1001"
        return "zoho-record-1"


def _client(handler: httpx.MockTransport) -> tuple[ZohoPeopleClient, httpx.Client]:
    http_client = httpx.Client(transport=handler)
    return ZohoPeopleClient(TokenProvider(), "https://people.zoho.in", http_client), http_client


@pytest.mark.parametrize("owner_id", ["zoho-record-1", "different-employee"])
def test_regularization_diagnostic_returns_only_owned_raw_payload(owner_id: str) -> None:
    payload = {"status": 0, "result": [{"recordId": "123", "employeeErecno": owner_id}]}

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path.endswith("/getRegularizationRecords")
        assert request.url.params["recordId"] == "123"
        return httpx.Response(200, json=payload)

    client, http_client = _client(httpx.MockTransport(respond))
    with http_client:
        repository = ZohoAttendanceRepository(client, set(), set(), set())
        if owner_id == "zoho-record-1":
            assert repository.get_regularization_status_diagnostics("E1001", "123") == payload
        else:
            with pytest.raises(NotFoundError):
                repository.get_regularization_status_diagnostics("E1001", "123")


def test_regularization_approval_probe_resolves_form_and_preserves_zoho_error() -> None:
    rejection = {"response": {"status": 1, "message": "Example Zoho rejection"}}

    def respond(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.path == "/people/api/forms"
            return httpx.Response(
                200,
                json={"response": {"result": [{"componentId": 789, "formLinkName": "Example"}]}},
            )
        assert request.method == "POST"
        assert request.url.path == "/people/api/getApprovalDetails"
        assert parse_qs(request.content.decode()) == {
            "formId": ["789"],
            "formLinkName": ["Example"],
            "recordId": ["123"],
        }
        return httpx.Response(200, json=rejection)

    client, http_client = _client(httpx.MockTransport(respond))
    with http_client:
        repository = ZohoAttendanceRepository(client, set(), set(), set())
        result = repository.probe_regularization_approval_details("E1001", "123", "789", "")
        assert result["stage"] == "approval_details"
        assert result["zoho_response"] == rejection


def _employee_response() -> dict[str, object]:
    return {
        "response": {
            "status": 0,
            "result": [
                {
                    "zoho-record-1": [
                        {
                            "Zoho_ID": "zoho-record-1",
                            "EmployeeID": "E1001",
                            "EmailID": "alex@example.test",
                            "FirstName": "Alex",
                            "LastName": "Morgan",
                            "Department": "People",
                            "Designation": "HR Partner",
                            "Mobile": "+1-555-0101",
                        }
                    ]
                }
            ],
        }
    }


@pytest.mark.parametrize(
    ("field", "label", "display"),
    [
        ("reporting_lead", "Reporting_To", "example.lead@example.test"),
        ("project_lead", "Second_Reporting_To", "804 - Example - Lead"),
    ],
)
def test_zoho_writes_reporting_lookup_id(field: str, label: str, display: str) -> None:
    employee_data = _employee_response()
    record = employee_data["response"]["result"][0]["zoho-record-1"][0]
    option_id = "70809000005226469"
    options = {"Option360": {"Value": display, "Id": option_id}}

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/components"):
            return httpx.Response(
                200,
                json={
                    "response": {
                        "status": 0,
                        "result": [{"comptype": "Lookup", "labelname": label, "Options": options}],
                    }
                },
            )
        if request.method == "POST":
            values = json.loads(parse_qs(request.content.decode())["inputData"][0])
            assert values == {label: option_id}
            record.update({label: display, f"{label}.ID": option_id})
            return httpx.Response(200, json={"response": {"status": 0}})
        return httpx.Response(200, json=employee_data)

    client, http_client = _client(httpx.MockTransport(respond))
    with http_client:
        repository = ZohoEmployeeRepository(client, {}, {field: label})
        assert repository.get_reporting_lead_options("E1001", field) == {option_id: display}
        repository.update_profile("E1001", {field: option_id})
        options.clear()
        with pytest.raises(ValidationError, match="no longer available"):
            repository.update_profile("E1001", {field: option_id})


def test_zoho_employee_reads_and_updates_only_mapped_profile_fields() -> None:
    requests: list[httpx.Request] = []
    employee_data = _employee_response()
    airport_label = "Nearest_major_city_name_with_Airport"

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.headers["Authorization"] == "Zoho-oauthtoken access-token"
        if request.url.path.endswith("/updateRecord"):
            update_data = parse_qs(request.content.decode())
            values = json.loads(update_data["inputData"][0])
            record = employee_data["response"]["result"][0]["zoho-record-1"][0]
            record.update(values)
            return httpx.Response(200, json={"response": {"status": 0}})
        return httpx.Response(200, json=employee_data)

    client, http_client = _client(httpx.MockTransport(respond))
    repository = ZohoEmployeeRepository(
        client,
        {
            "employee_id": "EmployeeID",
            "email": "EmailID",
            "first_name": "FirstName",
            "last_name": "LastName",
            "department": "Department",
            "job_title": "Designation",
            "phone": "Mobile",
            "nearest_airport_city": airport_label,
        },
        {"phone": "Mobile", "nearest_airport_city": airport_label},
    )

    employee = repository.get_employee("E1001")
    assert employee.name == "Alex Morgan"
    assert employee.attributes["phone"] == "+1-555-0101"
    updated = repository.update_profile(
        "E1001", {"phone": "+1-555-0155", "nearest_airport_city": "Patna"}
    )
    assert updated.attributes["phone"] == "+1-555-0155"
    assert updated.attributes["nearest_airport_city"] == "Patna"
    assert len(requests) == 4
    update_data = parse_qs(requests[2].content.decode())
    assert update_data["recordId"] == ["zoho-record-1"]
    assert json.loads(update_data["inputData"][0]) == {
        "Mobile": "+1-555-0155",
        airport_label: "Patna",
    }
    with pytest.raises(ValueError, match="No Zoho field mapping"):
        repository.update_profile("E1001", {"salary": "100"})
    assert len(requests) == 4
    http_client.close()


@pytest.mark.parametrize("saved_postal_code", ["802301", "802302"])
@pytest.mark.parametrize(
    ("field", "label", "uses_child_values"),
    [
        ("present_address", "Present_Address", True),
        ("address", "Permanent_Address", True),
        ("present_address", "Present_Address", False),
    ],
)
def test_zoho_address_update_sends_and_verifies_address_components(
    saved_postal_code: str, field: str, label: str, uses_child_values: bool
) -> None:
    data = _employee_response()
    record = data["response"]["result"][0]["zoho-record-1"][0]
    components = {
        "ADDRESS1": "12 Oak Lane",
        "CITY": "Ara",
        "COUNTRY": "India",
        "STATE": "Bihar",
        "PINCODE": "802301",
    }

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("updateRecord"):
            payload = parse_qs(request.content.decode())
            assert json.loads(payload["inputData"][0]) == {label: components}
            component_key = label
            if uses_child_values:
                record[label] = "12 Oak Lane, Ara, Bihar, India 802301"
                component_key = f"{label}.childValues"
            record[component_key] = {
                **components,
                "ADDRESS1": "12  Oak Lane",
                "COUNTRY": "INDIA",
                "STATE": {"value": "state-identifier", "displayValue": "BIHAR"},
                "PINCODE": saved_postal_code,
            }
            return httpx.Response(200, json={"response": {"status": 0}})
        return httpx.Response(200, json=data)

    client, http_client = _client(httpx.MockTransport(respond))
    repository = ZohoEmployeeRepository(
        client,
        {"employee_id": "EmployeeID", "email": "EmailID", field: label},
        {field: label},
    )
    address = (
        "Address line 1: 12 Oak Lane; City: Ara; Country: India; "
        "State or province: Bihar; Postal code: 802301"
    )
    if saved_postal_code == components["PINCODE"]:
        updated = repository.update_profile("E1001", {field: address})
        assert updated.attributes[field]
    else:
        with pytest.raises(IntegrationError, match="saved values could not be verified"):
            repository.update_profile("E1001", {field: address})
    http_client.close()


def test_zoho_profile_read_back_resolves_display_label_using_form_metadata() -> None:
    paths: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path.rsplit("/", 1)[-1])
        if paths[-1] == "updateRecord":
            payload = parse_qs(request.content.decode())
            assert json.loads(payload["inputData"][0]) == {"Mobile": "2025550155"}
            return httpx.Response(200, json={"response": {"status": 0}})
        if paths[-1] == "components":
            return httpx.Response(
                200,
                json={
                    "response": {
                        "result": [
                            {"labelname": "Mobile", "displayname": "Personal Mobile Number"},
                            {"labelname": "Work_phone", "displayname": "Work Phone Number"},
                        ]
                    }
                },
            )
        data = _employee_response()
        record = data["response"]["result"][0]["zoho-record-1"][0]
        record.pop("Mobile")
        record["Personal Mobile Number"] = "(202) 555-0155"
        return httpx.Response(200, json=data)

    client, http_client = _client(httpx.MockTransport(respond))
    repository = ZohoEmployeeRepository(
        client,
        {"employee_id": "EmployeeID", "email": "EmailID", "phone": "Mobile"},
        {"phone": "Mobile"},
    )
    updated = repository.update_profile("E1001", {"phone": "2025550155"})
    assert updated.attributes["phone"] == "(202) 555-0155"
    assert paths == ["getRecords", "updateRecord", "getRecords", "components"]
    http_client.close()


def test_zoho_profile_update_fails_when_saved_value_cannot_be_verified() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/updateRecord"):
            return httpx.Response(200, json={"response": {"status": 0}})
        return httpx.Response(200, json=_employee_response())

    client, http_client = _client(httpx.MockTransport(respond))
    repository = ZohoEmployeeRepository(
        client,
        {"employee_id": "EmployeeID", "email": "EmailID", "phone": "Mobile"},
        {"phone": "Mobile"},
    )

    with pytest.raises(IntegrationError, match="saved values could not be verified"):
        repository.update_profile("E1001", {"phone": "+1-555-0155"})

    http_client.close()


def test_zoho_absences_count_only_explicit_absent_dates_inside_the_range() -> None:
    client, http_client = _client(
        httpx.MockTransport(
            lambda _request: httpx.Response(
                200,
                json={
                    "attendanceDetails": {
                        "2025-12-31": {"Status": "Absent"},
                        "2026-01-01": {"Status": " Absent "},
                        "2026-01-02": {"Status": ""},
                        "2026-01-03": {"Status": "Weekend"},
                        "2026-01-04": {"Status": "Earned Leave"},
                    }
                },
            )
        )
    )
    with http_client:
        repository = ZohoAttendanceRepository(client, set(), set(), set())
        absent = repository.get_absent_dates("E1001", date(2026, 1, 1), date(2026, 1, 4))
    assert absent == [date(2026, 1, 1)]


def test_zoho_attendance_summary_returns_zero_when_no_days_are_scheduled() -> None:
    client, http_client = _client(
        httpx.MockTransport(
            lambda _request: httpx.Response(
                200,
                json={
                    "attendanceDetails": {
                        "2026-12-01": {"Status": "Earned Leave"},
                        "2026-12-02": {"Status": ""},
                        "2026-12-05": {"Status": "Weekend"},
                    }
                },
            )
        )
    )
    with http_client:
        repository = ZohoAttendanceRepository(
            client, {"Present"}, {"Absent"}, {"Present", "Absent"}
        )
        summary = repository.get_summary("E1001", date(2026, 12, 1), date(2026, 12, 31))
    assert (summary.scheduled_days, summary.present_days, summary.unpaid_days) == (0, 0, 0)


def test_zoho_leave_and_attendance_data_are_mapped_to_domain_records() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("getLeaveTypeDetails"):
            return httpx.Response(
                200,
                json={
                    "response": {
                        "status": 0,
                        "result": [
                            {"Name": "Annual Leave", "BalanceCount": "7.5", "AvailedCount": "2"}
                        ],
                    }
                },
            )
        if request.url.path.endswith("getUserReport"):
            return httpx.Response(
                200,
                json={
                    "attendanceDetails": {
                        "2026-10-01": {"Status": "Present"},
                        "2026-10-02": {"Status": "Absent"},
                        "2026-10-03": {"Status": "Weekly Off"},
                    }
                },
            )
        raise AssertionError(f"Unexpected Zoho request: {request.url.path}")

    client, http_client = _client(httpx.MockTransport(respond))
    leave = ZohoLeaveRepository(client, {"annual": "Annual Leave"})
    balance = leave.get_balance("E1001", "annual")
    assert balance.available_days == 7.5
    assert balance.used_days == 2
    attendance = ZohoAttendanceRepository(
        client,
        present_statuses={"Present"},
        unpaid_statuses={"Absent"},
        scheduled_statuses={"Present", "Absent"},
    ).get_summary("E1001", date(2026, 10, 1), date(2026, 10, 3))
    assert attendance.scheduled_days == 2
    assert attendance.present_days == 1
    assert attendance.unpaid_days == 1
    http_client.close()


def test_zoho_client_surfaces_api_level_errors() -> None:
    client, http_client = _client(
        httpx.MockTransport(
            lambda _request: httpx.Response(
                200,
                json={"response": {"status": 1, "errors": {"code": 7039}}},
            )
        )
    )
    with pytest.raises(IntegrationError, match="rejected the API request") as error:
        client.get("E1001", "/api/forms/employee/getRecords")
    assert error.value.status_code == 403
    assert error.value.provider_code == "7039"
    http_client.close()


def test_zoho_nested_security_error_overrides_generic_rejection_code() -> None:
    client, http_client = _client(
        httpx.MockTransport(
            lambda _request: httpx.Response(
                200,
                json={
                    "response": {
                        "status": 1,
                        "errors": {
                            "code": 7200,
                            "details": [{"Security_Error": "Permission denied to edit record"}],
                        },
                    },
                },
            )
        )
    )
    with pytest.raises(IntegrationError) as error:
        client.post("E1001", "/api/forms/json/employee/updateRecord")
    assert error.value.status_code == 403
    assert error.value.provider_code == "SECURITY_ERROR"
    http_client.close()


def test_zoho_client_reports_http_status_and_path_without_query_data() -> None:
    client, http_client = _client(
        httpx.MockTransport(
            lambda _request: httpx.Response(
                403,
                json={"response": {"errors": {"code": 7013, "message": "Permission denied"}}},
            )
        )
    )
    with pytest.raises(
        IntegrationError,
        match=r"HTTP 403 \(Zoho code 7013\) for GET /api/forms/employee/getRecords",
    ) as exc_info:
        client.get(
            "E1001",
            "/api/forms/employee/getRecords",
            params={"searchText": "private-value"},
        )
    assert "private-value" not in str(exc_info.value)
    assert exc_info.value.provider_code == "7013"
    http_client.close()


@pytest.mark.parametrize(
    ("code", "error_type", "message"),
    [
        ("LEAVE_ALREADY_APPLIED_FOR_DATE", ConflictError, "already exists"),
        ("LEAVETYPE_NOT_APPLICABLE", ValidationError, "Annual Leave is not applicable"),
    ],
)
def test_zoho_leave_rejection_explains_reason(
    code: str, error_type: type[Exception], message: str
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("getLeaveTypeDetails"):
            return httpx.Response(
                200,
                json={"response": {"status": 0, "result": [{"Name": "Annual Leave", "Id": 7}]}},
            )
        if request.url.path.endswith("/leave-tracker/leaves"):
            return httpx.Response(400, json={"code": code})
        raise AssertionError(f"Unexpected Zoho request: {request.url.path}")

    client, http_client = _client(httpx.MockTransport(respond))
    leave = ZohoLeaveRepository(client, {"annual": "Annual Leave"})
    start = date.today() + timedelta(days=7)
    with pytest.raises(error_type, match=message):
        leave.create_request(
            LeaveRequest(
                employee_id="E1001",
                leave_type="annual",
                start_date=start,
                end_date=start,
                requested_days=1,
            )
        )
    http_client.close()


@pytest.mark.parametrize("details_denied", [False, True])
def test_zoho_leave_holidays_filters_to_range_and_handles_no_records(details_denied: bool) -> None:
    start = date(2026, 11, 23)

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getHolidays"):
            return httpx.Response(
                200,
                json={"response": {"status": 0, "result": [{"Id": "101"}]}},
            )
        if request.url.path.endswith("/holidays/get"):
            assert details_denied
            assert request.url.params["employee"] == "E1001"
            assert request.url.params["from"] == request.url.params["to"] == "23-Nov-2026"
            return httpx.Response(
                200,
                json={
                    "status": 1,
                    "data": [
                        {
                            "Date": "23-Nov-2026",
                            "Name": "Public",
                            "isRestrictedHoliday": False,
                            "isHalfday": False,
                        },
                        {
                            "Date": "23-Nov-2026",
                            "Name": "Optional",
                            "isRestrictedHoliday": True,
                            "isHalfday": False,
                        },
                    ],
                },
            )
        assert request.url.path == "/people/api/v3/leave-tracker/holidays/101"
        if details_denied:
            return httpx.Response(403, json={"code": "INSUFFICIENT_PERMISSIONS"})
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "holiday_id": "101",
                    "days": {
                        "23-Nov-2026": {"holiday_count": 1},
                        "24-Nov-2026": {"holiday_count": 1},
                    },
                },
            },
        )

    client, http_client = _client(httpx.MockTransport(respond))
    leave = ZohoLeaveRepository(client, {})
    assert leave.get_holidays("E1001", start, start) == {start}
    if details_denied:
        assert {item.name for item in leave.list_holidays("E1001", start, start)} == {
            "Optional",
            "Public",
        }
    http_client.close()

    empty_client, empty_http_client = _client(
        httpx.MockTransport(
            lambda _request: httpx.Response(
                200,
                json={"response": {"status": 1, "errors": {"code": 7024}}},
            )
        )
    )
    assert ZohoLeaveRepository(empty_client, {}).get_holidays("E1001", start, start) == set()
    empty_http_client.close()


def test_zoho_leave_request_status_is_scoped_to_employee() -> None:
    def response_for(owner_id: str) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "leave_id": "123",
                    "employee": {"zoho_id": owner_id},
                    "leave_type": {"name": "Annual Leave"},
                    "from_date": "23-Nov-2026",
                    "to_date": "23-Nov-2026",
                    "approval_status": "PENDING",
                    "days": {"23-Nov-2026": {"leave_count": 1}},
                },
            },
        )

    client, http_client = _client(
        httpx.MockTransport(lambda _request: response_for("zoho-record-1"))
    )
    leave = ZohoLeaveRepository(client, {})
    assert leave.get_request("E1001", "123").status == "PENDING"
    http_client.close()

    other_client, other_http_client = _client(
        httpx.MockTransport(lambda _request: response_for("another-employee"))
    )
    with pytest.raises(NotFoundError, match="not found for this employee"):
        ZohoLeaveRepository(other_client, {}).get_request("E1001", "123")
    other_http_client.close()


def test_zoho_leave_requests_map_returned_records() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        year = date.today().year
        assert request.url.params["from_date"] == f"01-Jan-{year}"
        assert request.url.params["to_date"] == f"31-Dec-{year}"
        assert request.url.params["approval_status"] == "ALL"
        assert request.url.params["data_select"] == "MINE"
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "leave_type": {"name": "Annual Leave"},
                        "from_date": "2026-10-12",
                        "to_date": "2026-10-14",
                        "days": {
                            "2026-10-12": {"leave_count": 1},
                            "2026-10-13": {"leave_count": 0.5, "session": 1},
                            "2026-10-14": {"leave_count": 0},
                        },
                    }
                ]
            },
        )

    client, http_client = _client(httpx.MockTransport(respond))
    leave = ZohoLeaveRepository(client, {})
    requests = leave.get_requests("E1001")
    assert requests == [
        LeaveRequest(
            employee_id="E1001",
            leave_type="Annual Leave",
            start_date=date(2026, 10, 12),
            end_date=date(2026, 10, 14),
            requested_days=1.5,
            days=[
                LeaveDay(
                    leave_date=date(2026, 10, 12),
                    duration=LeaveDuration.FULL_DAY,
                ),
                LeaveDay(
                    leave_date=date(2026, 10, 13),
                    duration=LeaveDuration.HALF_DAY,
                    session=HalfDaySession.FIRST_HALF,
                ),
            ],
        )
    ]
    http_client.close()


def test_zoho_leave_requests_preserve_unmodeled_durations() -> None:
    client, http_client = _client(
        httpx.MockTransport(
            lambda _request: httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "leave_type": {"name": "Annual Leave"},
                            "from_date": "2026-10-12",
                            "to_date": "2026-10-13",
                            "days": {
                                "2026-10-12": {"leave_count": 1},
                                "2026-10-13": {"leave_count": 0.25},
                            },
                        }
                    ]
                },
            )
        )
    )
    requests = ZohoLeaveRepository(client, {}).get_requests("E1001")
    assert len(requests) == 1
    assert requests[0].requested_days == 1.25
    assert requests[0].days == []
    http_client.close()


@pytest.mark.parametrize(
    "custom_window, iso_fallback, detail_row_fallback, api_omits_date",
    [
        (False, False, False, False),
        (True, False, False, False),
        (False, True, False, False),
        (False, False, True, False),
        (False, False, False, True),
    ],
)
def test_regularization_submits_self_service_payload_and_verifies_request(
    custom_window: bool,
    iso_fallback: bool,
    detail_row_fallback: bool,
    api_omits_date: bool,
) -> None:
    correction = AttendanceCorrection(
        worked_date=date(2025, 1, 2),
        check_in=time(9),
        check_out=time(17),
        reason=RegularizationReason.FORGOT_CHECK_OUT,
    )
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Zoho-oauthtoken access-token"
        if request.method == "GET":
            calls.append("records")
            rows = []
            if "addData" in calls:
                rows = [
                    {
                        "recordId": "123",
                        "employeeErecno": "zoho-record-1",
                        "approvalStatus": "Waiting for approval",
                        "regDetails": [
                            {
                                "date": "02-Jan-2025",
                                "newCheckInTime": "09:00 AM",
                                "newCheckOutTime": "05:00 PM",
                            }
                        ],
                    }
                ]
            return httpx.Response(200, json={"status": 0, "result": rows})
        form = parse_qs(request.content.decode())
        assert "erecno" not in form
        action = form["type"][0]
        calls.append(action)
        assert request.url.params.get_list("startDate") == request.url.params.get_list("endDate")
        submitted_date = "2025-01-02" if iso_fallback else "02-Jan-2025"
        if action == "getExistingRecords":
            if api_omits_date:
                return httpx.Response(
                    200,
                    json={"status": 0, "result": {"dayList": ["02-Dec-2026"]}},
                )
            if detail_row_fallback:
                return httpx.Response(
                    200,
                    json={
                        "status": 0,
                        "result": {
                            "dayList": ["01-Dec-2026"],
                            "02-Jan-2025": {"date": "02-Jan-2025"},
                        },
                    },
                )
            if iso_fallback and request.url.params.get_list("startDate") == ["02-Jan-2025"]:
                return httpx.Response(
                    200, json={"status": 0, "result": {"dayList": ["01-Dec-2026"]}}
                )
            assert request.url.params.get_list("startDate") == [submitted_date]
            assert form["period"] == ["Day"]
            offered_date = "2025-01-02" if custom_window else "02-Jan-2025"
            return httpx.Response(200, json={"status": 0, "result": {"dayList": [offered_date]}})
        assert request.url.params.get_list("startDate") == [submitted_date]
        assert json.loads(form["data"][0]) == {
            submitted_date: {
                "ftime": 540,
                "ttime": 1020,
                "reasonanddesc": {"reason": "Forgot to check-out"},
            },
        }
        return httpx.Response(200, json={"status": 0})

    client, http_client = _client(httpx.MockTransport(respond))
    with http_client:
        repository = ZohoAttendanceRepository(client, set(), set(), set())
        window = (
            RegularizationRange(
                period="Custom", start_date=correction.worked_date, end_date=correction.worked_date
            )
            if custom_window
            else None
        )
        result = repository.submit_regularization("E1001", [correction], window=window)
        assert result.request_id == "123"
        with pytest.raises(ConflictError, match="already needs review"):
            repository.submit_regularization("E1001", [correction])
    lookup_count = 6 if api_omits_date else 3 if iso_fallback else 1
    lookups = ["getExistingRecords"] * lookup_count
    assert calls == ["records", *lookups, "addData", "records", "records"]


@pytest.mark.parametrize("applied", [None, True, False])
def test_week_regularization_uses_full_window_and_verifies_approval(applied: bool | None) -> None:
    window = RegularizationRange(
        period="Week", start_date=date(2025, 1, 5), end_date=date(2025, 1, 11)
    )
    dates = (date(2025, 1, 6), date(2025, 1, 8))
    corrections = [
        AttendanceCorrection(
            worked_date=day,
            check_in=time(9),
            check_out=time(17),
            reason=RegularizationReason.FORGOT_CHECK_OUT,
        )
        for day in dates
    ]
    submitted = False
    attendance_reads = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal submitted, attendance_reads
        if request.url.path.endswith("/attendance/entries"):
            attendance_reads += 1
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": [
                        {
                            "employee": {"zoho_id": "zoho-record-1"},
                            "origin_day": day.strftime("%d-%b-%Y"),
                            "punch_in": {"punch": day.strftime("%d-%b-%Y 09:00 AM")},
                            "punch_out": {"punch": day.strftime("%d-%b-%Y 05:00 PM")},
                        }
                        for day in (dates if applied else dates[:1])
                    ],
                },
            )
        if request.method == "GET":
            assert request.url.params["fromdate"] == "2025-01-05"
            assert request.url.params["todate"] == "2025-01-11"
            rows = (
                [
                    {
                        "recordId": "123",
                        "employeeErecno": "zoho-record-1",
                        "approvalStatus": "Waiting for approval" if applied is None else "Approved",
                        "regDetails": [
                            {
                                "date": day.strftime("%d-%b-%Y"),
                                "newCheckInTime": "09:00 AM",
                                "newCheckOutTime": "05:00 PM",
                            }
                            for day in dates
                        ],
                    }
                ]
                if submitted
                else []
            )
            return httpx.Response(200, json={"status": 0, "result": rows})
        form = parse_qs(request.content.decode())
        assert request.url.params.get_list("startDate") == [
            "05-Jan-2025"
        ] and request.url.params.get_list("endDate") == ["11-Jan-2025"]
        if form["type"] == ["getExistingRecords"]:
            assert form["period"] == ["Week"]
            return httpx.Response(
                200,
                json={
                    "status": 0,
                    "result": {"dayList": ["06-Jan-2025", "08-Jan-2025", "09-Jan-2025"]},
                },
            )
        assert form["type"] == ["addData"]
        assert set(json.loads(form["data"][0])) == {"06-Jan-2025", "08-Jan-2025"}
        assert not submitted
        submitted = True
        return httpx.Response(200, json={"status": 0})

    client, http_client = _client(httpx.MockTransport(respond))
    with http_client:
        repository = ZohoAttendanceRepository(client, set(), set(), set())
        if applied is False:
            with pytest.raises(ConflictError, match="could not verify that the attendance punches"):
                repository.submit_regularization("E1001", corrections, window=window)
        else:
            result = repository.submit_regularization("E1001", corrections, window=window)
            assert result.request_id == "123"
            assert set(result.corrections) == set(dates)
    assert attendance_reads == int(applied is not None)
