import asyncio

from app.infrastructure.hrms.zoho.adapter import ZohoPeopleAdapter


async def main():
    adapter = ZohoPeopleAdapter()

    try:
        leave_requests = await adapter.get_leave_history("1")

        print("\nSUCCESS: Leave history retrieved.")

        if not leave_requests:
            print("No leave requests found.")
            return

        for leave in leave_requests:
            print("\n-----------------------------")
            print("Request ID:", leave.request_id)
            print("Leave Type:", leave.leave_type_name)
            print("From:", leave.from_date)
            print("To:", leave.to_date)
            print("Status:", leave.status)
            print("Number of Days:", leave.number_of_days)

    finally:
        await adapter.client.close()


if __name__ == "__main__":
    asyncio.run(main())