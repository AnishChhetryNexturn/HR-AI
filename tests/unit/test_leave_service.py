from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from app.application.services.leave_service import LeaveService
from app.domain.ports.hrms_provider import HRMSProvider
from app.core.exceptions import ResourceNotFoundError
from app.domain.models.leave import (
    CreateLeaveRequest,
    HalfDaySession,
    LeaveBalance,
    LeaveDayRequest,
    LeaveDuration,
    LeaveRequest,
)

from decimal import Decimal
from unittest.mock import AsyncMock

@pytest.mark.asyncio
async def test_resolve_leave_type_success():
    provider = AsyncMock()

    provider.get_leave_balances.return_value = [
        LeaveBalance(
            leave_type_id="1001",
            leave_type_name="Casual Leave",
            available_balance=Decimal("12"),
        ),
        LeaveBalance(
            leave_type_id="1002",
            leave_type_name="Sick Leave",
            available_balance=Decimal("6"),
        ),
    ]

    service = LeaveService(provider)

    result = await service.resolve_leave_type(
        "EMP001",
        "casual leave",
    )

    assert result.leave_type_id == "1001"
    assert result.leave_type_name == "Casual Leave"
    provider.get_leave_balances.assert_awaited_once_with("EMP001")


@pytest.mark.asyncio
async def test_resolve_leave_type_ignores_extra_whitespace():
    provider = AsyncMock()

    provider.get_leave_balances.return_value = [
        LeaveBalance(
            leave_type_id="1001",
            leave_type_name="Casual Leave",
            available_balance=Decimal("12"),
        ),
    ]

    service = LeaveService(provider)

    result = await service.resolve_leave_type(
        "EMP001",
        "  CASUAL   LEAVE  ",
    )

    assert result.leave_type_id == "1001"


@pytest.mark.asyncio
async def test_resolve_leave_type_not_found():
    provider = AsyncMock()

    provider.get_leave_balances.return_value = [
        LeaveBalance(
            leave_type_id="1002",
            leave_type_name="Sick Leave",
            available_balance=Decimal("6"),
        ),
    ]

    service = LeaveService(provider)

    with pytest.raises(ResourceNotFoundError):
        await service.resolve_leave_type(
            "EMP001",
            "Casual Leave",
        )


@pytest.mark.asyncio
async def test_resolve_leave_type_rejects_empty_name():
    provider = AsyncMock()
    service = LeaveService(provider)

    with pytest.raises(ValueError, match="Leave type cannot be empty"):
        await service.resolve_leave_type("EMP001", "  ")

    provider.get_leave_balances.assert_not_awaited()

@pytest.fixture
def mock_hrms_provider():
    return AsyncMock(spec=HRMSProvider)


@pytest.fixture
def leave_balances():
    return [
        LeaveBalance(
            leave_type_id="1",
            leave_type_name="Casual Leave",
            available_balance=Decimal("12"),
        ),
        LeaveBalance(
            leave_type_id="2",
            leave_type_name="Sick Leave",
            available_balance=Decimal("12"),
        ),
    ]


@pytest.fixture
def leave_history():
    return [
        LeaveRequest(
            request_id="101",
            leave_type_name="Casual Leave",
            from_date=date(2026, 11, 23),
            to_date=date(2026, 11, 25),
            status="Approved",
            number_of_days=Decimal("3"),
        )
    ]


@pytest.mark.asyncio
async def test_get_leave_balances_success(
    mock_hrms_provider,
    leave_balances,
):
    mock_hrms_provider.get_leave_balances.return_value = leave_balances

    service = LeaveService(mock_hrms_provider)

    result = await service.get_leave_balances("1")

    assert result == leave_balances
    assert len(result) == 2
    mock_hrms_provider.get_leave_balances.assert_awaited_once_with("1")


@pytest.mark.asyncio
async def test_get_leave_history_success(
    mock_hrms_provider,
    leave_history,
):
    mock_hrms_provider.get_leave_history.return_value = leave_history

    service = LeaveService(mock_hrms_provider)

    result = await service.get_leave_history("1")

    assert result == leave_history
    assert len(result) == 1
    assert result[0].leave_type_name == "Casual Leave"

    mock_hrms_provider.get_leave_history.assert_awaited_once_with("1")


@pytest.mark.asyncio
async def test_get_leave_balances_rejects_empty_employee_id(
    mock_hrms_provider,
):
    service = LeaveService(mock_hrms_provider)

    with pytest.raises(ValueError, match="Employee ID cannot be empty"):
        await service.get_leave_balances(" ")

    mock_hrms_provider.get_leave_balances.assert_not_awaited()


@pytest.mark.asyncio
async def test_get_leave_history_rejects_empty_employee_id(
    mock_hrms_provider,
):
    service = LeaveService(mock_hrms_provider)

    with pytest.raises(ValueError, match="Employee ID cannot be empty"):
        await service.get_leave_history("")

    mock_hrms_provider.get_leave_history.assert_not_awaited()


@pytest.mark.asyncio
async def test_prepare_full_day_leave_request(
    mock_hrms_provider,
    leave_balances,
):
    mock_hrms_provider.get_leave_balances.return_value = leave_balances

    service = LeaveService(mock_hrms_provider)

    days = [
        LeaveDayRequest(
            leave_date=date(2026, 11, 25),
            duration=LeaveDuration.FULL_DAY,
        )
    ]

    result = await service.prepare_leave_request(
        employee_id="EMP001",
        requested_leave_type="Casual Leave",
        from_date=date(2026, 11, 25),
        to_date=date(2026, 11, 25),
        days=days,
        reason="Personal work",
    )

    assert isinstance(result, CreateLeaveRequest)
    assert result.employee_id == "EMP001"
    assert result.leave_type_id == "1"
    assert result.from_date == date(2026, 11, 25)
    assert result.to_date == date(2026, 11, 25)
    assert result.days == days
    assert result.reason == "Personal work"

    # Preparing a request must not submit it.
    mock_hrms_provider.create_leave_request.assert_not_awaited()


@pytest.mark.asyncio
async def test_prepare_half_day_leave_request(
    mock_hrms_provider,
    leave_balances,
):
    mock_hrms_provider.get_leave_balances.return_value = leave_balances

    service = LeaveService(mock_hrms_provider)

    days = [
        LeaveDayRequest(
            leave_date=date(2026, 11, 25),
            duration=LeaveDuration.HALF_DAY,
            session=HalfDaySession.FIRST_HALF,
        )
    ]

    result = await service.prepare_leave_request(
        employee_id="EMP001",
        requested_leave_type="Casual Leave",
        from_date=date(2026, 11, 25),
        to_date=date(2026, 11, 25),
        days=days,
    )

    assert result.days[0].duration == LeaveDuration.HALF_DAY
    assert result.days[0].session == HalfDaySession.FIRST_HALF
    assert result.reason is None


@pytest.mark.asyncio
async def test_prepare_leave_request_rejects_invalid_dates(
    mock_hrms_provider,
    leave_balances,
):
    mock_hrms_provider.get_leave_balances.return_value = leave_balances

    service = LeaveService(mock_hrms_provider)

    days = [
        LeaveDayRequest(
            leave_date=date(2026, 11, 25),
            duration=LeaveDuration.FULL_DAY,
        )
    ]

    with pytest.raises(ValueError):
        await service.prepare_leave_request(
            employee_id="EMP001",
            requested_leave_type="Casual Leave",
            from_date=date(2026, 11, 26),
            to_date=date(2026, 11, 25),
            days=days,
        )

    mock_hrms_provider.create_leave_request.assert_not_awaited()


@pytest.mark.asyncio
async def test_submit_leave_request_requires_confirmation(
    mock_hrms_provider,
):
    service = LeaveService(mock_hrms_provider)

    request = CreateLeaveRequest(
        employee_id="EMP001",
        leave_type_id="1",
        from_date=date(2026, 11, 25),
        to_date=date(2026, 11, 25),
        days=[
            LeaveDayRequest(
                leave_date=date(2026, 11, 25),
                duration=LeaveDuration.FULL_DAY,
            )
        ],
    )

    with pytest.raises(ValueError, match="confirmation is required"):
        await service.submit_leave_request(
            request=request,
            confirmed=False,
        )

    mock_hrms_provider.create_leave_request.assert_not_awaited()


@pytest.mark.asyncio
async def test_submit_leave_request_after_confirmation(
    mock_hrms_provider,
):
    service = LeaveService(mock_hrms_provider)

    request = CreateLeaveRequest(
        employee_id="EMP001",
        leave_type_id="1",
        from_date=date(2026, 11, 25),
        to_date=date(2026, 11, 25),
        days=[
            LeaveDayRequest(
                leave_date=date(2026, 11, 25),
                duration=LeaveDuration.FULL_DAY,
            )
        ],
    )

    expected_result = LeaveRequest(
        request_id="ZOHO-101",
        leave_type_name="Casual Leave",
        from_date=date(2026, 11, 25),
        to_date=date(2026, 11, 25),
        status="Pending",
        number_of_days=Decimal("1"),
    )

    mock_hrms_provider.create_leave_request.return_value = expected_result

    result = await service.submit_leave_request(
        request=request,
        confirmed=True,
    )

    assert result == expected_result

    mock_hrms_provider.create_leave_request.assert_awaited_once_with(
        request
    )


@pytest.mark.asyncio
async def test_submit_leave_request_rejects_invalid_request(
    mock_hrms_provider,
):
    service = LeaveService(mock_hrms_provider)

    request = CreateLeaveRequest(
        employee_id="EMP001",
        leave_type_id="1",
        from_date=date(2026, 11, 25),
        to_date=date(2026, 11, 25),
        days=[
            LeaveDayRequest(
                leave_date=date(2026, 11, 25),
                duration=LeaveDuration.HALF_DAY,
                session=None,
            )
        ],
    )

    with pytest.raises(ValueError):
        await service.submit_leave_request(
            request=request,
            confirmed=True,
        )

    mock_hrms_provider.create_leave_request.assert_not_awaited()
