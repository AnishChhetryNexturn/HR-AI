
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
        print("\nEnter the actual location where the employee is punching in.")
        latitude = float(input("Latitude: ").strip())
        longitude = float(input("Longitude: ").strip())
        accuracy_input = input("GPS accuracy in meters (optional): ").strip()

        accuracy = float(accuracy_input) if accuracy_input else None

        location = AttendanceLocation(
            latitude=latitude,
            longitude=longitude,
            accuracy=accuracy,
        )

        # 3. Get employee details
        employee = await adapter.get_employee(employee_id)

        print("\nEmployee found:")
        print("Name:", employee.full_name)
        print("Employee ID:", employee.employee_id)

        # 4. Determine today's date and current time
        punch_time = datetime.now(timezone)
        today = punch_time.date()

        print("\nProposed check-in time:", punch_time.isoformat())

        # 5. Read today's attendance before writing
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

        if open_entries:
            print("\nSTOP: An open check-in already exists.")
            for record in open_entries:
                print("Existing check-in:", record.check_in)
            print("No new attendance entry was submitted.")
            return

        # 6. Require explicit confirmation
        print("\nLocation:")
        print("Latitude:", latitude)
        print("Longitude:", longitude)
        print("Accuracy:", accuracy)

        confirmation = input(
            "\nThis will create a REAL attendance check-in. "
            "Type CHECK IN to continue: "
        ).strip()

        if confirmation != "CHECK IN":
            print("Cancelled. No attendance entry was submitted.")
            return

        # 7. Submit the real check-in
        result = await adapter.check_in(
            employee_id=employee_id,
            check_in_time=punch_time,
            location=location,
        )

        print("\nZoho check-in request response:")
        print(result)

        # 8. Verify by reading attendance again
        updated_records = await adapter.get_attendance(
            employee_id,
            today,
            today,
        )

        updated_open_entries = [
            record
            for record in updated_records
            if record.check_in is not None
            and record.check_out is None
        ]

        if updated_open_entries:
            print("\nAn open attendance entry is now visible in Zoho.")
            for record in updated_open_entries:
                print("Check-in time:", record.check_in)
            print("Check-in verified.")
        else:
            print(
                "\nThe check-in is not yet visible in the attendance "
                "read response. Do not retry automatically. "
                "Check Zoho People before attempting another punch."
            )

    finally:
        await adapter.client.close()


if __name__ == "__main__":
    asyncio.run(main())
