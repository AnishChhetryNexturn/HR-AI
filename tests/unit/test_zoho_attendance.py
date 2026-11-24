from datetime import date, datetime
from unittest.mock import AsyncMock

import pytest

from app.core.exceptions import ExternalServiceError
from app.domain.models.employee import Employee
from app.infrastructure.hrms.zoho.adapter import ZohoPeopleAdapter


# --------------------------------------------------
# Shared test data
# --------------------------------------------------

EMPLOYEE_ID = "1"
ZOHO_RECORD_ID = "407594000000315003"

EMPLOYEE = Employee(
    employee_id=EMPLOYEE_ID,
    first_name="Sagar",
    last_name="Sinha",
    email="sagar@example.com",
    hrms_record_id=ZOHO_RECORD_ID,
)


def make_attendance_response(
    origin_day="19-Nov-2026",
    check_in="19-Nov-2026 08:20 PM",
    check_out="19-Nov-2026 08:20 PM",
    employee_zoho_id=ZOHO_RECORD_ID,
):
    """Create a mock Zoho attendance API response."""

    return {
        "status": "success",
        "message": "Request processed successfully.",
        "data": [
            {
                "entry_id": 123456789,
                "origin_day": origin_day,
                "punch_in": {
                    "punch": check_in,
                },
                "punch_out": {
                    "punch": check_out,
                },
                "employee": {
                    "zoho_id": employee_zoho_id,
                },
            }
        ],
    }


def create_adapter():
    """Create an adapter with mocked employee lookup and HTTP client."""

    client = AsyncMock()
    adapter = ZohoPeopleAdapter(client=client)

    adapter.get_employee = AsyncMock(return_value=EMPLOYEE)

    return adapter, client


# --------------------------------------------------
# Test 1: Successful attendance retrieval
# --------------------------------------------------

@pytest.mark.asyncio
async def test_get_attendance_success():

    adapter, client = create_adapter()

    client.get.return_value = make_attendance_response()

    records = await adapter.get_attendance(
        employee_id=EMPLOYEE_ID,
        start_date=date(2026, 11, 1),
        end_date=date(2026, 11, 30),
    )

    assert len(records) == 1

    record = records[0]

    assert record.attendance_id == "123456789"
    assert record.attendance_date == date(2026, 11, 19)

    assert record.check_in == datetime(2026, 11, 19, 20, 20)
    assert record.check_out == datetime(2026, 11, 19, 20, 20)

    assert record.status is None
    assert record.total_hours is None
    assert record.lop_days is None

    adapter.get_employee.assert_awaited_once_with(EMPLOYEE_ID)

    client.get.assert_awaited_once()


# --------------------------------------------------
# Test 2: Empty attendance response
# --------------------------------------------------

@pytest.mark.asyncio
async def test_get_attendance_empty_response():

    adapter, client = create_adapter()

    client.get.return_value = {
        "status": "success",
        "message": "Request processed successfully.",
        "data": [],
    }

    records = await adapter.get_attendance(
        employee_id=EMPLOYEE_ID,
        start_date=date(2026, 11, 1),
        end_date=date(2026, 11, 30),
    )

    assert records == []

    client.get.assert_awaited_once()


# --------------------------------------------------
# Test 3: Multiple months require separate API calls
# --------------------------------------------------

@pytest.mark.asyncio
async def test_get_attendance_multiple_months():

    adapter, client = create_adapter()

    client.get.side_effect = [
        {
            "status": "success",
            "data": [],
        },
        {
            "status": "success",
            "data": [],
        },
        {
            "status": "success",
            "data": [],
        },
    ]

    records = await adapter.get_attendance(
        employee_id=EMPLOYEE_ID,
        start_date=date(2026, 9, 1),
        end_date=date(2026, 11, 30),
    )

    assert records == []

    assert client.get.await_count == 3

    calls = client.get.await_args_list

    assert calls[0].kwargs["params"] == {
        "employee_zoho_id": ZOHO_RECORD_ID,
        "from_date": "01-Sep-2026",
        "to_date": "30-Sep-2026",
    }

    assert calls[1].kwargs["params"] == {
        "employee_zoho_id": ZOHO_RECORD_ID,
        "from_date": "01-Oct-2026",
        "to_date": "31-Oct-2026",
    }

    assert calls[2].kwargs["params"] == {
        "employee_zoho_id": ZOHO_RECORD_ID,
        "from_date": "01-Nov-2026",
        "to_date": "30-Nov-2026",
    }


# --------------------------------------------------
# Test 4: Identical check-in and check-out timestamps
# --------------------------------------------------

@pytest.mark.asyncio
async def test_get_attendance_identical_punch_times_are_valid():

    adapter, client = create_adapter()

    client.get.return_value = make_attendance_response(
        check_in="19-Nov-2026 08:20 PM",
        check_out="19-Nov-2026 08:20 PM",
    )

    records = await adapter.get_attendance(
        employee_id=EMPLOYEE_ID,
        start_date=date(2026, 11, 1),
        end_date=date(2026, 11, 30),
    )

    assert len(records) == 1

    record = records[0]

    assert record.check_in == record.check_out
    assert record.check_in == datetime(2026, 11, 19, 20, 20)


# --------------------------------------------------
# Test 5: Employee mismatch in Zoho response
# --------------------------------------------------

@pytest.mark.asyncio
async def test_get_attendance_employee_mismatch():

    adapter, client = create_adapter()

    client.get.return_value = make_attendance_response(
        employee_zoho_id="DIFFERENT_EMPLOYEE_ID",
    )

    with pytest.raises(
        ExternalServiceError,
        match="different employee",
    ):
        await adapter.get_attendance(
            employee_id=EMPLOYEE_ID,
            start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 30),
        )


# --------------------------------------------------
# Test 6: Invalid attendance date
# --------------------------------------------------

@pytest.mark.asyncio
async def test_get_attendance_invalid_date():

    adapter, client = create_adapter()

    client.get.return_value = make_attendance_response(
        origin_day="invalid-date",
    )

    with pytest.raises(
        ExternalServiceError,
        match="invalid attendance date",
    ):
        await adapter.get_attendance(
            employee_id=EMPLOYEE_ID,
            start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 30),
        )


# --------------------------------------------------
# Test 7: Invalid punch timestamp
# --------------------------------------------------

@pytest.mark.asyncio
async def test_get_attendance_invalid_punch_time():

    adapter, client = create_adapter()

    client.get.return_value = make_attendance_response(
        check_in="invalid-time",
    )

    with pytest.raises(
        ExternalServiceError,
        match="invalid attendance punch time",
    ):
        await adapter.get_attendance(
            employee_id=EMPLOYEE_ID,
            start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 30),
        )


# --------------------------------------------------
# Test 8: Zoho API returns an error
# --------------------------------------------------

@pytest.mark.asyncio
async def test_get_attendance_api_error():

    adapter, client = create_adapter()

    client.get.return_value = {
        "status": "error",
        "message": "Invalid attendance request.",
        "data": [],
    }

    with pytest.raises(
        ExternalServiceError,
        match="Invalid attendance request",
    ):
        await adapter.get_attendance(
            employee_id=EMPLOYEE_ID,
            start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 30),
        )


# --------------------------------------------------
# Test 9: Invalid date range
# --------------------------------------------------

@pytest.mark.asyncio
async def test_get_attendance_invalid_date_range():

    adapter, client = create_adapter()

    with pytest.raises(
        ValueError,
        match="Start date cannot be after end date",
    ):
        await adapter.get_attendance(
            employee_id=EMPLOYEE_ID,
            start_date=date(2026, 11, 30),
            end_date=date(2026, 11, 1),
        )

    adapter.get_employee.assert_not_awaited()
    client.get.assert_not_awaited()
