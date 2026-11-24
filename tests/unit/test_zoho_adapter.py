import pytest
from decimal import Decimal
from datetime import date

from app.core.exceptions import (
    ExternalServiceError,
    ResourceNotFoundError,
)
from app.infrastructure.hrms.zoho.adapter import ZohoPeopleAdapter


class FakeZohoClient:
    """Simulates Zoho API responses without making HTTP requests."""

    def __init__(self, response):
        self.response = response

    async def get(self, endpoint, params=None):
        return self.response


@pytest.mark.asyncio
async def test_get_employee_success():
    """A valid Zoho response should map to an Employee model."""

    response = [
        {
            "Employee ID": "S2",
            "First Name": "Lilly",
            "Last Name": "Williams",
            "recordId": "123456789",
            "Email address": "lilly@example.com",
            "Department": "Management",
            "Designation": "Administration",
            "Employee Status": "Active",
        }
    ]

    client = FakeZohoClient(response)
    adapter = ZohoPeopleAdapter(client=client)

    employee = await adapter.get_employee("S2")

    assert employee.employee_id == "S2"
    assert employee.first_name == "Lilly"
    assert employee.last_name == "Williams"
    assert employee.full_name == "Lilly Williams"
    assert employee.department == "Management"
    assert employee.designation == "Administration"
    assert employee.employment_status == "Active"
    assert employee.hrms_record_id == "123456789"


@pytest.mark.asyncio
async def test_get_employee_zoho_error():
    """A list-wrapped Zoho error should raise ExternalServiceError."""

    response = [
        {
            "message": "Specified search value s2 is invalid",
            "errorcode": 7042,
            "Response status": 2,
        }
    ]

    client = FakeZohoClient(response)
    adapter = ZohoPeopleAdapter(client=client)

    with pytest.raises(
        ExternalServiceError,
        match="Zoho API error 7042",
    ):
        await adapter.get_employee("s2")


@pytest.mark.asyncio
async def test_get_employee_not_found():
    """An empty response should raise ResourceNotFoundError."""

    client = FakeZohoClient([])
    adapter = ZohoPeopleAdapter(client=client)

    with pytest.raises(ResourceNotFoundError):
        await adapter.get_employee("UNKNOWN")


@pytest.mark.asyncio
async def test_get_employee_id_mismatch():
    """A different employee ID must not be returned."""

    response = [
        {
            "Employee ID": "S3",
            "First Name": "John",
            "Last Name": "Smith",
            "Email address": "john@example.com",
            "Department": "Engineering",
            "Designation": "Developer",
            "Employee Status": "Active",
        }
    ]

    client = FakeZohoClient(response)
    adapter = ZohoPeopleAdapter(client=client)

    with pytest.raises(
        ExternalServiceError,
        match="does not match the requested employee ID",
    ):
        await adapter.get_employee("S2")


@pytest.mark.asyncio
async def test_get_leave_balances_success():
    """Only the requested employee's leave balances are returned."""

    class FakeLeaveClient:
        async def get(self, endpoint, params=None):
            if endpoint == ZohoPeopleAdapter.EMPLOYEE_ENDPOINT:
                return [
                    {
                        "Employee ID": "S2",
                        "First Name": "Lilly",
                        "Last Name": "Williams",
                        "Email address": "lilly@example.com",
                        "recordId": "407594000000315566",
                    }
                ]

            if endpoint == ZohoPeopleAdapter.LEAVE_BALANCE_ENDPOINT:
                return {
                    "leavetypes": {
                        "LEAVE001": {
                            "name": "Annual Leave",
                            "unit": "Day",
                        },
                        "LEAVE002": {
                            "name": "Sick Leave",
                            "unit": "Day",
                        },
                    },
                    "report": {
                        "407594000000315566": {
                            "employee": {
                                "name": "Lilly Williams",
                                "id": "S2",
                            },
                            "LEAVE001": {
                                "balance": 12.5,
                                "booked": 2,
                            },
                            "LEAVE002": {
                                "balance": 5,
                                "booked": 0,
                            },
                            "totals": {},
                        }
                    },
                }

            raise AssertionError(f"Unexpected endpoint: {endpoint}")

    adapter = ZohoPeopleAdapter(client=FakeLeaveClient())

    balances = await adapter.get_leave_balances("S2")

    assert len(balances) == 2

    assert balances[0].leave_type_name == "Annual Leave"
    assert balances[0].available_balance == Decimal("12.5")
    assert balances[0].unit == "day"

    assert balances[1].leave_type_name == "Sick Leave"
    assert balances[1].available_balance == Decimal("5")


class FakeLeaveHistoryClient:
    async def get(self, endpoint, params=None):
        if endpoint == ZohoPeopleAdapter.EMPLOYEE_ENDPOINT:
            return [{
                "Employee ID": "S2",
                "First Name": "Test",
                "Last Name": "Employee",
                "Email address": "test@example.com",
                "recordId": "407594000000315566",
            }]

        if endpoint == ZohoPeopleAdapter.LEAVE_HISTORY_ENDPOINT:
            return {
                "status": "success",
                "message": "Data fetched successfully",
                "data": [{
                    "unit": "Days",
                    "from_date": "23-Nov-2026",
                    "to_date": "25-Nov-2026",
                    "leave_type": {
                        "name": "Casual Leave",
                        "id": 12345,
                        "type": "PAID",
                    },
                    "approval_status": "NO_STATUS",
                    "days": {
                        "23-Nov-2026": {"leave_count": "1.0"},
                        "24-Nov-2026": {"leave_count": "1.0"},
                        "25-Nov-2026": {"leave_count": "1.0"},
                    },
                    "leave_id": 99999,
                    "employee": {
                        "zoho_id": 407594000000315566,
                        "name": "Test Employee",
                        "id": "1",
                    },
                }],
            }

        raise AssertionError(f"Unexpected endpoint: {endpoint}")


@pytest.mark.asyncio
async def test_get_leave_history_success():
    adapter = ZohoPeopleAdapter(client=FakeLeaveHistoryClient())

    result = await adapter.get_leave_history("S2")

    assert len(result) == 1

    leave = result[0]

    assert leave.request_id == "99999"
    assert leave.leave_type_name == "Casual Leave"
    assert leave.from_date == date(2026, 11, 23)
    assert leave.to_date == date(2026, 11, 25)
    assert leave.status == "NO_STATUS"
    assert leave.number_of_days == Decimal("3.0")


@pytest.mark.asyncio
async def test_get_leave_history_empty():
    class EmptyLeaveHistoryClient(FakeLeaveHistoryClient):
        async def get(self, endpoint, params=None):
            if endpoint == ZohoPeopleAdapter.LEAVE_HISTORY_ENDPOINT:
                return {
                    "status": "success",
                    "message": "No records found",
                    "data": [],
                }

            return await super().get(endpoint, params)

    adapter = ZohoPeopleAdapter(client=EmptyLeaveHistoryClient())

    result = await adapter.get_leave_history("S2")

    assert result == []


@pytest.mark.asyncio
async def test_get_leave_history_employee_mismatch():
    class MismatchedEmployeeClient(FakeLeaveHistoryClient):
        async def get(self, endpoint, params=None):
            response = await super().get(endpoint, params)

            if endpoint == ZohoPeopleAdapter.LEAVE_HISTORY_ENDPOINT:
                response["data"][0]["employee"]["zoho_id"] = 123456

            return response

    adapter = ZohoPeopleAdapter(client=MismatchedEmployeeClient())

    with pytest.raises(ExternalServiceError):
        await adapter.get_leave_history("S2")


@pytest.mark.asyncio
async def test_get_leave_history_invalid_response():
    class InvalidResponseClient(FakeLeaveHistoryClient):
        async def get(self, endpoint, params=None):
            if endpoint == ZohoPeopleAdapter.LEAVE_HISTORY_ENDPOINT:
                return {"status": "failure", "message": "Invalid request"}

            return await super().get(endpoint, params)

    adapter = ZohoPeopleAdapter(client=InvalidResponseClient())

    with pytest.raises(ExternalServiceError):
        await adapter.get_leave_history("S2")
