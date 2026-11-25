
import asyncio
from datetime import date, timedelta
from decimal import Decimal

from app.infrastructure.hrms.zoho.adapter import ZohoPeopleAdapter
from app.domain.models.leave import (
    CreateLeaveRequest,
    LeaveDayRequest,
    LeaveDuration,
)


def ask_date(prompt: str) -> date:
    while True:
        value = input(prompt).strip()

        try:
            return date.fromisoformat(value)
        except ValueError:
            print("Invalid date. Use YYYY-MM-DD format.")


async def main():
    adapter = ZohoPeopleAdapter()

    try:
        print("\n========== ZOHO LIVE LEAVE TEST ==========\n")
        print("This script makes REAL API calls to your Zoho demo account.")

        # 1. Employee ID
        employee_id = input("Enter Zoho Employee ID: ").strip()

        if not employee_id:
            print("Employee ID is required.")
            return

        # 2. Fetch employee from Zoho
        print("\nFetching employee details from Zoho...")

        employee = await adapter.get_employee(employee_id)

        print("\nEmployee found:")
        print(f"Name: {employee.full_name}")
        print(f"Employee ID: {employee.employee_id}")
        print(f"Email: {employee.email}")

        # 3. Fetch actual leave balances
        print("\nFetching leave balances from Zoho...")

        balances = await adapter.get_leave_balances(employee_id)

        if not balances:
            print("No leave balances were returned by Zoho.")
            return

        print("\nAvailable leave types:")

        for index, balance in enumerate(balances, start=1):
            print(
                f"{index}. {balance.leave_type_name} "
                f"| ID: {balance.leave_type_id} "
                f"| Balance: {balance.available_balance} "
                f"{balance.unit}"
            )

        # 4. Select leave type
        while True:
            try:
                choice = int(input("\nSelect leave type number: "))

                if 1 <= choice <= len(balances):
                    selected_balance = balances[choice - 1]
                    break

                print("Please select a valid number.")

            except ValueError:
                print("Enter a number.")

        # 5. Ask dates
        from_date = ask_date("\nLeave start date (YYYY-MM-DD): ")
        to_date = ask_date("Leave end date (YYYY-MM-DD): ")

        if from_date > to_date:
            print("Start date cannot be after end date.")
            return

        # Ask for the exact dates on which leave is needed.
        print(
            "\nEnter the dates on which leave should be applied."
            "\nThis lets you exclude weekly offs and holidays."
        )

        leave_dates = []

        while True:
            value = input(
                "Leave dates (comma-separated YYYY-MM-DD): "
            ).strip()

            try:
                leave_dates = [
                    date.fromisoformat(item.strip())
                    for item in value.split(",")
                    if item.strip()
                ]

                if not leave_dates:
                    print("Enter at least one leave date.")
                    continue

                if len(set(leave_dates)) != len(leave_dates):
                    print("Duplicate dates are not allowed.")
                    continue

                if any(
                    day < from_date or day > to_date
                    for day in leave_dates
                ):
                    print("Every leave date must be inside the date range.")
                    continue

                leave_dates.sort()
                break

            except ValueError:
                print("Invalid date. Use YYYY-MM-DD format.")

        # 6. Full-day only for the current Zoho adapter.
        days = [
            LeaveDayRequest(
                leave_date=day,
                duration=LeaveDuration.FULL_DAY,
            )
            for day in leave_dates
        ]

        reason = input("\nEnter leave reason: ").strip()

        request = CreateLeaveRequest(
            employee_id=employee_id,
            leave_type_id=selected_balance.leave_type_id,
            leave_type_name=selected_balance.leave_type_name,
            from_date=from_date,
            to_date=to_date,
            days=days,
            reason=reason or None,
        )

        # 7. Display request preview
        total_days = Decimal(len(leave_dates))

        print("\n========== REQUEST PREVIEW ==========")
        print(f"Employee: {employee.full_name}")
        print(f"Employee ID: {employee_id}")
        print(f"Leave type: {selected_balance.leave_type_name}")
        print(f"Leave type ID: {selected_balance.leave_type_id}")
        print(f"From: {from_date}")
        print(f"To: {to_date}")
        print(f"Leave dates: {', '.join(str(d) for d in leave_dates)}")
        print(f"Total leave days: {total_days}")
        print(f"Current displayed balance: {selected_balance.available_balance}")
        print(f"Reason: {reason or 'Not provided'}")

        print("\nWARNING: This will create a REAL leave request in Zoho.")

        confirmation = input(
            "\nType APPLY to submit this request: "
        ).strip()

        if confirmation != "APPLY":
            print("\nSubmission cancelled. No leave request was sent.")
            return

        # 8. Submit actual leave request
        print("\nSubmitting leave request to Zoho...")

        result = await adapter.create_leave_request(request)

        print("\n========== ZOHO RESPONSE ==========")
        print("Leave request submitted.")
        print(f"Request ID: {result.request_id}")
        print(f"Status: {result.status}")
        print(f"Leave type: {result.leave_type_name}")
        print(f"From: {result.from_date}")
        print(f"To: {result.to_date}")
        print(f"Days: {result.number_of_days}")

        # 9. Verify by fetching leave history
        print("\nVerifying request in Zoho leave history...")

        history = await adapter.get_leave_history(employee_id)

        matching_request = next(
            (
                item for item in history
                if item.request_id == result.request_id
            ),
            None,
        )

        if matching_request:
            print("\nVERIFICATION SUCCESSFUL")
            print(f"Request ID: {matching_request.request_id}")
            print(f"Status: {matching_request.status}")
            print(f"Leave type: {matching_request.leave_type_name}")
        else:
            print(
                "\nThe submission response was successful, "
                "but the request was not found in the immediate history check."
            )
            print("Do not submit it again until we investigate.")

    except Exception as exc:
        print(f"\nTEST FAILED: {type(exc).__name__}: {exc}")

    finally:
        await adapter.client.close()


if __name__ == "__main__":
    asyncio.run(main())
