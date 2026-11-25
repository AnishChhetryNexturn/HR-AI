import asyncio
import pytest

from app.infrastructure.hrms.zoho.adapter import ZohoPeopleAdapter
from app.infrastructure.hrms.zoho.client import ZohoPeopleClient


@pytest.mark.asyncio
async def test_get_employee_form_components():
    async with ZohoPeopleClient() as client:
        result = await client.get(
            "/api/forms/employee/components"
        )

    print("\nEmployee form components:")
    print(result)

    assert isinstance(result, dict)
    assert result.get("response", {}).get("status") == 0

    
async def main():
    employee_id = input("Enter your Zoho Employee ID: ").strip()

    if not employee_id:
        raise ValueError("Employee ID cannot be empty.")

    adapter = ZohoPeopleAdapter()

    try:
        print("\nFetching employee profile from Zoho...")

        employee = await adapter.get_employee(employee_id)

        print("\nSUCCESS: Employee profile retrieved.")
        print("Employee ID:", employee.employee_id)
        print("Name:", employee.full_name)
        print("Department:", employee.department)
        print("Designation:", employee.designation)
        print("Employment Status:", employee.employment_status)
        print("Zoho Record ID:", employee.hrms_record_id)

    finally:
        await adapter.client.close()


if __name__ == "__main__":
    asyncio.run(main())
