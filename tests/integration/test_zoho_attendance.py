import asyncio
from datetime import date

import pytest

from app.infrastructure.hrms.zoho.adapter import ZohoPeopleAdapter
from app.infrastructure.hrms.zoho.client import ZohoPeopleClient


# Change this to the employee code of an employee
# who has attendance records in Zoho People.
EMPLOYEE_ID = "1"

# Test a three-month date range.
START_DATE = date(2026, 9, 1)
END_DATE = date(2026, 11, 30)


@pytest.mark.asyncio
async def test_get_attendance_from_zoho():
    """
    Integration test:
    Fetch attendance records from Zoho People
    across multiple months.
    """

    client = ZohoPeopleClient()
    adapter = ZohoPeopleAdapter(client=client)

    try:
        attendance_records = await adapter.get_attendance(
            employee_id=EMPLOYEE_ID,
            start_date=START_DATE,
            end_date=END_DATE,
        )

        print("\n========== ZOHO ATTENDANCE TEST ==========")
        print(f"Employee ID : {EMPLOYEE_ID}")
        print(f"Start date  : {START_DATE}")
        print(f"End date    : {END_DATE}")
        print(f"Records     : {len(attendance_records)}")

        for record in attendance_records:
            print("\n------------------------------------------")
            print(f"Attendance ID : {record.attendance_id}")
            print(f"Date          : {record.attendance_date}")
            print(f"Check-in      : {record.check_in}")
            print(f"Check-out     : {record.check_out}")
            print(f"Status        : {record.status}")
            print(f"Total hours   : {record.total_hours}")
            print(f"LOP days      : {record.lop_days}")

        # Validate the returned data.
        assert isinstance(attendance_records, list)

        for record in attendance_records:
            assert record.attendance_id
            assert isinstance(record.attendance_date, date)

            assert START_DATE <= record.attendance_date <= END_DATE

            if record.check_in is not None:
                assert record.check_in.date() == record.attendance_date

            if record.check_out is not None:
                assert record.check_out.date() == record.attendance_date

        print("\nAttendance integration test completed.")

    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(test_get_attendance_from_zoho())
