from datetime import date, datetime
from unittest.mock import AsyncMock

import pytest

from app.application.services.attendance_service import AttendanceService
from app.domain.models.attendance import AttendanceRecord
from app.domain.ports.hrms_provider import HRMSProvider


@pytest.fixture
def mock_hrms_provider():
    return AsyncMock(spec=HRMSProvider)


@pytest.fixture
def attendance_records():
    return [
        AttendanceRecord(
            attendance_id="101",
            attendance_date=date(2026, 11, 19),
            check_in=datetime(2026, 11, 19, 20, 20),
            check_out=datetime(2026, 11, 19, 20, 20),
            status="Present",
            total_hours=0.0,
        )
    ]


@pytest.mark.asyncio
async def test_get_attendance_success(
    mock_hrms_provider,
    attendance_records,
):
    mock_hrms_provider.get_attendance.return_value = attendance_records

    service = AttendanceService(mock_hrms_provider)

    result = await service.get_attendance(
        "1",
        date(2026, 11, 1),
        date(2026, 11, 30),
    )

    assert result == attendance_records
    assert len(result) == 1

    mock_hrms_provider.get_attendance.assert_awaited_once_with(
        "1",
        date(2026, 11, 1),
        date(2026, 11, 30),
    )


@pytest.mark.asyncio
async def test_get_attendance_empty_response(mock_hrms_provider):
    mock_hrms_provider.get_attendance.return_value = []

    service = AttendanceService(mock_hrms_provider)

    result = await service.get_attendance(
        "1",
        date(2026, 11, 1),
        date(2026, 11, 30),
    )

    assert result == []


@pytest.mark.asyncio
async def test_get_attendance_rejects_empty_employee_id(
    mock_hrms_provider,
):
    service = AttendanceService(mock_hrms_provider)

    with pytest.raises(ValueError, match="Employee ID cannot be empty"):
        await service.get_attendance(
            " ",
            date(2026, 11, 1),
            date(2026, 11, 30),
        )

    mock_hrms_provider.get_attendance.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_attendance_rejects_invalid_date_range(
    mock_hrms_provider,
):
    service = AttendanceService(mock_hrms_provider)

    with pytest.raises(
        ValueError,
        match="Start date cannot be after end date",
    ):
        await service.get_attendance(
            "1",
            date(2026, 11, 30),
            date(2026, 11, 1),
        )

    mock_hrms_provider.get_attendance.assert_not_awaited()
