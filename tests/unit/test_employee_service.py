from unittest.mock import AsyncMock

import pytest

from app.application.services.employee_service import EmployeeService
from app.domain.models.employee import Employee
from app.domain.ports.hrms_provider import HRMSProvider


@pytest.fixture
def mock_hrms_provider():
    return AsyncMock(spec=HRMSProvider)


@pytest.fixture
def employee():
    return Employee(
        employee_id="1",
        first_name="Sagar",
        last_name="Sinha",
        email="sagar@example.com",
        hrms_record_id="407594000000315003",
        department="Engineering",
        designation="Software Developer",
        employment_status="Active",
    )


@pytest.mark.asyncio
async def test_get_employee_profile_success(
    mock_hrms_provider,
    employee,
):
    mock_hrms_provider.get_employee.return_value = employee

    service = EmployeeService(mock_hrms_provider)

    result = await service.get_employee_profile("1")

    assert result == employee
    mock_hrms_provider.get_employee.assert_awaited_once_with("1")


@pytest.mark.asyncio
async def test_get_employee_profile_strips_whitespace(
    mock_hrms_provider,
    employee,
):
    mock_hrms_provider.get_employee.return_value = employee

    service = EmployeeService(mock_hrms_provider)

    result = await service.get_employee_profile("  1  ")

    assert result == employee
    mock_hrms_provider.get_employee.assert_awaited_once_with("1")


@pytest.mark.asyncio
async def test_get_employee_profile_rejects_empty_id(
    mock_hrms_provider,
):
    service = EmployeeService(mock_hrms_provider)

    with pytest.raises(ValueError, match="Employee ID cannot be empty"):
        await service.get_employee_profile(" ")

    mock_hrms_provider.get_employee.assert_not_awaited()
