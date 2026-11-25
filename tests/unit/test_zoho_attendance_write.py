from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.domain.models.employee import Employee
from app.domain.models.attendance_location import AttendanceLocation
from app.infrastructure.hrms.zoho.adapter import ZohoPeopleAdapter


@pytest.fixture
def adapter():
    # Fake client: these tests will not call Zoho.
    return ZohoPeopleAdapter(client=object())


@pytest.fixture
def employee():
    return Employee(
        employee_id="1",
        first_name="Test",
        last_name="Employee",
        email="test@example.com",
        hrms_record_id="407594000000315003",
    )


@pytest.fixture
def location():
    return AttendanceLocation(
        latitude=25.5941,
        longitude=85.1376,
        accuracy=10.5,
        altitude=53.0,
        location="Patna",
    )


@pytest.fixture
def punch_time():
    return datetime(
        2026, 11, 23, 9, 30, 45,
        tzinfo=ZoneInfo("Asia/Kolkata"),
    )


def test_check_in_parameters(
    adapter, employee, location, punch_time
):
    params = adapter._build_attendance_params(
        employee=employee,
        punch_time=punch_time,
        punch_type="checkIn",
        location=location,
    )

    assert params == {
        "dateFormat": "dd/MM/yyyy HH:mm:ss",
        "checkIn": "23/11/2026 09:30:45",
        "empId": "1",
        "latitude": "25.5941",
        "longitude": "85.1376",
        "accuracy": "10.5",
        "altitude": "53.0",
        "location": "Patna",
    }


def test_check_out_parameters(
    adapter, employee, location, punch_time
):
    params = adapter._build_attendance_params(
        employee=employee,
        punch_time=punch_time,
        punch_type="checkOut",
        location=location,
    )

    assert "checkOut" in params
    assert "checkIn" not in params

    assert params["checkOut"] == "23/11/2026 09:30:45"
    assert params["empId"] == "1"


def test_optional_gps_parameters_can_be_omitted(
    adapter, employee, punch_time
):
    location = AttendanceLocation()

    params = adapter._build_attendance_params(
        employee=employee,
        punch_time=punch_time,
        punch_type="checkIn",
        location=location,
    )

    assert params == {
        "dateFormat": "dd/MM/yyyy HH:mm:ss",
        "checkIn": "23/11/2026 09:30:45",
        "empId": "1",
    }


def test_invalid_punch_type_is_rejected(
    adapter, employee, location, punch_time
):
    with pytest.raises(ValueError):
        adapter._build_attendance_params(
            employee=employee,
            punch_time=punch_time,
            punch_type="invalid",
            location=location,
        )


def test_naive_datetime_is_rejected(
    adapter, employee, location
):
    naive_time = datetime(2026, 11, 23, 9, 30, 45)

    with pytest.raises(ValueError):
        adapter._build_attendance_params(
            employee=employee,
            punch_time=naive_time,
            punch_type="checkIn",
            location=location,
        )