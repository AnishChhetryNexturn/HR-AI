import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

from app.core.config import get_settings
from app.domain.models.attendance_location import AttendanceLocation
from app.infrastructure.hrms.zoho.adapter import ZohoPeopleAdapter


async def main():
    settings = get_settings()
    timezone = ZoneInfo(settings.org_timezone)

    adapter = ZohoPeopleAdapter()

    try:
        # 1. Identify the employee
        employee_id = input("Enter Zoho Employee ID: ").strip()

        if not employee_id:
            print("Employee ID cannot be empty.")
            return

        # 2. Collect actual GPS coordinates
        print("\nEnter the actual location where the employee is checking out.")

        latitude = float(input("Latitude: ").strip())
        longitude = float(input("Longitude: ").strip())

        accuracy_input = input(
            "GPS accuracy in meters (optional): "
        ).strip()

        accuracy = float(accuracy_input) if accuracy_input else None

        location = AttendanceLocation(
            latitude=latitude,
            longitude=longitude,
            accuracy=accuracy,
        )

        # 3. Find employee
        employee = await adapter.get_employee(employee_id)

        print("\nEmployee found:")
        print("Name:", employee.full_name)
        print("Employee ID:", employee.employee_id)

        # 4. Get current time in organization timezone
        punch_time = datetime.now(timezone)
        today = punch_time.date()

        print("\nProposed check-out time:", punch_time.isoformat())

        # 5. Read today's attendance
        records = await adapter.get_attendance(
            employee_id,
            today,
            today,
        )

        open_entries = [
            record
            for record in records
            if record.check_in is not None
            and record.check_out is None
        ]

        if not open_entries:
            print("\nSTOP: No open check-in was found.")
            print("No check-out request was submitted.")
            return

        if len(open_entries) > 1:
            print("\nSTOP: Multiple open attendance entries were found.")
            print("Please resolve this in Zoho People before proceeding.")
            return

        open_entry = open_entries[0]

        print("\nExisting open attendance entry:")
        print("Attendance date:", open_entry.attendance_date)
        print("Check-in time:", open_entry.check_in)
        print("Check-out time:", open_entry.check_out)

        # 6. Show details and require confirmation
        print("\nProposed check-out details:")
        print("Time:", punch_time.isoformat())
        print("Latitude:", latitude)
        print("Longitude:", longitude)
        print("Accuracy:", accuracy)

        confirmation = input(
            "\nThis will create a REAL attendance check-out. "
            "Type CHECK OUT to continue: "
        ).strip()

        if confirmation != "CHECK OUT":
            print("Cancelled. No attendance entry was submitted.")
            return

        # 7. Submit real check-out
        result = await adapter.check_out(
            employee_id=employee_id,
            check_out_time=punch_time,
            location=location,
        )

        print("\nZoho check-out request response:")
        print(result)

        # 8. Verify attendance again
        updated_records = await adapter.get_attendance(
            employee_id,
            today,
            today,
        )

        matching_entries = [
            record
            for record in updated_records
            if record.attendance_date == open_entry.attendance_date
            and record.check_in == open_entry.check_in
        ]

        if matching_entries and matching_entries[0].check_out is not None:
            print("\nCheck-out verified successfully!")
            print("Check-in:", matching_entries[0].check_in)
            print("Check-out:", matching_entries[0].check_out)
        else:
            print(
                "\nCheck-out is not yet verified in the attendance read response."
            )
            print(
                "Do not retry automatically. Check Zoho People "
                "before attempting another punch."
            )

    finally:
        await adapter.client.close()


if __name__ == "__main__":
    asyncio.run(main())
