import asyncio

from app.infrastructure.hrms.zoho.adapter import ZohoPeopleAdapter


async def main():
    adapter = ZohoPeopleAdapter()

    try:
        balances = await adapter.get_leave_balances("S2")

        print("\nSUCCESS: Leave balances retrieved.")

        for balance in balances:
            print(
                f"{balance.leave_type_name}: "
                f"{balance.available_balance} {balance.unit}"
            )

    finally:
        await adapter.client.close()


if __name__ == "__main__":
    asyncio.run(main())