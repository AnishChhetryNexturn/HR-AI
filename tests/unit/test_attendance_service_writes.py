from datetime import date, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from app.application.services.attendance_service import AttendanceService
from app.domain.models.attendance import AttendanceRecord
from app.domain.models.attendance_location import AttendanceLocation


@pytest.fixture
def location():
    return AttendanceLocation(
        latitude=25.561898,
        longitude=84.667045,
        accuracy=10.0,
    )


@pytest.fixture
def provider():
    return AsyncMock()


@pytest.fixture
def service(provider):
    return AttendanceService(provider)


def make_record(check_in, check_out=None):
    return AttendanceRecord(
        attendance_id="attendance-1",
        attendance_date=date(2026, 11, 23),
        check_in=check_in,
        check_out=check_out,
    )


@pytest.mark.asyncio
async def test_check_in_requires_confirmation(
    service,
    provider,
    location,
):
    with pytest.raises(ValueError, match="confirmation"):
        await service.check_in(
            "1",
            location,
            confirmed=False,
        )

    provider.get_attendance.assert_not_called()
    provider.check_in.assert_not_called()


@pytest.mark.asyncio
async def test_check_in_rejects_existing_open_entry(
    service,
    provider,
    location,
):
    provider.get_attendance.return_value = [
        make_record(datetime(2026, 11, 23, 9, 0))
    ]

    with pytest.raises(ValueError, match="open check-in"):
        await service.check_in(
            "1",
            location,
            confirmed=True,
        )

    provider.check_in.assert_not_called()


@pytest.mark.asyncio
async def test_check_in_submits_and_verifies(
    service,
    provider,
    location,
):
    provider.get_attendance.side_effect = [
        [],
        [
            make_record(
                datetime.now(service.timezone).replace(
                    second=0,
                    microsecond=0,
                )
            )
        ],
    ]

    provider.check_in.return_value = {
        "action": "check_in",
        "employee_id": "1",
        "zoho_response": [{"response": "success"}],
    }

    result = await service.check_in(
        "1",
        location,
        confirmed=True,
    )

    assert result["verified"] is True
    assert result["action"] == "check_in"
    provider.check_in.assert_awaited_once()


@pytest.mark.asyncio
async def test_check_out_requires_existing_open_entry(
    service,
    provider,
    location,
):
    provider.get_attendance.return_value = []

    with pytest.raises(ValueError, match="No open check-in"):
        await service.check_out(
            "1",
            location,
            confirmed=True,
        )

    provider.check_out.assert_not_called()


@pytest.mark.asyncio
async def test_check_out_submits_and_verifies(
    service,
    provider,
    location,
):
    now = datetime.now(service.timezone).replace(
        second=0,
        microsecond=0,
    )

    original_entry = make_record(
        datetime(2026, 11, 23, 9, 0)
    )

    completed_entry = make_record(
        datetime(2026, 11, 23, 9, 0),
        now,
    )

    provider.get_attendance.side_effect = [
        [original_entry],
        [completed_entry],
    ]

    provider.check_out.return_value = {
        "action": "check_out",
        "employee_id": "1",
        "zoho_response": [{"response": "success"}],
    }

    result = await service.check_out(
        "1",
        location,
        confirmed=True,
    )

    assert result["verified"] is True
    assert result["action"] == "check_out"
    provider.check_out.assert_awaited_once()


@pytest.mark.asyncio
async def test_check_out_rejects_multiple_open_entries(
    service,
    provider,
    location,
):
    provider.get_attendance.return_value = [
        make_record(datetime(2026, 11, 23, 9, 0)),
        make_record(datetime(2026, 11, 23, 10, 0)),
    ]

    with pytest.raises(ValueError, match="Multiple open"):
        await service.check_out(
            "1",
            location,
            confirmed=True,
        )

    provider.check_out.assert_not_called()


def test_invalid_gps_coordinates_are_rejected(
    service,
):
    invalid_location = AttendanceLocation(
        latitude=120,
        longitude=84.0,
    )

    with pytest.raises(ValueError, match="latitude"):
        service._validate_location(invalid_location)
