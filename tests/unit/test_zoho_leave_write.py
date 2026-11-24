
import pytest
from datetime import date
from decimal import Decimal

from app.core.exceptions import (
    ExternalServiceError,
    UnsupportedOperationError,
)
from app.domain.models.leave import (
    CreateLeaveRequest,
    LeaveDayRequest,
    LeaveDuration,
)
from app.infrastructure.hrms.zoho.adapter import ZohoPeopleAdapter


EMPLOYEE_RESPONSE = [
    {
        "Employee ID": "S2",
        "First Name": "Lilly",
        "Last Name": "Williams",
        "Email address": "lilly@example.com",
        "recordId": "407594000000315566",
    }
]


def make_leave_request():
    return CreateLeaveRequest(
        employee_id="S2",
        leave_type_id="LEAVE001",
        leave_type_name="Annual Leave",
        from_date=date(2026, 11, 23),
        to_date=date(2026, 11, 24),
        days=[
            LeaveDayRequest(
                leave_date=date(2026, 11, 23),
                duration=LeaveDuration.FULL_DAY,
            ),
            LeaveDayRequest(
                leave_date=date(2026, 11, 24),
                duration=LeaveDuration.FULL_DAY,
            ),
        ],
        reason="Personal work",
    )


class FakeLeaveWriteClient:
    def __init__(self, employee_response=None, post_response=None):
        self.employee_response = (
            employee_response
            if employee_response is not None
            else EMPLOYEE_RESPONSE
        )
        self.post_response = post_response
        self.post_calls = []

    async def get(self, endpoint, params=None):
        if endpoint == ZohoPeopleAdapter.EMPLOYEE_ENDPOINT:
            return self.employee_response

        raise AssertionError(f"Unexpected GET endpoint: {endpoint}")

    async def post(self, endpoint, params=None, json=None, data=None):
        self.post_calls.append({
            "endpoint": endpoint,
            "params": params,
            "json": json,
            "data": data,
        })
        return self.post_response


@pytest.mark.asyncio
async def test_create_leave_request_success():
    client = FakeLeaveWriteClient(
        post_response={
            "status": "success",
            "message": "Leave request created successfully",
            "data": {
                "id": "999999",
            },
        }
    )

    adapter = ZohoPeopleAdapter(client=client)

    result = await adapter.create_leave_request(make_leave_request())

    assert result.request_id == "999999"
    assert result.leave_type_name == "Annual Leave"
    assert result.from_date == date(2026, 11, 23)
    assert result.to_date == date(2026, 11, 24)
    assert result.status == "SUBMITTED"
    assert result.number_of_days == Decimal("2")

    assert len(client.post_calls) == 1

    call = client.post_calls[0]
    assert call["endpoint"] == ZohoPeopleAdapter.LEAVE_HISTORY_ENDPOINT
    assert call["data"]["employee_zoho_id"] == "407594000000315566"
    assert call["data"]["leave_type_id"] == "LEAVE001"
    assert call["data"]["unit"] == "Days"
    assert call["data"]["reason"] == "Personal work"


@pytest.mark.asyncio
async def test_create_leave_request_zoho_error():
    client = FakeLeaveWriteClient(
        post_response={
            "status": "failure",
            "message": "Insufficient leave balance",
        }
    )

    adapter = ZohoPeopleAdapter(client=client)

    with pytest.raises(ExternalServiceError):
        await adapter.create_leave_request(make_leave_request())


@pytest.mark.asyncio
async def test_create_leave_request_missing_employee_record_id():
    employee_without_record_id = [
        {
            "Employee ID": "S2",
            "First Name": "Lilly",
            "Last Name": "Williams",
            "Email address": "lilly@example.com",
        }
    ]

    client = FakeLeaveWriteClient(
        employee_response=employee_without_record_id,
    )

    adapter = ZohoPeopleAdapter(client=client)

    with pytest.raises(ExternalServiceError):
        await adapter.create_leave_request(make_leave_request())

    # The API must not be called without the Zoho record ID.
    assert client.post_calls == []


@pytest.mark.asyncio
async def test_create_leave_request_missing_request_id():
    client = FakeLeaveWriteClient(
        post_response={
            "status": "success",
            "message": "Leave request created",
            "data": {},
        }
    )

    adapter = ZohoPeopleAdapter(client=client)

    with pytest.raises(ExternalServiceError):
        await adapter.create_leave_request(make_leave_request())


@pytest.mark.asyncio
async def test_create_leave_request_half_day_rejected():
    request = make_leave_request()

    request.days = [
        LeaveDayRequest(
            leave_date=date(2026, 11, 23),
            duration=LeaveDuration.HALF_DAY,
        )
    ]

    client = FakeLeaveWriteClient(
        post_response={
            "status": "success",
            "data": {"id": "999999"},
        }
    )

    adapter = ZohoPeopleAdapter(client=client)

    with pytest.raises(UnsupportedOperationError):
        await adapter.create_leave_request(request)

    # Half-day requests must be rejected before contacting Zoho.
    assert client.post_calls == []
